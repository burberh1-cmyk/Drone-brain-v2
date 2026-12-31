"""Self-flying: the wiggle test, and the hallway run.

Wiggle test: small pushes right, left, forward and back. By watching how the
picture reacts it learns which way is which and how strong a push is.
Hallway run: fly forward in short pushes, stop, come back, land, steering
against drift the whole time.
"""
import json
import math
import time

import numpy as np

from drone_files import setting

STEER_FILE = setting("steer.json")
SPEED = 0.9             # how hard it fights drift. Higher is quicker but wobblier.
MAX_STEER = 0.22        # most it may push to fight drift
MAX_PUSH = 0.30         # test and travel pushes
TOO_FAR = 0.40          # slid this many picture-widths off line: land
BLIND = 0.8             # seconds without understanding the picture: land
RUN_LIMIT = 60          # seconds


def load_steer():
    try:
        with open(STEER_FILE) as f:
            s = json.load(f)
        ok = all(0.02 < abs(float(s[k])) < 50 for k in ("side", "grow"))
        return s if ok else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def fit(times, speeds, pushes):
    """How much does speed change per push? Tries several delays, keeps the best.
    Returns (strength, how sure, delay). Sure above 5 is good."""
    t, v = np.array(times), np.array(speeds)
    pt, pu = np.array([p[0] for p in pushes]), np.array([p[1] for p in pushes])
    total = np.concatenate([[0], np.cumsum(pu[:-1] * np.diff(pt))])
    best = (0.0, 0.0, 0.0)
    left = None
    for delay in np.arange(0.05, 0.75, 0.05):
        x = np.stack([np.interp(t - delay, pt, total), np.ones_like(t), t - t[0], (t - t[0]) ** 2], 1)
        ans, *_ = np.linalg.lstsq(x, v, rcond=None)
        err = float(((v - x @ ans) ** 2).sum())
        if left is None or err < left:
            left = err
            spread = err / max(1, len(t) - 4) * np.linalg.pinv(x.T @ x)[0, 0]
            # neighbouring readings are smoothed together, so count fewer of them
            best = (float(ans[0]), abs(float(ans[0])) / math.sqrt(max(spread, 1e-12) * 5), float(delay))
    return best


def clear(result, sure):
    """A long delay or weak match usually means it fitted drift, not our pushes."""
    return result[1] >= sure and abs(result[0]) > 0.02 and result[2] <= 0.6


class Axis:
    """A small world model for one direction, measured from 164 real flights: a push speeds the
    drone up, it lands DELAY seconds late, and almost nothing slows it down again.
    It keeps track of place, speed and steady drift. Each picture corrects it, and pushes
    that were sent but haven't landed yet are played forward, so it steers for where it WILL be."""

    def __init__(self, gain, delay, stiff, most, trust):
        self.gain, self.delay, self.stiff, self.most, self.trust = gain, delay, stiff, most, trust
        self.x = self.v = self.drift = 0.0
        self.at, self.sent = 0.0, []            # sent: (when, push), without the trim

    def pushed(self, now, push):
        self.sent = [s for s in self.sent if now - s[0] < 1.2] + [(now, push)]

    def acting(self, when):
        """The push that was in charge at that moment."""
        value = self.sent[0][1] if self.sent else 0.0
        for t, p in self.sent:
            if t > when:
                break
            value = p
        return value

    def see(self, now, place, speed, fresh):
        """place: total slide the camera has added up. fresh: a new picture came in."""
        gap = now - self.at
        if not self.at or gap > 0.3:            # first time, or it was turning: start from what it sees
            self.x, self.v, self.at = place, max(-0.5, min(0.5, speed)), now
            return
        self.at = now
        self.v += (self.gain * self.acting(now - self.delay - gap / 2) + self.drift) * gap
        self.x += self.v * gap
        if fresh:
            off = place - self.x
            if abs(off) > 0.5:                  # the picture jumped, that isn't flying
                self.x, off = place, 0.0
            a, b, c = self.trust
            self.x, self.v = self.x + a * off, max(-1.5, min(1.5, self.v + b * off))
            most = 0.12 * abs(self.gain)        # the gain is negative on a drone that answers the other way round
            self.drift = max(-most, min(most, self.drift + c * off))

    def push(self, now, target):
        x, v, step = self.x, self.v, 0.04
        for k in range(int(round(self.delay / step))):
            v += (self.gain * self.acting(now - self.delay + (k + 0.5) * step) + self.drift) * step
            x += v * step
        off = max(-REACH, min(REACH, x - target))       # far off: come back at a walking pace
        want = -(self.stiff ** 2 * off + 2 * self.stiff * v + self.drift) / self.gain
        return max(-self.most, min(self.most, want))


REACH = 0.60            # picture-widths. Past this it does not push any harder to get back.
SIDE = dict(delay=0.20, stiff=2.5, most=MAX_STEER, trust=(0.6, 6.0, 3.0))
FRONT = dict(delay=0.15, stiff=2.2, most=0.18, trust=(0.6, 6.0, 3.0))


