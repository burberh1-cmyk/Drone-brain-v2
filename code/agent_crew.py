"""The crew: four small helpers, each with one job. They run on this laptop, no internet.

Checker   on the ground: is it fit to fly?
Spotter   in the air: is it starting to rock? Softens the steering first, lands it if that fails.
Reviewer  after every landing: what happened, in plain words, compared with the flights before.
Trainer   on the ground: re-measures how the drone answers a push. New numbers are only used if
          they predict flights they were not shown better, and it goes back if flying gets worse.

The Checker and Reviewer only talk. The Spotter may soften or land. The Trainer may only change
settings/motion.json, inside the limits in drone_run.py. None of them can take off.
"""
import glob
import json
import os
import threading
import time

import numpy as np

from drone_files import setting
from drone_run import BASE, MOTION_FILE, load_motion

REVIEWS = setting("reviews.jsonl")
TIRED = 300             # seconds flown on one battery
STEP = 0.05


def read(path):
    """One recording: pushes [t, right, forward, turn], pictures [t, side, grow], holds [t, side_sum, grow_sum], events."""
    push, eyes, hold, events = [], [], [], []
    with open(path) as f:
        for line in f:
            try:
                t, kind, v = json.loads(line)
                if kind == "sent":
                    b = bytes.fromhex(v)
                    if len(b) == 8:
                        push.append((t, (b[1] - 128) / 127, (b[2] - 128) / 127, (b[4] - 128) / 127))
                elif kind == "eyes":
                    eyes.append((t, v[0], v[1]))
                elif kind == "steer":
                    hold.append((t, v[2], v[3], v[0]))
                elif kind in ("land", "cut"):
                    events.append((t, kind, str(v)))
            except (ValueError, TypeError, IndexError):
                continue
    return np.array(push), np.array(eyes), np.array(hold), events


def newest(count):
    return sorted(glob.glob("flights/*/data_*.jsonl"), key=os.path.basename)[-count:]


class Spotter:
    """Looks for big swings, one after another. A normal wobble grows and shrinks again."""
    BIG, GROW, SWINGS = 0.35, 1.15, 4
    STEADY = 0.30               # or four swings in a row this fast, growing or not

    def __init__(self, flight, eyes, say):
        self.flight, self.eyes, self.say = flight, eyes, say
        self.clear()
        self.softened, self.trip = False, 0.0
        self.doing = "Waiting for a flight"

    def clear(self):
        self.sign, self.peak, self.swings = 0, 0.0, []

    def growing(self, now, speed):
        """Feed it the sideways speed. True when the last few swings each beat the one before."""
        sign = 1 if speed > 0.05 else -1 if speed < -0.05 else self.sign
        if sign != self.sign:
            if self.sign:
                self.swings = (self.swings + [(now, self.peak)])[-self.SWINGS:]
            self.sign, self.peak = sign, 0.0
        self.peak = max(self.peak, abs(speed))
        s = self.swings
        if len(s) < self.SWINGS or now - s[0][0] > 8 or now - s[-1][0] > 2.5:
            return False
        return min(p for _, p in s) > self.STEADY or s[-1][1] > self.BIG and all(b[1] > a[1] * self.GROW for a, b in zip(s, s[1:]))

    def step(self, now):
        f, e = self.flight, self.eyes
        if f.state != "flying":
            self.clear()
            self.softened, self.doing = False, "Waiting for a flight"
            return
        self.doing = "Watching. Steering softened" if self.softened else "Watching for rocking"
        if now - f.started < 3.2 or now < e.turn_until + 0.4 or e.blind() > 0.2 or any(f.sticks):
            return self.clear()             # climbing, turning, blind or flown by hand: swings mean nothing
        if not self.growing(now, e.side):
            return
        self.clear()
        if not self.softened and f.pilot:
            self.softened, self.trip = True, now
            f.pilot.soften()
            return self.say("Spotter: it was starting to rock, so I softened the steering.")
        f.land("Landing: it kept rocking harder, so the Spotter landed it")


