"""Flies the agent's steps: looks, decides, moves a little, looks again.

It is one self-flying job for drone_fly.py, so LAND, CUT, crash detection, the battery and
video rules all still apply. Sight comes from agent_see.py, running as its own program.
"""
import json
import os
import struct
import subprocess
import sys
import threading
import time

import numpy as np

from drone_run import MAX_PUSH
from drone_skills import LEARN, Turner
from agent_learn import EyesAhead, situation
from agent_plan import ROOMS, words

HERE = os.path.dirname(os.path.abspath(__file__))
MODELS = ("agent_depth.onnx", "agent_people.onnx", "agent_things.onnx")
CRUISE = 1.9                # feet a second when it can see where it is going
GAIN = 11.0                 # feet a second, per second, for a full push. A guess from its real flights
VIEW = 640 / 1080           # how wide the camera sees, in radians
DELAY, TURN_GAIN = 0.33, 1.3    # seconds before a push shows, and radians a second for a full turn push
TURN_LAG = 4.0
SIDESTEP = 0.14
LEAN, BIAS = 1.6, 0.25
ROOMS_MOST = 4              # rooms it will try before it says it can't find something
BEYOND = 3.3                # feet to go past the door frame
PUSH_FEET = 2.5             # how far one forward push goes, until it has measured it
DEGREES = 17                # one full turn push, about half the camera's view
GAP, LINE_UP, PAST, THROUGH, MIDDLE, SOFT, PULL, HALL = 0.05, (0.05, -3.8), 1.7, 1.5, (-2.8, -5.0), 0.9, 0.35, 3.9     # your doorway and room, in feet from the middle of the door
TOP = 0.6                   # fastest it slides to a spot in the room, feet a second
SWING, HOMING, AWAY, NEAR = 0.42, 0.35, 6.5, 0.4     # turning on the spot: radians a step, how firmly it eases back, and a guess at how far off the walls are
EDGE_GONE = 0.86            # the doorway fills this much of the view: it is right in front