MOTION_FILE = setting("motion.json")
BASE = {"side": {"gain": 6.0, "delay": 0.20}, "front": {"gain": 3.0, "delay": 0.15}}    # measured Dec 29


def load_motion():
    """How the drone answers a push. The Trainer updates it, and anything odd falls back to BASE."""
    try:
        with open(MOTION_FILE) as f:
            m = json.load(f)
        for k, b in BASE.items():
            if not (0.65 * b["gain"] <= float(m[k]["gain"]) <= 1.4 * b["gain"] and 0.08 <= float(m[k]["delay"]) <= 0.31):
                raise ValueError
        return m
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {k: dict(v) for k, v in BASE.items()}


class Steering:
    """Turns what the camera sees into a push that cancels the slide."""

    def __init__(self, eyes, steer):
        self.eyes, self.steer, self.last = eyes, steer, time.time()
        m = load_motion()               # the wiggle test only says which way is which
        self.side = Axis(math.copysign(m["side"]["gain"], steer["side"]), **{**SIDE, "delay": m["side"]["delay"]})
        self.front = Axis(math.copysign(m["front"]["gain"], steer["grow"]), **{**FRONT, "delay": m["front"]["delay"]})
        self.climbing, self.pardon, self.told = 0.0, None, False
        self.pictures = {}

    @property
    def far(self):              # the learned forward drift
        return self.front.drift

    @far.setter
    def far(self, value):
        self.front.drift = value

    def raw(self):
        """The real eyes. The agent sometimes wraps them in its own look-ahead, and twice is too much."""
        return self.eyes.__dict__.get("eyes", self.eyes)

    def pushed(self, now, right, forward):
        """The flight loop reports what was really sent, whoever asked for it."""
        self.told = True
        self.side.pushed(now, right)
        self.front.pushed(now, forward)

    def look(self, axis, now, total, speed):
        e = self.raw()
        fresh, self.pictures[id(axis)] = e.seen != self.pictures.get(id(axis)), e.seen
        axis.see(now, total, speed, fresh)

    def push(self, now):
        e = self.raw()
        if e.blind() > 0.2:
            return self.steady()[0]     # can't see: keep only the push that has been holding it so far
        self.look(self.side, now, e.side_all, e.side)
        want = self.side.push(now, e.side_all - e.side_sum)
        if not self.told:
            self.side.pushed(now, want)
        return want

    def stay(self, size):
        """Hold the same distance: things should look as big as they did."""
        e, now = self.raw(), time.time()
        if e.blind() > 0.2:
            return self.steady()[1]
        target, drift = e.grow_all - e.grow_sum + size, self.front.drift
        self.look(self.front, now, e.grow_all, e.grow)
        if now < self.climbing:         # climbing makes things look smaller, just like sliding back
            self.front.drift, self.pardon = drift, (target, self.front.x)
            most = 0.10 if abs(self.front.v) > 0.15 else 0.03       # climbing fakes about 0.09 at most. More is a real slide.
            want = max(-most, min(most, self.front.push(now, target)))
        else:
            if self.pardon and abs(self.pardon[0] - target) < 0.05:
                target = self.pardon[1]         # hold the distance it had when the climb ended
            else:
                self.pardon = None
            want = self.front.push(now, target)
        if not self.told:
            self.front.pushed(now, want)
        return want

    def steady(self):
        """The learned part alone: what it takes to cancel a constant drift. Used while
        turning or when the picture is lost, so it is never just left to slide."""
        side, front = -self.side.drift / self.side.gain, -self.front.drift / self.front.gain
        return max(-0.12, min(0.12, side)), max(-0.10, min(0.10, front))

    def during_turn(self, over):
        """Turning looks like sliding sideways, but not like moving forward. So hold the distance
        all the way through, and brake sideways as soon as the turn itself is over."""
        side, e, now = self.steady()[0], self.raw(), time.time()
        if over and e.blind() < 0.2:
            self.look(self.side, now, e.side_all, e.side)
            side = self.side.push(now, self.side.x)
        return side, max(-0.12, min(0.12, self.stay(0.0)))

    def soften(self):
        """Gentler, for the rest of this flight."""
        self.side.stiff *= 0.6
        self.front.stiff *= 0.6

    def sliding(self):
        """How fast it is going right now, sideways or forward, whichever is more."""
        return max(abs(self.side.v), abs(self.front.v))


class Auto:
    """One self-flying job. step() gives (right push, forward push) or None when done."""
    name, wait = "", 3.0         # wait: seconds after takeoff before it takes over

    def __init__(self, eyes):
        self.eyes, self.began, self.why = eyes, 0.0, ""
        self.rows, self.finished = [], False

    def problem(self, now):
        if self.eyes.blind() > BLIND:
            return "Landing: the camera lost track (blank wall, dark or blurry)"
        if now - self.began > RUN_LIMIT:
            return "Landing: run took too long"
        return ""