class Reviewer:
    def __init__(self, say):
        self.say, self.book, self.doing = say, [], "No flights to review yet"
        try:
            with open(REVIEWS) as f:
                self.book = [json.loads(x) for x in f if x.strip()][-400:]
        except (OSError, ValueError):
            pass
        if self.book:
            self.doing = self.book[-1]["words"]

    @staticmethod
    def measure(path):
        push, eyes, hold, events = read(path)
        if len(push) < 50 or len(eyes) < 40:
            return None
        moving = push[np.abs(push[:, 1:]).max(axis=1) > 0.02, 0]
        if not len(moving):
            return None
        up, end = moving[0], events[0][0] if events else eyes[-1, 0]
        if end - up < 2:
            return None
        out = {"file": os.path.basename(path), "seconds": round(end - up, 1), "why": events[0][2] if events else "",
               "crashed": any(k == "cut" and v.startswith(("Crash", "Not moving", "It's down")) for _, k, v in events)}
        flying = eyes[(eyes[:, 0] > up + 3) & (eyes[:, 0] < end)]
        gaps = np.diff(flying[:, 0]) if len(flying) > 1 else np.array([])
        out["blind"] = round(float(gaps[gaps > 0.3].sum() / max(0.1, end - up - 3)), 2)
        turns = push[np.abs(push[:, 3]) > 0.03, 0]
        out["turns"] = int((np.diff(turns) > 0.6).sum() + 1) if len(turns) else 0
        # how far it wandered, in 4 second pieces with no turning, so long and short flights compare fairly
        far, swing = [], []
        for a in np.arange(up + 3, end - 4, 2):
            if len(turns) and ((turns > a - 0.4) & (turns < a + 4)).any():
                continue
            part = flying[(flying[:, 0] >= a) & (flying[:, 0] < a + 4)]
            if len(part) < 40:
                continue
            x, y = np.cumsum(part[:, 1]), np.cumsum(part[:, 2])
            far.append(max(np.ptp(x), np.ptp(y)))
            line = np.polyval(np.polyfit(part[:, 0] - a, x, 1), part[:, 0] - a)
            swing.append(np.ptp(x - line))
        out["wander"] = round(float(np.median(far)), 3) if far else None
        out["swing"] = round(float(np.median(swing)), 3) if swing else None
        return out

    def words(self, r):
        why, w, s = r["why"].lower(), r["wander"], f"{r['seconds']:.0f} seconds. "
        if r["crashed"]:
            s += "It crashed. "
        elif "slid" in why or "drifted" in why:
            s += "It landed because it drifted too far. "
        elif "rocking" in why:
            s += "It landed because it was rocking. "
        elif "lost track" in why:
            s += "It landed because the camera lost the room. "
        elif "dark" in why:
            s += "Too dark to fly. "
        if w is not None:
            s += f"It wandered {w * 100:.0f}% of the picture"
            old = [b["wander"] for b in self.book if b.get("wander") is not None and b["file"] != r["file"]][-15:]
            if len(old) >= 5:
                usual = float(np.median(old))
                s += f", {'better than' if w < usual * 0.8 else 'worse than' if w > usual * 1.25 else 'about the same as'} your usual {usual * 100:.0f}%"
            s += ". "
            if r["swing"] and r["swing"] > 0.7 * w and w > 0.15:
                s += "Mostly rocking side to side, not one steady slide. "
        if r["blind"] > 0.15:
            s += f"The camera was lost {r['blind'] * 100:.0f}% of the time, so try more light or a busier view. "
        return s.strip()

    def review(self, count=40):
        """Everything new. Returns the reviews it added."""
        known, added = {b["file"] for b in self.book}, []
        for path in newest(count):
            if os.path.basename(path) in known:
                continue
            try:
                r = self.measure(path)
            except (OSError, ValueError, np.linalg.LinAlgError):
                r = None
            if r:
                r["words"] = self.words(r)
                self.book.append(r)
                added.append(r)
        if added:
            with open(REVIEWS, "a") as f:
                f.writelines(json.dumps(r) + "\n" for r in added)
            self.doing = added[-1]["words"]
        return added

    def summary(self, count=10):
        last = self.book[-count:]
        if not last:
            return "Reviewer: no flights to look at yet."
        w = [r["wander"] for r in last if r["wander"] is not None]
        ends = lambda *k: sum(any(x in r["why"].lower() for x in k) and not r["crashed"] for r in last)
        bits = [f"{n} {t}" for n, t in ((sum(r["crashed"] for r in last), "crashed"), (ends("slid", "drifted"), "drifted too far"),
                                        (ends("rocking"), "rocked"), (ends("lost track"), "lost the picture")) if n]
        s = f"Reviewer: in the last {len(last)} flights, " + (", ".join(bits) if bits else "nothing went wrong") + "."
        if w:
            s += f" Typical wander: {np.median(w) * 100:.0f}% of the picture."
        old = [r["wander"] for r in self.book[-count - 20:-count] if r["wander"] is not None]
        if w and len(old) >= 5:
            s += f" The ones before that: {np.median(old) * 100:.0f}%."
        return s + " Last one: " + last[-1]["words"]