class Sight:
    """Sends the newest picture to the seeing program, over and over, and keeps the answers."""

    def __init__(self, video, eyes=None):
        self.eyes = eyes
        self.video, self.want, self.answers, self.trouble, self.child, self.speed = video, "", [], "", None, 0.0

    def start(self):
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while True:
            missing = [m for m in MODELS if not os.path.exists(os.path.join(HERE, m))]
            if missing:
                self.trouble = "My sight isn't set up. Missing from the code folder: " + ", ".join(missing) + ". See README.md."
                time.sleep(2)
                continue
            try:
                quiet = {"creationflags": 0x08000000} if os.name == "nt" else {}
                self.child = subprocess.Popen([sys.executable, os.path.join(HERE, "agent_see.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **quiet)
                self.feed()
            except (OSError, ValueError) as e:
                self.trouble = f"My sight stopped ({e}). Trying again."
            if self.child:
                self.child.kill()               # or every retry would leave one more running
            time.sleep(2)

    def feed(self):
        seen = 0
        while True:
            with self.video.new:
                self.video.new.wait_for(lambda: self.video.count != seen)
                jpeg, seen, at = self.video.jpeg, self.video.count, time.time()
            facing = self.eyes.heading if self.eyes else 0.0
            self.child.stdin.write(struct.pack("<I20s", len(jpeg), self.want.encode()[:20]) + jpeg)
            self.child.stdin.flush()
            line = self.child.stdout.readline()
            if not line:
                raise ValueError("no answer")
            a = json.loads(line)
            self.trouble, self.speed = a.pop("trouble", ""), 0.8 * self.speed + 0.2 * (time.time() - at)
            self.answers = (self.answers + [{**a, "at": at, "facing": facing}])[-40:]
            time.sleep(0.02)

    def since(self, when):
        return [a for a in self.answers if a["at"] > when]

    def latest(self):
        a = self.answers[-1] if self.answers else None
        return a if a and time.time() - a["at"] < 2 else None


def agreed(looks, get, need=3):
    """The same thing in most of the last few looks, or None. One odd picture never moves the drone."""
    looks = looks[-5:]
    got = [g for g in map(get, looks) if g]
    if len(looks) < need or len(got) < need:
        return None
    last = got[-1]
    same = [g for g in got if abs((g["left"] + g["right"]) - (last["left"] + last["right"])) < 0.3]
    if len(same) < need:
        return None
    out = {**last, "left": float(np.median([g["left"] for g in same])), "right": float(np.median([g["right"] for g in same]))}
    if "feet" in last:
        feet = [g["feet"] for g in same if g["feet"]]
        out["feet"] = float(np.median(feet)) if len(feet) >= 2 else None
    return out


class AgentJob(Turner):
    name, limit, fenced, forever, lands = "agent", 1e9, False, True, True

    def __init__(self, eyes, steer, sight, steps, places, say, learner=None, where=None):
        super().__init__(eyes, steer)
        self.where, self.at, self.trail, self.used_fix, self.last_act, self.stuck_since = where, None, [], 0.0, 0.0, None
        self.far = AWAY
        self.start, self.inside, self.moved, self.moved_facing, self.went = None, True, [], 0.0, None
        self.soft, self.owed = None, False
        self.learner, self.style, self.trying = learner, {"cruise": CRUISE, "lean": LEAN, "foresight": 0.0}, None
        self.came_in, self.rooms, self.clean, self.yaws, self.drift_to = None, [], 0.0, [], 0.0
        self.turn_gain, self.mix, self.creep = 1.0, [0.0, 0.0, 0.0, 0.0], None
        self.sight, self.todo, self.places, self.say = sight, list(steps), places, say
        self.now_step, self.flying, self.out, self.look_from, self.skip = "", None, (0.0, 0.0, 0.0), 0.0, False
        self.way = 1 if steer["grow"] > 0 else -1
        self.across = 1 if steer["side"] > 0 else -1    # which way a sideways push moves the picture on this drone
        self.ease = min(1.0, 2.2 / max(1.0, abs(steer["side"])))     # the styles were worked out for a drone that answers at 2.2
        self.ease_on = min(1.0, 1.5 / max(1.0, abs(steer["grow"])))  # and at 1.5 going forward
        self.push_feet, self.slack, self.going = PUSH_FEET, 1.0, 0.0
        self.sent, self.chasing = [], False
        self.drift, self.turning_at, self.slide, self.bias = (0.0, 0.0), 0.0, 0.0, 0.0

    def add(self, steps):
        self.todo += steps

    def replace(self, steps):
        self.todo, self.skip = list(steps), True

    # Every step is a generator: it yields one push at a time, 25 a second.
    def act(self, now, t):
        self.clock = now
        if self.flying is None:
            self.flying = self.life()
        if self.learner:
            f = self.learner.foresight
            self.yaws = [t for t in self.yaws if now - t < 0.9]
            self.clean = self.eyes.side - (self.turning_at / VIEW if self.yaws else 0.0)
            if self.eyes.blind() < 0.1:
                f.look(now, self.clean, self.eyes.grow, bool(self.yaws))
            real = self.eyes.eyes if isinstance(self.eyes, EyesAhead) else self.eyes
            self.steering.eyes = EyesAhead(real, f, lambda: self.clock, self.style["foresight"]) if self.style["foresight"] and not self.yaws else real
        self.track(now)
        try:
            push = next(self.flying)
        except StopIteration:
            return None
        if self.fallen(now, push):
            self.flight.cut("It's down: I told it to move and nothing moved, so I turned the motors off")
            return 0.0, 0.0, 0.0
        if self.learner:
            self.learner.foresight.pushed(now, push[0], push[1])
            if len(push) > 2 and abs(push[2]) > 0.03:
                self.yaws.append(now)
        return push

    def life(self):
        began, sent = self.clock, []                    # learn the drift first: what it takes, on average, to stay put
        while self.clock - began < LEARN:
            push = self.hold(self.clock)
            sent += [push[:2]] if self.clock - began > 1.5 else []
            yield push
        self.drift = tuple(float(max(-0.08, min(0.08, v))) for v in np.mean(sent, axis=0)) if sent else (0.0, 0.0)
        while True:
            if not self.todo:
                if self.now_step:
                    self.now_step = ""
                    self.say("Done. I'm holding still. What next?")
                yield self.hold(self.clock)
                continue
            step, self.skip = self.todo.pop(0), False
            if step["do"] == "takeoff":
                continue
            self.now_step = words(step)
            if step["do"] == "land":
                return                      # drone_fly lands when the job is over
            self.say(self.now_step + ".")
            ok = True
            for push in self.steps(step):
                if self.skip:
                    break
                if push is False:
                    ok = False
                    break
                yield push
            self.sight.want, self.chasing = "", False
            if not ok:
                self.why = "Landing: " + self.reason
                return
            if self.skip:
                yield from self.settle(0.6)

    def steps(self, s):
        return {"wait": lambda: self.stay(s["seconds"]), "turn": lambda: self.turn_by(s["degrees"]), "move": lambda: self.move(s["way"], s["feet"]),
                "up": lambda: self.climb(1), "down": lambda: self.climb(-1), "photo": self.photo, "scan": lambda: self.spin() if self.inside else self.peek(),
                "door": lambda: self.door(s["side"], s["through"]), "find": lambda: self.find(s["name"]), "goto": lambda: self.reach(s["name"]), "follow": lambda: self.follow(s["name"]),
                "place": lambda: self.place(s["name"]),
                "explore": lambda: self.explore(s["rooms"]), "room": lambda: self.seek(ROOMS[s["name"]], f"the {s['name']}"), "seek": lambda: self.seek([s["name"]], f"the {s['name']}"),
                "back": self.back, "tell": self.tell, "where": self.tell_where, "middle": self.middle, "face": lambda: self.turn_to_face(s["name"])}[s["do"]]()

    # ---- small moves ----
    def settle(self, seconds):
        until = self.clock + seconds
        while self.clock < until:
            yield self.hold(self.clock)

    def calm(self, longest=2.0):
        """Hold until it has really stopped. Turning or judging while still coasting is how it drifts."""
        while any(y for t, y in self.sent if self.clock - t < 0.8):
            yield self.fly_at(self.eyes.heading, 0.0)   # let a turn finish first, or the last of the spin looks like sliding
        if self.sent:
            self.sent = []
            self.fresh(self.clock)
        began = still = self.clock
        while self.clock - began < longest and self.clock - still < 0.35:
            if abs(self.eyes.side) > 0.07 or abs(self.eyes.grow) > 0.07 or self.eyes.blind() > 0.2:
                still = self.clock
            yield self.hold(self.clock)

    def looks(self, longest=2.5, need=4):
        """Hold still until there are enough fresh looks from right here."""
        yield from self.calm()
        began = self.look_from = time.time()
        while len(self.sight.since(began)) < need and time.time() - began < longest:
            yield self.hold(self.clock)

    def one_turn(self, toward, share=1.0):
        yield from self.calm()
        self.begin_turn(self.clock, toward, share)
        began = self.clock
        while not self.turning(self.clock, self.clock - began):
            yield self.push
        self.phase = "fly"
        if self.weak >= 3:
            self.reason = "it looks stuck against something (told it to turn, nothing moved)"
            yield False

    def turn_by(self, degrees):
        if not self.inside and abs(degrees) > 100 and self.todo and self.todo[0]["do"] == "back":
            self.owed = True                            # turn around in the room instead, where there is space
            return
        began, way = self.eyes.heading, 1 if degrees > 0 else -1
        for _ in range(int(abs(degrees) / 6) + 4):
            left = abs(degrees) - np.degrees(self.eyes.heading - began) * way
            if left < 7:
                return
            yield from self.one_turn(way, max(0.35, min(1.0, left / DEGREES)))

    def shove(self, forward, right=0.0, scary=0.45):
        """One short push, coast, brake. Returns early if something rushes at the camera."""
        began, way = self.clock, self.way * forward
        self.close = False
        self.fresh(self.clock)
        while (t := self.clock - began) < 2.1:
            self.close = self.close or (forward > 0 and self.eyes.grow > scary)
            self.size = self.eyes.grow_sum if t < 1.5 else self.size
            side = self.steering.push(self.clock) if not right else self.steering.steady()[0]
            if self.close and t < 1.1:
                began = self.clock - 1.1                # brake now
                t = 1.1
            if t < 0.5:
                yield side + right * MAX_PUSH, way * MAX_PUSH, 0.0
            elif 1.1 <= t < 1.5:
                yield side - right * MAX_PUSH, -way * MAX_PUSH, 0.0
            else:
                yield side, self.steering.stay(self.size) if t >= 1.5 else 0.0, 0.0
        yield from self.calm()
        self.origin = (self.eyes.x, self.eyes.y)        # this is the new spot to keep to while it turns and looks

    def move(self, way, feet):
        turned = np.degrees(self.eyes.heading - self.moved_facing) if self.moved else 0.0
        if not self.moved or abs(turned) > 45:              # after a turn, "back the way it came" is a different push
            half = abs((turned + 180) % 360 - 180) > 135
            self.moved = [({"forward": "back", "back": "forward", "left": "right", "right": "left"}[w], f) for w, f in self.moved] if half else []
        self.moved_facing = self.eyes.heading
        self.moved.append((way, feet))
        f, r = {"forward": (1, 0), "back": (-1, 0), "right": (0, 1), "left": (0, -1)}[way]
        for _ in range(max(1, min(8, round(feet / self.push_feet)))):
            yield from self.shove(f, r)
            if self.close:
                self.say("Something's close in front, so I stopped there.")
                return

    def climb(self, way):
        f = self.flight
        with f.lock:
            seconds = min(0.6, 1.5 - f.up_used) if way > 0 else 0.5
            if seconds > 0.1:
                f.up_used = max(0.0, f.up_used + way * seconds)
                f.sticks, f.step_end = (0, 0, 0.35 * way, 0), self.clock + seconds
        yield from self.settle(1.5)
        self.fresh(self.clock)

    def photo(self):
        yield from self.settle(1.0)
        self.eyes.video.photo()
        self.say("Got the picture. It's in your photos folder.")

    # ---- looking for something ----
    def slow(self):
        """1 when looks come quickly. More on a slow or busy laptop, so it waits longer before giving up."""
        return max(1.0, min(2.2, 3.4 * self.sight.speed))

    def bearing(self, get, when, need=2):
        """Which way it is, as a compass heading, from the last few looks. It keeps working while
        turning, because every look remembers which way the drone was facing."""
        got = [(a["facing"] + ((g["left"] + g["right"]) / 2 - 0.5) * VIEW, g, a["at"]) for a in self.sight.since(when)[-4:] if (g := get(a))]
        if len(got) < need:
            return None
        last = got[-1][0]
        same = [b for b, *_ in got if abs(b - last) < 0.17]
        self.spot, self.spot_at = got[-1][1], got[-1][2]
        return float(np.mean(same)) if len(same) >= need else None

    def yaw_to(self, want):
        """A gentle turn push toward a heading. Harder the further off it is."""
        off = want - self.eyes.heading
        return 0.0 if abs(off) < 0.035 else self.turn["way"] * float(np.sign(off)) * min(0.42, 0.14 + 0.55 * abs(off))

    def ahead(self, speed):
        """Forward push that works toward a speed, judged from its pushes and from how things grow."""
        gap = min(0.1, max(0.0, self.clock - getattr(self, "ahead_at", self.clock)))
        self.ahead_at = self.clock
        if self.creep is not None and self.eyes.blind() < 0.2:      # slow work: also learn whatever keeps pushing it forward or back
            off = self.eyes.grow * self.far - self.going
            self.going += (1.4 * off + self.creep) * gap
            self.creep = max(-1.0, min(1.0, self.creep + 0.6 * off * gap))
            push = max(-0.15, min(0.15, 0.16 * (speed - self.going) - self.creep / GAIN))
            self.going += push * GAIN * gap
            return self.way * push * self.ease_on + self.drift[1]
        push = max(-0.12 if self.chasing else -0.3 if speed == 0 else -0.2, min(0.24, 0.11 * (speed - self.going)))
        self.going += push * GAIN * gap
        if self.eyes.blind() < 0.2 and (not self.chasing or self.eyes.grow < 0):    # someone walking closer isn't the drone moving
            back = self.eyes.grow < -0.03               # things shrinking means sliding backward, and there's no eye back there: act fast
            self.going += (max(-3.0, min(4.0, self.eyes.grow * (14 if back else 8))) - self.going) * (2.0 if back else 0.5) * gap
        return self.way * push * self.ease_on + self.drift[1]

    def weigh_turns(self, seen, turning, gap):
        """How much its own turns really move the picture. Turning comes and goes in seconds and sliding
        doesn't, so the part of the motion that comes and goes with the turning IS the turning."""
        m = self.mix
        m[0] += (seen - m[0]) * gap / 1.7
        m[1] += (turning - m[1]) * gap / 1.7
        a, b = turning - m[1], seen - m[0]
        m[2], m[3] = m[2] + a * b * gap, m[3] + a * a * gap
        self.turn_gain = max(0.6, min(1.6, (m[2] + 0.02) / (m[3] + 0.02)))

    TURN, SETTLE, step_width = 0.8, 0.8, 0.85      # bigger, quicker turns than the room scan makes

    def fly_at(self, want, speed):
        """Fly toward a heading while cancelling any sideways slide. The camera sees turning and sliding
        as the same thing, so it works out how much turning its own pushes cause: the rest is sliding."""
        gap = min(0.1, max(0.0, self.clock - getattr(self, "fly_clock", self.clock)))
        self.fly_clock = self.clock
        yaw = self.yaw_to(want)
        self.sent = [x for x in self.sent if self.clock - x[0] < 1.0] + [(self.clock, yaw * self.turn["way"])]
        arrived = next((y for t, y in reversed(self.sent) if self.clock - t >= DELAY), 0.0)
        self.turning_at += (arrived * TURN_GAIN - self.turning_at) * min(1.0, gap * TURN_LAG)
        if self.eyes.blind() < 0.2:
            self.weigh_turns(self.eyes.side * VIEW, self.turning_at, gap)
        slide = 0.0 if self.eyes.blind() > 0.2 else self.eyes.side * VIEW - self.turning_at * self.turn_gain      # sideways, as a share of the distance
        if self.style["foresight"] and self.learner and self.learner.foresight.ready(self.clock) and self.learner.foresight.good(0):
            slide += self.style["foresight"] * VIEW * (self.learner.foresight.next[0] - self.clean)     # how it will be sliding when this push lands
        self.slide += (slide - self.slide) * min(1.0, gap * 5)
        off = self.slide - self.drift_to                # drift_to: how it is meant to be sliding. 0 except when easing back to a spot
        self.bias = max(-0.06, min(0.06, self.bias - BIAS * self.ease * off * gap))
        lean = max(-0.2, min(0.2, -(self.soft or self.style["lean"]) * self.ease * off + self.bias))
        self.soft = None
        return self.drift[0] + self.across * lean, self.ahead(speed), yaw

    def spin(self, seen=lambda: False, way=1, around=2.05 * np.pi):
        """Turn all the way around over one spot. It keeps a running guess of where it has slid to,
        while turning too, and eases back. Stops early when seen() says so."""
        yield from self.calm(1.5)
        self.steady, self.going, self.slide, self.bias, self.creep = False, 0.0, 0.0, 0.0, 0.0
        start, here, last, idle = self.eyes.heading, np.zeros(2), self.clock, self.clock
        base = self.knows()
        aim, rest, stuck, near, away = start, self.clock + 0.9, 0, 0.0, 0.0
        while abs(self.eyes.heading - start) < around and not seen():
            if self.clock > rest and abs(aim - self.eyes.heading) < 0.12:
                aim, rest, idle = aim + way * SWING, self.clock + 1.7, self.clock
            elif self.clock - idle > 5:                 # told it to turn, and it hasn't
                stuck, idle, aim = stuck + 1, self.clock, self.eyes.heading + way * SWING
                if stuck >= 3:
                    self.reason = "it looks stuck against something (told it to turn, nothing moved)"
                    yield False
            gap, last = min(0.1, self.clock - last), self.clock
            c, n = np.cos(self.eyes.heading), np.sin(self.eyes.heading)
            if self.knows(1.5) is not None and base is not None:    # it can see where it is: no need to guess
                o = np.radians(self.where.offset)
                d = self.at - base
                here = 0.7 * here + 0.3 * np.array([d[0] * np.cos(o) - d[1] * np.sin(o), d[0] * np.sin(o) + d[1] * np.cos(o)])
            here += np.array([self.slide * AWAY * c + self.going * n, self.going * c - self.slide * AWAY * n]) * gap
            home = np.clip(-HOMING * np.array([here[0] * c - here[1] * n, here[0] * n + here[1] * c]), -1.0, 1.0)
            # A wall close in front slides by fast. The room is behind it then, so back off before turning on.
            near += (abs(self.slide) + max(0.0, self.eyes.grow) - near) * gap * 3
            if near > NEAR and self.clock > away + 1.0:
                away = self.clock + 1.3
                here -= 1.5 * np.array([-n, -c])        # and hold there, not where it was
            if self.clock < away:
                home[1], rest, idle = -1.2, self.clock + 0.4, self.clock
                aim = self.eyes.heading
            self.drift_to = home[0] / AWAY
            yield self.fly_at(aim, float(home[1]))
        self.drift_to, self.creep = 0.0, None
        self.steady = True
        self.fresh(self.clock)

    def search(self, get, name, side=None, must=True):
        """Turn smoothly until it shows up, then stop facing it. The way is left in self.aimed."""
        self.steady, self.going, way, self.aimed = True, 0.0, -1 if side == "left" else 1, None
        yield from self.calm(1.5)
        when, began = time.time(), self.clock
        def seen():
            self.aimed = self.bearing(get, max(time.time() - 1.4 * self.slow(), when))
            return self.aimed is not None
        while self.clock - began < 1.2 * self.slow() and not seen():        # maybe it's already in view
            yield self.hold(self.clock)
        if not self.sight.latest():
            self.reason = "my sight isn't answering"
            yield False
        if self.aimed is None:
            yield from self.spin(seen, way)
        if self.aimed is None:
            self.reason = f"I looked all the way around and couldn't find {name}"
            if not must:
                return
            yield False
        until, self.steady = self.clock + 1.6, False
        while self.clock < until and abs(self.aimed - self.eyes.heading) > 0.06:
            self.aimed = self.bearing(get, time.time() - 0.9 * self.slow()) or self.aimed
            yield self.fly_at(self.aimed, 0.0)
        self.steady = True
        self.fresh(self.clock)
        yield from self.calm(1.0)

    def could_be_door(self, a, g):
        """In your room there is one door and it knows which way that is, so a bright window isn't one."""
        if not self.where or self.where.offset is None or not self.inside:
            return True
        way = np.degrees(a["facing"] + ((g["left"] + g["right"]) / 2 - 0.5) * VIEW) + self.where.offset
        return abs((way - self.where.bearing("door") + 180) % 360 - 180) < 35

    def best_door(self, side=None):
        def get(a):
            d = [g for g in a.get("doors", []) if g["sure"] >= 0.38 and self.could_be_door(a, g)]
            if side and len(d) > 1:
                d.sort(key=lambda g: g["left"], reverse=side == "right")
            return d[0] if d else None
        return get

    def stop_here(self):
        """Brake, then hold."""
        began = self.clock
        while self.clock - began < 1.7 and (self.going > 0.25 or (self.clock - began > 0.5 and self.eyes.grow > 0.1)):
            yield self.fly_at(self.eyes.heading, 0.0)
        self.steady, self.going = True, 0.0
        self.fresh(self.clock)
        yield from self.calm(1.2)
        self.origin = (self.eyes.x, self.eyes.y)

    def door(self, side, through, first=None, name="an open doorway", must=True):
        if self.where and self.where.heading() is not None and self.inside and not side:
            yield from self.known_door(through)
            if self.went:
                return
        first, tries, wide, self.going, trail = first or self.best_door(side), 0, 0.0, 0.0, []
        full = None                                     # when it last saw both sides of the frame, and how wide it was
        self.sight.want = "door"                        # only look for doorways, which is quicker
        faced = self.eyes.heading
        yield from self.search(first, name, side, must)
        if self.aimed is None:
            return
        self.pick_style(self.eyes.heading - faced, self.spot.get("feet"))
        self.say("I see an open doorway. " + ("Going for it." if through else "Flying up to it."))
        def get(a):                                     # from now on, only the one we picked
            near = [g for g in a.get("doors", []) if g["sure"] >= 0.3 and abs(a["facing"] + ((g["left"] + g["right"]) / 2 - 0.5) * VIEW - self.aimed) < 0.2]
            return max(near, key=lambda g: g["right"] - g["left"]) if near else None
        began = seen_at = self.clock
        self.steady = False
        while True:                                     # fly and steer at the same time
            at = self.bearing(get, time.time() - self.slow())
            if at is not None:
                self.aimed += 0.25 * (at - self.aimed)
                seen_at = self.clock
                if all(self.spot["edges"]) and (not trail or self.clock - trail[-1][0] > 0.15):
                    full = (self.spot_at, self.spot["right"] - self.spot["left"])
                    trail = (trail + [(self.clock, 2.6 / max(0.05, (self.spot["right"] - self.spot["left"]) * VIEW))])[-12:]
                wide = 0.7 * wide + 0.3 * (self.spot["right"] - self.spot["left"]) if wide else self.spot["right"] - self.spot["left"]
            if wide > EDGE_GONE or (wide > 0.6 and self.clock - seen_at > 0.8 * self.slow()):
                break                                   # it fills the view: we're there
            if not through and wide > 0.55:
                yield from self.stop_here()
                self.say("I'm in front of the doorway.")
                return
            if self.clock - seen_at > 1.6 * self.slow() or self.clock - began > 40:
                tries += 1
                yield from self.stop_here()
                if tries > 2:
                    self.graded(0.3, "lost sight of the doorway")
                    self.reason = "I kept losing sight of the doorway"
                    yield False
                self.say("Lost it. Looking again.")
                yield from self.search(first, "the doorway again")
                began = seen_at = self.clock
                wide, self.steady = 0.0, False
                continue
            if self.eyes.grow > 1.1 and self.eyes.points > 20:
                yield from self.stop_here()
                self.graded(0.2, "nearly hit something")
                self.reason = "something came up fast in front of me and it isn't the doorway"
                yield False
            off = abs(self.aimed - self.eyes.heading)
            yield self.fly_at(self.aimed, self.style["cruise"] if off < 0.12 else 0.6)
        self.say("Going through.")
        trail = [x for x in trail if trail[-1][0] - x[0] < 2.2]
        pace = -float(np.polyfit([x[0] for x in trail], [x[1] for x in trail], 1)[0]) if len(trail) > 4 else self.style["cruise"]     # how fast the doorway was really coming
        pace = max(1.2, min(3.5, 0.5 * (max(1.2, self.going) + pace)))
        if full:                                        # that look is already old: it has kept flying since
            far = max(0.5, 2.6 / (full[1] * VIEW) - pace * (time.time() - full[0])) + BEYOND
        else:
            far = 3.0 + BEYOND
        heading, gone, last = self.aimed, 0.0, self.clock
        self.going = max(self.going, pace)
        far -= 0.25 * pace + pace * pace / 7            # it takes this long to stop
        while gone < far:
            gone += max(self.going + 0.3, 0.8) * min(0.1, self.clock - last)
            last = self.clock
            side_push = 0.0
            for a in self.sight.since(time.time() - 0.5)[-1:]:       # one door frame still showing: ease away from it
                for g in a.get("doors", [])[:1]:
                    if g["edges"][0] != g["edges"][1] and g["right"] - g["left"] > 0.35:
                        side_push = SIDESTEP if g["edges"][0] else -SIDESTEP
            if self.eyes.grow > 0.6 and gone > far - BEYOND and self.eyes.points > 20:
                self.say("Something's close in front, so I'm stopping here.")
                break
            push = self.fly_at(heading, self.style["cruise"] if gone < far - BEYOND else 1.0)     # past the frame: slow down
            yield push[0] + self.across * side_push, push[1], push[2]
        yield from self.stop_here()
        self.came_in = heading
        self.graded(1.0 - min(0.15, max(0.0, self.clock - began - 12) * 0.01), "through")
        self.say("I'm through.")

    # ---- knowing where it is ----
    def fallen(self, now, push):
        """Lying on the floor it still sees fine, but no push changes the picture. In the air one always does."""
        trying = max(abs(push[0]), abs(push[1]), abs(push[2])) > 0.18
        if not (trying and self.eyes.still() > 1.0 and self.eyes.points > 25):
            self.stuck_since = None
            return False
        self.stuck_since = self.stuck_since or now
        return now - self.stuck_since > 1.5

    def track(self, now):
        """Where it is in the room, in feet: slid along by the picture, pulled straight by every place fix."""
        if not self.where:
            return
        gap, self.last_act = min(0.1, now - self.last_act), now
        h = self.where.heading()
        if self.at is not None and h is not None:
            h = np.radians(h)
            if abs((self.where.heading() + 180) % 360 - 180) < 45:      # facing the door side, so it knows how far off that wall is
                self.far = max(1.2, min(8.0, (HALL if not self.inside or abs(self.at[0]) < 1.0 else 0.0) - self.at[1]))
            else:
                self.far = 5.0
            far = self.far if self.eyes.blind() < 0.2 else 0.0
            right = max(-3.0, min(3.0, self.clean * VIEW * far)) if not self.yaws else max(-2.0, min(2.0, self.slide * far))
            ahead = max(-3.0, min(3.0, self.eyes.grow * far))
            self.at = self.at + np.array([right * np.cos(h) + ahead * np.sin(h), ahead * np.cos(h) - right * np.sin(h)]) * gap
            self.trail = [t for t in self.trail if now - t[0] < 3] + [(now, self.at)]
        here = self.where.spot(now)
        if here and here["at"] > self.used_fix:
            self.used_fix = here["at"]
            seen = np.array([here["x"], here["y"]])
            if self.at is None or not self.trail:
                self.at, self.trail = seen, [(now, seen)]
            else:                                       # the picture was taken a moment ago: compare with where it was then
                then = min(self.trail, key=lambda t: abs(t[0] - here["at"]))[1]
                off = np.clip(seen - then, -1.5, 1.5) * 0.45
                self.at = self.at + off
                self.trail = [(t, a + off) for t, a in self.trail]
            if self.start is None and self.now_step == "":
                self.start = self.at

    def knows(self, old=3.0):
        """The spot it is at, if it has been sure of it lately."""
        return self.at if self.where and self.at is not None and self.clock - self.used_fix < old else None

    def room_turn(self, degrees):
        """From the room's compass to the drone's own, for steering."""
        return self.eyes.heading + np.radians((degrees - self.where.heading() + 180) % 360 - 180)

    def glide(self, spot, degrees, top=1.0):
        """One tick toward a spot in the room, facing a way."""
        h = np.radians(self.where.heading())
        e = np.clip(PULL * (np.array(spot, float) - self.at), -top, top)
        self.drift_to = (e[0] * np.cos(h) - e[1] * np.sin(h)) / self.far
        off = (degrees - self.where.heading() + 180) % 360 - 180
        self.soft = SOFT * min(1.3, self.far / 5)                                # gentler sideways than usual: it has a spot to hold, not only a speed
        return self.fly_at(self.eyes.heading if abs(off) < 11 else self.room_turn(degrees), float(e[0] * np.sin(h) + e[1] * np.cos(h)))

    def glide_to(self, spot, degrees, near=0.4, limit=22.0, top=None):
        """Fly to a spot in the room and stay on it a moment. self.arrived says if it did."""
        top = top or TOP
        began, good, lost, self.arrived, self.steady, self.creep = self.clock, None, 0.0, False, False, 0.0
        while self.clock - began < limit and self.where.heading() is not None:
            if self.knows(1.8) is None:                 # don't fly on a guess: stay put until it recognizes something
                self.drift_to, lost = 0.0, lost + 0.04
                if lost > 6:
                    break
                yield self.fly_at(self.eyes.heading if lost < 2.5 else self.room_turn(degrees), 0.0)
                continue
            lost = max(0.0, lost - 0.02)
            off = abs((degrees - self.where.heading() + 180) % 360 - 180)
            good = (good or self.clock) if np.hypot(*(self.at - spot)) < near and off < 16 else None
            if good and self.clock - good > 0.6:
                self.arrived = True
                break
            yield self.glide(spot, degrees, top)
        self.creep, self.drift_to = None, 0.0

    def face(self, degrees, tries=3):
        """Turn to a way in the room, checking against what it recognizes, not only its own compass."""
        for _ in range(tries):
            off = (degrees - self.where.heading() + 180) % 360 - 180
            if abs(off) < 12:
                return
            began = self.eyes.heading
            yield from self.spin(lambda: abs(self.eyes.heading - began) >= abs(np.radians(off)) - 0.08, 1 if off > 0 else -1)
            until = self.clock + 1.2
            while self.clock < until:                   # a moment to recognize something
                yield self.hold(self.clock)

    def known_door(self, through):
        """Through your doorway by the map: turn to it, line up with the gap, then straight along that line.
        self.went is None when the map couldn't help and it should go by sight."""
        self.went, self.sight.want = None, "door"
        yield from self.face(self.where.bearing("door"))
        until = self.clock + 5
        while self.knows() is None and self.clock < until:
            yield self.hold(self.clock)
        if self.knows() is None:
            yield from self.face(self.where.bearing("door"))
            until = self.clock + 5
            while self.knows() is None and self.clock < until:
                yield self.hold(self.clock)
        if self.knows() is None:
            return
        self.say(f"I know where I am. The door is about {np.hypot(*self.at):.0f} feet away. " + ("Lining up." if through else "Going up to it."))
        for _ in range(3):
            yield from self.glide_to(LINE_UP, 0.0)
            if self.where.part_open():
                self.reason = "the door is only part open, and the gap is too tight for me. Open it all the way and I'll go through"
                yield False
            if not self.arrived:
                continue
            if not through:
                self.went = True
                return
            self.say("Lined up. Going through.")
            self.steady, self.creep, began, missed = False, 0.0, self.clock, False
            quick = bool(self.todo) and self.todo[0]["do"] in ("back", "turn")  and any(t["do"] == "back" for t in self.todo[:2])
            past = 1.0 if quick else PAST               # coming straight back: only as far out as it needs to be
            while self.at[1] < past and self.clock - began < 12:
                aim = (GAP, min(past + 0.8, self.at[1] + 2.4))
                yield self.glide(aim, 0.0, THROUGH)
                if self.at[1] < -1.9 and abs(self.at[0] - GAP) > 0.5 or self.at[1] < -1.0 and self.knows(4.0) is None:
                    missed = True                       # off the line while there is still room to stop
                    break
            self.creep, self.drift_to = None, 0.0
            yield from self.stop_here()
            if not missed:
                self.went, self.came_in, self.inside = True, self.room_turn(0.0), False
                self.say("I'm through.")
                return
            self.say("I slid off the line, so I'm backing up to try again.")
        self.reason = "I couldn't line up with the doorway. Opening the door all the way gives me more room"
        yield False

    def stay(self, seconds):
        """Hover over one spot, by the map when it can see where it is."""
        began, spot = self.clock, None
        self.steady = True
        while self.clock - began < seconds:
            if self.knows(1.5) is not None and abs((self.where.heading() + 180) % 360 - 180) < 60:
                if spot is None:
                    spot, face, self.steady, self.creep = self.at, self.where.heading(), False, 0.0
                yield self.glide(spot, face)
            else:
                if spot is not None:
                    spot, self.steady, self.creep, self.drift_to = None, True, None, 0.0
                    self.fresh(self.clock)
                yield self.hold(self.clock)
        self.steady, self.creep, self.drift_to = True, None, 0.0
        self.fresh(self.clock)

    def middle(self):
        if self.where and self.where.heading() is not None:
            yield from self.face(0.0)
        if self.knows() is None:
            self.say("I can't tell where I am well enough for that yet.")
            return
        yield from self.glide_to(MIDDLE, 0.0)

    def turn_to_face(self, name):
        way = self.where.bearing(name) if self.where and self.where.heading() is not None else None
        if way is not None:
            yield from self.face(way)
        elif name == "door":
            yield from self.search(self.best_door(), "an open doorway")
        else:
            yield from self.find(name)

    def tell_where(self):
        yield from self.settle(1.5)
        self.say(self.where.words() if self.where else "I don't have your room's structure yet.")

    # ---- learning which way of flying works here ----
    def pick_style(self, turned, feet):
        if self.learner:
            place = situation(turned, feet)
            self.style = self.learner.styles.pick(place, self.learner.foresight.good())
            self.trying = (place, self.style)

    def graded(self, score, why):
        if self.learner and self.trying:
            self.learner.styles.score(*self.trying, score, why)
            self.trying = None

    # ---- goals: it works out the steps itself, room by room ----
    def seen_here(self, since):
        """Everything it is fairly sure it has seen in the last look around, most often first."""
        count = {}
        for a in self.sight.since(since):
            for g in a.get("things", []):
                if g["sure"] > (0.55 if g["name"] == "refrigerator" else 0.4):
                    count[g["name"]] = count.get(g["name"], 0) + 1
        return [n for n in sorted(count, key=count.get, reverse=True) if count[n] > 1]

    def guess_room(self, things):
        fit = {r: sum(n in things for n in names) for r, names in ROOMS.items()}
        best = max(fit, key=fit.get)
        return best if fit[best] else ""

    def new_door(self, get=None):
        """The best open doorway that isn't the one it just came in through."""
        def pick(a):
            home = None if self.came_in is None else self.came_in + np.pi
            ok = [g for g in a.get("doors", []) if g["sure"] >= 0.38 and (home is None or abs(np.angle(np.exp(1j * (a["facing"] + ((g["left"] + g["right"]) / 2 - 0.5) * VIEW - home)))) > 0.9)]
            return ok[0] if ok else None
        return pick

    def look_round(self):
        began = time.time()
        self.sight.want = "anything"
        yield from self.spin()
        things = self.seen_here(began)
        self.rooms.append(things)
        room = self.guess_room(things)
        self.say((f"This looks like the {room}. " if room else "") + ("I see " + ", ".join(things[:5]) + "." if things else "I don't recognize anything in here."))

    def next_room(self):
        """Through a doorway it hasn't used. Leaves self.moved False if there isn't one."""
        self.moved, before = False, self.came_in
        yield from self.door(None, True, self.new_door(), "another doorway", must=False)
        self.sight.want = ""
        self.moved = self.aimed is not None and self.came_in is not before

    def explore(self, rooms):
        yield from self.look_round()
        for n in range(rooms - 1):
            yield from self.next_room()
            if not self.moved:
                self.say("There's no other open doorway from here.")
                break
            yield from self.look_round()
        self.say(f"That's {len(self.rooms)} room{'s' if len(self.rooms) != 1 else ''} looked at.")

    def seek(self, names, title):
        """Look here. If it isn't here, try the next room, and the next."""
        def get(a):
            g = [x for x in a.get("things", []) if (x["name"] in names or ("dog" in names and x["name"] == "cat")) and x["sure"] > (0.55 if x["name"] == "refrigerator" else 0.35)]
            return max(g, key=lambda x: x["sure"]) if g else None
        for n in range(ROOMS_MOST):
            self.sight.want = names[0]
            yield from self.search(get, title, must=False)
            if self.aimed is not None:
                self.say(f"Found {title}." if len(names) == 1 else f"I see a {self.spot['name']}, so this should be {title}.")
                return
            if n == ROOMS_MOST - 1:
                break
            self.say(f"Not in here. Trying another room for {title}.")
            yield from self.next_room()
            if not self.moved:
                break
        self.reason = f"I couldn't find {title} in the rooms I could get to"
        yield False

    def peek(self):
        """Look at the hall from where it came out. The hall is too tight to turn in, so it doesn't."""
        self.say("The hall is too tight for me to spin in, so I'm looking straight ahead.")
        yield from self.stay(2.5)
        things = self.seen_here(time.time() - 25)
        self.say("Out here I see " + ", ".join(things[:5]) + "." if things else "I don't recognize anything out here.")

    def reverse_out(self):
        """Back through the doorway without turning around, so it can still see where it is. self.arrived says if it made it."""
        self.say("The hall is tight, so I'm backing out the way I came.")
        self.steady, self.creep, began, self.arrived = False, 0.0, self.clock, False
        while self.at[1] > LINE_UP[1] + 0.4 and self.clock - began < 16:
            if self.at[1] > 0.7 and (abs(self.at[0] - GAP) > 0.45 or self.knows(1.8) is None):
                yield self.glide((GAP, 1.2), 0.0)        # not lined up: wait for it before going in
            else:
                yield self.glide((GAP, self.at[1] - 2.2), 0.0, 1.2)
        self.creep, self.drift_to = None, 0.0
        self.arrived = self.at[1] <= LINE_UP[1] + 0.5
        yield from self.stop_here()

    def back(self):
        """Back to where it started: through the doorway again if it went out, then over to the spot."""
        if not self.inside and self.where and self.where.heading() is not None and abs(self.where.heading()) < 60:
            yield from self.reverse_out()
            if self.arrived:
                self.came_in, self.inside = None, True
                self.say("I'm back in the room.")
                yield from self.glide_to(self.start if self.start is not None else MIDDLE, 0.0)       # open space first
                if self.owed:
                    self.owed = False
                    self.say("I skipped the turn-around, because backing out is safer than spinning in the hall.")
                return
        if self.came_in is not None:
            off = float(np.degrees(np.angle(np.exp(1j * (self.came_in + np.pi - self.eyes.heading)))))
            if abs(off) > 12:
                yield from self.turn_by(off)
            self.came_in, was = None, self.inside
            yield from self.door(None, True)
            self.came_in, self.inside = None, True
            if not was:
                self.say("I'm back in the room.")
            return
        if self.start is not None and self.where.heading() is not None:
            if self.knows() is None:
                yield from self.face(0.0)
            if self.knows() is not None:
                yield from self.glide_to(self.start, self.where.heading() if self.knows(1.0) is not None else 0.0)
                return
        for way, feet in reversed(self.moved):
            yield from self.move({"forward": "back", "back": "forward", "left": "right", "right": "left"}[way], feet)
        if not self.moved:
            self.say("I haven't gone anywhere yet, so I'm already where I started.")
        self.moved = []

    def tell(self):
        yield from self.look_round()

    def named(self, name):
        def get(a):
            g = [x for x in a.get("things", []) if x["name"] == name or {name, x["name"]} == {"dog", "cat"}]     # in dim light it mixes these up
            return max(g, key=lambda x: x["sure"]) if g else None
        return get

    def find(self, name):
        self.sight.want = name
        yield from self.search(self.named(name), f"the {name}")
        self.say(f"There's the {name}.")

    def reach(self, name):
        """Fly to a thing while steering at it. Stays well back from anyone with a face."""
        yield from self.find(name)
        yield from self.chase(name, 0.34 if name in ("person", "dog", "cat") else 0.6, False)
        self.say(f"I'm at the {name}.")

    def follow(self, name):
        self.sight.want = name
        yield from self.search(self.named(name), f"a {name}")
        self.say(f"I see the {name}. Following. Say stop or land any time.")
        yield from self.chase(name, 0.4 if name == "person" else 0.28, True)

    def chase(self, name, size, keep_going):
        """Keep it in the middle and at the right size in the picture: too small, move in. Too big, back off."""
        get, seen_at, began, wide, way = self.named(name), self.clock, self.clock, size, 1
        self.steady, self.going, parked, self.chasing = False, 0.0, False, True
        while True:
            at = self.bearing(get, time.time() - self.slow())
            if at is not None:
                self.aimed, seen_at, g = self.aimed + 0.5 * (at - self.aimed), self.clock, self.spot
                wide += 0.5 * (max(g["right"] - g["left"], 0.4 * (g["bottom"] - g["top"])) - wide)
                way = 1 if self.aimed > self.eyes.heading else -1
            gone = self.clock - seen_at
            if not keep_going and wide > size:
                break
            if keep_going and self.clock - began > 45:
                self.say("I've followed for 45 seconds, so I'm holding here. Say follow me again to carry on.")
                break
            if gone > (2.0 if keep_going else 1.6) or (not keep_going and self.clock - began > 45):
                yield from self.stop_here()
                self.say(f"Lost the {name}. Looking.")
                yield from self.search(get, f"the {name} again", "left" if way < 0 else "right")
                self.say(f"There's the {name}." if name != "person" else "There you are.")
                seen_at, self.steady, wide = self.clock, False, size
                continue
            if self.eyes.grow > 0.9 and self.eyes.points > 20:
                yield from self.stop_here()
                self.steady = False
            off = abs(self.aimed - self.eyes.heading)
            # Too close: it holds still. There is no camera at the back, so it never flies backward blind.
            speed = 0.0 if gone > 0.6 or wide > size - 0.05 else CRUISE * min(1.0, 3.0 * (size - wide) / size)
            if speed == 0.0 and off < (0.2 if parked else 0.07) and self.going < 0.4:
                if not parked and any(y for t, y in self.sent if self.clock - t < 0.8):
                    yield self.fly_at(self.eyes.heading, 0.0)       # let the turn finish, or the last of the spin looks like sliding
                    continue
                if not parked:
                    self.fresh(self.clock)
                    parked, self.going = True, 0.0
                yield self.hold(self.clock)
                continue
            parked = False
            yield self.fly_at(self.aimed, speed if off < 0.2 else min(speed, 0.5))
        yield from self.stop_here()

    def place(self, name):
        """Saved places use the regular bot's own go-to skill."""
        from drone_skills import GoTo
        g = GoTo(self.eyes, self.steer, self.places, name)
        g.steering = self.steering
        try:
            while True:
                if g.phase != "turn" and g.began:
                    g.origin = (self.eyes.x, self.eyes.y)   # same reason
                push = g.step(self.clock)
                self.steady = g.steady
                if push is None:
                    break
                yield push
        finally:
            self.places.want = ""
        self.steady = True
        if g.why:
            self.reason = g.why.replace("Landing: ", "")
            yield False
        self.fresh(self.clock)
        self.say(f"I think I'm at {name}.")

    def finish(self):
        self.finished, self.sight.want = not self.why, ""
        return self.why or "Landing: all done"