class Wiggle(Auto):
    name = "wiggle test"
    # (seconds, right push, forward push). Right-left-right ends about where it began.
    PLAN = [(0.5, 0, 0), (0.4, 1, 0), (0.8, -1, 0), (0.4, 1, 0), (0.7, 0, 0),
            (0.4, 0, 1), (0.8, 0, -1), (0.4, 0, 1), (0.9, 0, 0)]
    SIDE_DONE = 2.8

    def __init__(self, eyes):
        super().__init__(eyes)
        self.sent, self.side, self.steering = [], None, None

    def step(self, now):
        if not self.began:
            self.began = now
        t = now - self.began
        if t > self.SIDE_DONE and self.side is None:
            h = [x for x in list(self.eyes.history) if x[0] >= self.began]
            self.side = fit([x[0] for x in h], [x[1] for x in h], [(p[0], p[1]) for p in self.sent]) \
                if len(h) > 30 else (0.0, 0.0, 0.0)
            if not clear(self.side, 6):
                return None                     # can't tell left from right: land now
            self.eyes.reset()
            self.steering = Steering(self.eyes, {"side": self.side[0], "grow": 1})
        steer = self.steering.push(now) if self.steering else 0
        for secs, right, forward in self.PLAN:
            if t < secs:
                self.sent.append((now, right * MAX_PUSH, forward * MAX_PUSH))
                return right * MAX_PUSH + steer, forward * MAX_PUSH
            t -= secs
        return None

    def finish(self):
        h = [x for x in list(self.eyes.history) if x[0] >= self.began]
        if len(h) < 60 or self.side is None:
            return "The camera couldn't follow the room, so nothing was learned. More light, or face something with detail."
        t = [x[0] for x in h]
        side = self.side
        grow = fit(t, [x[2] for x in h], [(p[0], p[2]) for p in self.sent])
        result = {"side": round(side[0], 4), "side_sure": round(side[1], 1), "side_delay": round(side[2], 2),
                  "grow": round(grow[0], 4), "grow_sure": round(grow[1], 1), "grow_delay": round(grow[2], 2)}
        good = clear(side, 6) and clear(grow, 5)
        with open(STEER_FILE if good else setting("steer_unsure.json"), "w") as f:
            json.dump(result, f, indent=1)
        if not good:
            return "I couldn't clearly see it react, so steering stays off. Try again with more light."
        return "Learned how it steers. Hallway run is unlocked."


class Hallway(Auto):
    name, wait = "hallway run", 1.8      # it already knows how to steer, so start early
    PUSH, GLIDE, STOP, REST = 0.6, 0.7, 0.45, 0.8
    LEG = PUSH + GLIDE + STOP + REST

    def __init__(self, eyes, steer, pushes):
        super().__init__(eyes)
        self.steer = steer
        self.steering, self.pushes, self.way = Steering(eyes, steer), pushes, 1 if steer["grow"] > 0 else -1
        self.phase, self.phase_began, self.done, self.back, self.size = "steady", 0, 0, 0, 0.0

    def go(self, phase, now):
        self.phase, self.phase_began = phase, now
        self.size = self.eyes.grow_sum

    def step(self, now):
        if not self.began:
            self.began = now
            self.eyes.reset()
            self.steering.last = now
            self.go("steady", now)
        if abs(self.eyes.side_sum) > TOO_FAR:
            self.why = "Landing: it slid too far off line"
            return None
        t = now - self.phase_began
        if self.phase in ("out", "back") and t < self.PUSH + self.GLIDE + self.STOP:
            self.size = self.eyes.grow_sum          # still travelling: hold wherever it ends up
        forward = self.steering.stay(self.size)
        if self.phase == "steady" and t > 3.5:
            self.go("out", now)
        elif self.phase == "out":
            # Things growing 45% a second means about 2 seconds from hitting something.
            close = self.eyes.grow > 0.45 or self.eyes.grow_sum > 1.1
            if close or t > self.LEG:
                self.done += 1
                self.go("turnaround" if close or self.done >= self.pushes else "out", now)
            forward = self.travel(t, 1, forward)
        elif self.phase == "turnaround" and t > 1.5:
            self.go("back", now)
        elif self.phase == "back":
            if t > self.LEG:
                self.back += 1
                home = self.back >= self.done or (self.back > 1 and self.eyes.grow_sum < 0.03)
                self.go("end" if home else "back", now)
            forward = self.travel(t, -1, forward)
        elif self.phase == "end" and t > 1.0:
            return None
        return self.steering.push(now), forward

    def travel(self, t, direction, resting):
        if t < self.PUSH:
            return direction * self.way * MAX_PUSH
        if t < self.PUSH + self.GLIDE:
            return 0
        if t < self.PUSH + self.GLIDE + self.STOP:
            return -direction * self.way * MAX_PUSH
        return resting

    def finish(self):
        self.finished = not self.why
        return self.why or f"Hallway run done: {self.done} pushes out, {self.back} back."