class Trainer:
    """accel = gain x push, felt a little late. It re-measures both numbers from recent flights."""
    DELAYS = np.arange(0.10, 0.301, 0.05)
    FLIGHTS, FEWEST, BETTER, AFTER = 70, 16, 0.97, 6

    def __init__(self, say, reviewer):
        self.say, self.reviewer, self.cache, self.doing = say, reviewer, {}, "Waiting for more flights"

    def lessons(self, path):
        push, eyes, _, events = read(path)
        if len(push) < 100 or len(eyes) < 60:
            return None
        moving = push[np.abs(push[:, 1:]).max(axis=1) > 0.02, 0]
        if not len(moving):
            return None
        t = np.arange(moving[0] + 3, (events[0][0] if events else eyes[-1, 0]) - 0.1, STEP)
        if len(t) < 60:
            return None
        gap = np.minimum(np.diff(push[:, 0]), 0.1)
        out = []
        turn = np.interp(t, push[:, 0], np.abs(push[:, 3]))
        for k in (1, 2):
            place = np.interp(t, eyes[:, 0], np.cumsum(eyes[:, k]))
            total = np.concatenate([[0], np.cumsum(push[:-1, k] * gap)])
            speed = (place[4:] - place[:-4]) / (4 * STEP)
            i = np.arange(20, len(speed) - 6, 3)
            i = i[[turn[max(0, j - 20):j + 11].max() < 0.03 for j in i]] if len(i) else i
            if len(i) < 8:
                return None
            change = (speed[i + 6] - speed[i]) / (6 * STEP)
            mid = t[i + 2]
            u = np.stack([(np.interp(mid + 6 * STEP - d, push[:, 0], total) - np.interp(mid - d, push[:, 0], total)) / (6 * STEP) for d in self.DELAYS])
            keep = np.abs(change) < 2.5
            change, u = change[keep], u[:, keep]
            if len(change) < 8:
                return None
            out.append((u - u.mean(axis=1, keepdims=True), change - change.mean()))
        return out

    @staticmethod
    def error(sets, d, gain):
        return float(np.mean([np.mean((y - gain * u[d]) ** 2) for u, y in sets]))

    def study(self):
        paths = newest(self.FLIGHTS)
        for p in paths:
            if p not in self.cache:
                try:
                    self.cache[p] = self.lessons(p)
                except (OSError, ValueError):
                    self.cache[p] = None
                time.sleep(0.02)                    # stay out of the way
        good = [self.cache[p] for p in paths if self.cache.get(p)]
        self.cache = {p: self.cache[p] for p in paths if p in self.cache}
        if len(good) < self.FEWEST:
            self.doing = f"Has {len(good)} good flights, needs {self.FEWEST}"
            return None
        now, new, gains = load_motion(), {}, []
        for a, name in enumerate(("side", "front")):
            sets = [g[a] for g in good]
            learn, test = [s for i, s in enumerate(sets) if i % 4], sets[::4]
            best = None
            for d in range(len(self.DELAYS)):
                top = sum((u[d] * y).mean() for u, y in learn)
                gain = top / (sum((u[d] ** 2).mean() for u, y in learn) + 1e-6)
                e = self.error(learn, d, gain)
                if best is None or e < best[0]:
                    best = (e, d, gain)
            b = BASE[name]
            gain = float(np.clip(best[2], b["gain"] * 0.7, b["gain"] * 1.35))
            delay = float(np.clip(self.DELAYS[best[1]], b["delay"] - 0.05, b["delay"] + 0.10))
            near = lambda v: int(np.abs(self.DELAYS - v).argmin())
            before, after = self.error(test, near(now[name]["delay"]), now[name]["gain"]), self.error(test, near(delay), gain)
            gains.append(after / max(before, 1e-9))
            # go half way, so one odd day can't swing it
            new[name] = {"gain": round((gain + now[name]["gain"]) / 2, 2), "delay": round((delay + now[name]["delay"]) / 2, 3)} \
                if after < before * self.BETTER else dict(now[name])
        self.doing = f"Checked {len(good)} flights. " + ("Current numbers still fit best" if new == {k: now[k] for k in new} else "Found better numbers")
        return None if new == {k: now[k] for k in new} else (new, now, gains)

    def recent(self, skip=0):
        w = [r["wander"] for r in self.reviewer.book if r.get("wander") is not None]
        w = w[:len(w) - skip] if skip else w
        return float(np.median(w[-self.AFTER:])) if len(w) >= self.AFTER else None

    def save(self, motion):
        with open(MOTION_FILE + ".new", "w") as f:
            json.dump(motion, f, indent=1)
        os.replace(MOTION_FILE + ".new", MOTION_FILE)

    def work(self):
        motion = load_motion()
        flown = sum(r.get("wander") is not None for r in self.reviewer.book)
        trial = motion.get("trial")
        if trial:                               # new numbers on trial: did flying get worse?
            if flown - trial["flown"] < self.AFTER:
                self.doing = f"Trying new numbers, {flown - trial['flown']} of {self.AFTER} flights in"
                return
            now = self.recent()
            if trial["wander"] and now and now > trial["wander"] * 1.4:
                self.save({**trial["old"], "rest": flown + 10})
                self.doing = "Went back to the old numbers"
                return self.say("Trainer: flying got worse with my new numbers, so I put the old ones back.")
            motion.pop("trial")
            self.save(motion)
        if flown < motion.get("rest", 0):
            self.doing = "Resting after going back to the old numbers"
            return
        found = self.study()
        if found:
            new, old, gains = found
            self.save({**new, "trial": {"old": {k: old[k] for k in ("side", "front")}, "flown": flown, "wander": self.recent()}})
            self.say(f"Trainer: I re-measured how it answers a push. The new numbers predict flights I hadn't studied {max(0, 1 - min(gains)):.0%} better, so I'm trying them.")


class Crew:
    def __init__(self, video, flight, eyes, say):
        self.video, self.flight, self.eyes, self.say = video, flight, eyes, say
        self.spotter = Spotter(flight, eyes, say)
        self.reviewer = Reviewer(say)
        self.trainer = Trainer(say, self.reviewer)
        self.checker, self.told, self.landed, self.flew, self.known, self.trouble = "Checking", "", time.time(), False, None, ""

    def start(self):
        threading.Thread(target=self.watch, daemon=True).start()
        threading.Thread(target=self.study, daemon=True).start()
        return self

    def watch(self):
        """Fast and light. It must never stop, whatever goes wrong in it."""
        while True:
            time.sleep(0.05)
            now = time.time()
            try:
                self.spotter.step(now)
                if self.flight.state != "ground":
                    self.landed, self.flew, self.checker = now, True, "Flying"
                elif now - self.landed > 1:
                    self.check()
            except Exception as e:
                self.trouble = str(e)

    def check(self):
        """What would make the next flight a bad idea. It only warns: the hard stops live in drone_fly.py."""
        f, e = self.flight, self.eyes
        wrong = []
        if f.crashed:
            wrong.append("It crashed. Check the propellers")
        if f.flown > TIRED:
            wrong.append(f"This battery has flown {f.flown / 60:.0f} minutes. Swap it")
        if max(abs(f.trim[0]), abs(f.trim[1])) > 0.18:
            wrong.append("The drift correction is nearly maxed out. Reset level on a flat floor")
        last = self.reviewer.book[-3:]
        if len(last) == 3 and all(r["crashed"] for r in last):
            wrong.append("Three crashes in a row. Look for a bent propeller or hair on a motor")
        self.checker = ". ".join(wrong) or ("Too dark, so it may land early" if e.dark() and e.last_look and time.time() - e.last_look < 1 else "Ready")
        if wrong and self.checker != self.told and not f.crashed:       # a crash already has its own red box
            self.say("Checker: " + self.checker + ".")
        self.told = self.checker if wrong else ""

    def study(self):
        """Slow work, only on the ground."""
        while True:
            time.sleep(1)
            if self.flight.state != "ground" or time.time() - self.landed < 5 or self.video.recording:
                continue
            count = len(glob.glob("flights/*/data_*.jsonl"))
            if count == self.known:
                continue
            self.known = count
            try:
                new = self.reviewer.review()
                if new and self.flew:
                    self.say("Reviewer: " + new[-1]["words"])
                self.trainer.work()
            except Exception as e:
                self.trouble = str(e)

    def status(self):
        rows = [("Checker", self.checker), ("Spotter", self.spotter.doing), ("Reviewer", self.reviewer.doing), ("Trainer", self.trainer.doing)]
        return [{"name": n, "doing": d} for n, d in rows]

    def words(self):
        return "Checker looks it over before takeoff. Spotter watches for rocking in the air. Reviewer tells you how each flight went. Trainer keeps its picture of how the drone moves up to date."
