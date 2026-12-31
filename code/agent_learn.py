"""What the agent learns from real flights. Two parts, both on this laptop, no internet.

Foresight: a push takes about a third of a second to show in the picture, so steering by what it
sees now is always late. This learns, from the recorded flights, how fast it WILL be sliding when
the next push lands. It is only used if it beats "nothing changes" on flights it was not shown.

One of the things it goes by is the running guess in agent_state.py, which moves with every push it sends.

Styles: a behavior map, after Cully and others, "Robots that can adapt like animals" (Nature 2015).
The pretend house says how well each way of flying a doorway should work. Every real try corrects
that, and corrects similar styles and situations a little too. It picks the best bet so far.
"""
import glob
import json
import os
import threading
import time
import zlib

import numpy as np

from agent_state import Body, replay
from drone_files import setting

HERE = os.path.dirname(os.path.abspath(__file__))
AHEAD = 0.33
LAGS = np.arange(0, 0.55, 0.1)
INPUTS = 6 + 2 * len(LAGS) + 1 + 1
MODEL, TRIES, PRIOR = setting("agent_foresight.json"), setting("agent_tries.jsonl"), os.path.join(HERE, "agent_styles.json")
WORTH = 0.9                     # must cut the error by a tenth to be trusted


def read(path):
    """One flight: pushes [t, right, forward, yaw] and eyes [t, side now, grow now, side, grow]."""
    push, eyes, end = [], [], None
    with open(path) as f:
        for line in f:
            try:
                t, kind, v = json.loads(line)
                if kind == "sent":
                    b = bytes.fromhex(v)
                    if len(b) == 8:
                        push.append((t, (b[1] - 128) / 127, (b[2] - 128) / 127, (b[4] - 128) / 127))
                elif kind == "eyes" and len(v) >= 7:
                    eyes.append((t, v[0], v[1], v[2], v[3]))
                elif kind in ("cut", "land"):
                    end = end or t
            except (ValueError, TypeError):
                continue
    push, eyes = np.array(push), np.array(eyes)
    if len(push) < 100 or len(eyes) < 60:
        return None
    moving = push[np.abs(push[:, 1:]).max(axis=1) > 0.02, 0]
    if not len(moving):
        return None
    eyes = eyes[(eyes[:, 0] > moving[0] + 3) & (eyes[:, 0] < (end or eyes[-1, 0]) - 0.6)]     # steady flight only
    return (push, eyes) if len(eyes) > 50 else None


def average(times, values, a, b):
    """Average push between two moments, each push lasting until the next."""
    total = np.concatenate([[0], np.cumsum(values[:-1] * np.minimum(np.diff(times), 0.1))])
    return (np.interp(b, times, total) - np.interp(a, times, total)) / (b - a)


def lessons(push, eyes):
    """What it knew at each moment, and how fast it was really going a third of a second later."""
    t = eyes[:, 0]
    keep = (t > t[0] + 0.5) & (t < t[-1] - AHEAD - 0.1)
    keep &= np.array([np.abs(push[(push[:, 0] > x - 1) & (push[:, 0] < x + AHEAD), 3]).max(initial=0) < 0.03 for x in t])      # turning looks like sliding
    n = t[keep]
    if len(n) < 30:
        return None
    sums = [np.cumsum(eyes[:, k]) for k in (1, 2)]
    known = [np.interp(n - back, t, eyes[:, k]) for back in (0, 0.15, 0.3) for k in (3, 4)]
    known += [average(push[:, 0], push[:, k], n - lag - 0.1, n - lag) for k in (1, 2) for lag in LAGS]
    guess = replay(push, eyes)[1]
    known.append(np.interp(n, guess[:, 0], np.nan_to_num(guess[:, 1])))         # sideways only: forward it didn't help
    later = [(np.interp(n + AHEAD + 0.06, t, s) - np.interp(n + AHEAD - 0.06, t, s)) / 0.12 for s in sums]
    return np.stack(known + [np.ones(len(n))], 1), np.clip(np.stack(later, 1), -1.5, 1.5)


def solve(flights):
    weigh = np.concatenate([np.full(len(x), 1 / (0.03 + y.std())) for x, y in flights])[:, None]     # a calm flight counts as much as a wild one
    x, y = np.concatenate([f[0] for f in flights]), np.concatenate([f[1] for f in flights])
    size = x.std(axis=0) + 1e-3
    a = x * weigh / size
    return np.linalg.solve(a.T @ a + 30 * np.eye(a.shape[1]), a.T @ (y * weigh)) / size[:, None]


DONE = {}                       # recording -> (size and time of the file, its lessons or None)
KEPT = setting("agent_lessons.npz")


def recipe():
    """Changes whenever the code that works lessons out changes, so old answers are never reused."""
    out = 0
    for name in ("agent_learn.py", "agent_state.py"):
        with open(os.path.join(HERE, name), "rb") as f:
            out = zlib.crc32(f.read(), out)
    return out


def recall():
    """Lessons worked out on earlier days. Reading them back takes a moment, redoing them took 16 seconds."""
    if DONE:
        return
    try:
        with np.load(KEPT, allow_pickle=False) as z:
            index = json.loads(str(z["index"]))
            if index["recipe"] != recipe():
                return
            x, y = z["x"], z["y"]
        for path, stamp, a, b in index["flights"]:
            DONE[path] = (tuple(stamp), (x[a:b], y[a:b]) if b > a else None)
    except (OSError, ValueError, KeyError, TypeError, zlib.error):
        DONE.clear()


def keep(paths):
    """Whole new file first, so a power cut can't spoil the old one."""
    index, xs, ys, at = [], [], [], 0
    for p in paths:
        stamp, l = DONE[p]
        n = len(l[0]) if l else 0
        index.append([p, stamp, at, at + n])
        at += n
        if n:
            xs.append(l[0])
            ys.append(l[1])
    if not xs:
        return
    with open(KEPT + ".new", "wb") as f:
        np.savez(f, index=json.dumps({"recipe": recipe(), "flights": index}), x=np.concatenate(xs), y=np.concatenate(ys))
    os.replace(KEPT + ".new", KEPT)


def lesson(path):
    """The lessons in one recording. Kept, so only a new or changed one has to be worked out."""
    s = os.stat(path)
    stamp = (s.st_size, s.st_mtime_ns)
    if path not in DONE or DONE[path][0] != stamp:
        r = read(path)
        DONE[path] = (stamp, lessons(*r) if r else None)
    return DONE[path][1]


def train(paths, folds=6):
    """Returns the model with its honest score: tested only on flights it was not shown."""
    recall()
    before = {p: DONE[p][0] for p in DONE}
    flights = [l for l in map(lesson, paths) if l is not None]
    if any(before.get(p) != DONE[p][0] for p in paths):
        try:
            keep(paths)
        except OSError:
            pass                                    # only costs time next start
    if len(flights) < folds * 2:
        return None
    guess, same = [], []
    for k in range(folds):
        w = solve([f for i, f in enumerate(flights) if i % folds != k])
        for x, y in flights[k::folds]:
            guess.append(np.abs(x @ w - y).mean(axis=0))
            same.append(np.abs(x[:, :2] - y).mean(axis=0))
    guess, same = np.mean(guess, axis=0), np.mean(same, axis=0)
    return {"flights": len(flights), "moments": sum(len(x) for x, _ in flights), "error": guess.round(4).tolist(), "no_change": same.round(4).tolist(),
            "better": (1 - guess / same).round(3).tolist(), "weights": solve(flights).round(5).tolist()}


class Foresight:
    def __init__(self, model=None):
        self.book = model
        self.seen, self.sent, self.at, self.next = [], [], 0.0, (0.0, 0.0)
        self.body = Body()

    def load(self):
        try:
            with open(MODEL) as f:
                book = json.load(f)
            if len(book["weights"]) == INPUTS:          # an older model went by fewer things: relearn it
                self.book = book
        except (OSError, ValueError, KeyError):
            pass
        return self

    def study(self):
        """Relearn from every recorded flight. A few seconds, on the ground."""
        book = train(sorted(glob.glob("flights/*/data_*.jsonl"))[-400:])
        if book:
            with open(MODEL + ".new", "w") as f:
                json.dump(book, f)
            os.replace(MODEL + ".new", MODEL)
            self.book = book
        return book

    def good(self, axis=None):
        """Sideways and forward each have to earn it."""
        return bool(self.book) and any(self.book["error"][k] / self.book["no_change"][k] < WORTH for k in ((0, 1) if axis is None else (axis,)))

    def look(self, now, side, grow, turning=False):
        """side: how fast it slides, with turning already taken out."""
        self.body.saw(now, side, grow, turning)
        self.seen = [x for x in self.seen if now - x[0] < 0.6] + [(now, side, grow)]
        if not self.good() or len(self.sent) < 5 or now - self.seen[0][0] < 0.35:
            return
        t, s, g = np.array(self.seen).T
        p = np.array(self.sent)
        known = [np.interp(now - back, t, v) for back in (0, 0.15, 0.3) for v in (s, g)]
        known += [average(p[:, 0], p[:, k], now - lag - 0.1, now - lag) for k in (1, 2) for lag in LAGS]
        known.append(self.body.ahead(0, now) or 0.0)
        self.next, self.at = tuple(np.clip(np.array(known + [1.0]) @ np.array(self.book["weights"]), -1.5, 1.5)), now

    def pushed(self, now, right, forward):
        self.sent = [x for x in self.sent if now - x[0] < 0.9] + [(now, right, forward)]
        self.body.pushed(now, right, forward)

    def ready(self, now):
        return 0 <= now - self.at < 0.15


class EyesAhead:
    """The same eyes, but the speeds are the ones it will have when a push sent now lands."""

    def __init__(self, eyes, foresight, clock, share):
        self.__dict__.update(eyes=eyes, foresight=foresight, clock=clock, share=share)

    def __getattr__(self, name):
        value = getattr(self.eyes, name)
        k = {"side": 0, "grow": 1, "side_sum": 0, "grow_sum": 1}.get(name)
        if k is None or not self.foresight.ready(self.clock()) or not self.foresight.good(k):
            return value
        now = getattr(self.eyes, ("side", "grow")[k])
        then = self.foresight.next[k]
        return value + self.share * ((then + now) / 2 * AHEAD if name.endswith("sum") else then - now)

    def __setattr__(self, name, value):
        setattr(self.eyes, name, value)


# ---- the behavior map ----
STYLES = [{"cruise": c, "lean": l, "foresight": f} for c in (1.5, 1.9, 2.4) for l in (1.2, 1.6, 2.2) for f in (0.0, 0.6)]
CALM_TRIES, RECENT = 3, 80
PLACES = ["ahead", "off to the side", "far away"]


def situation(off, feet):
    """off: how far it had to turn to face the doorway, in radians."""
    return "off to the side" if abs(off) > 0.6 else "far away" if feet and feet > 9 else "ahead"


def alike(a, b):
    """1 for the same way of flying in the same situation, less the more they differ."""
    (p, s), (q, r) = a, b
    d = ((s["cruise"] - r["cruise"]) / 0.6) ** 2 + ((s["lean"] - r["lean"]) / 0.7) ** 2 + (1.5 * (s["foresight"] - r["foresight"])) ** 2 + (0 if p == q else 0.6)
    return float(np.exp(-d / 2))


def named(style):
    return ("slow" if style["cruise"] < 1.7 else "fast" if style["cruise"] > 2.1 else "steady") + ", " + \
        ("gentle" if style["lean"] < 1.4 else "firm" if style["lean"] > 1.9 else "normal") + " steering" + (", looking ahead" if style["foresight"] else "")


class Styles:
    NOISE, TRUST = 0.35, 0.05            # how random one try is, and how much it likes to test something new

    def __init__(self):
        self.tries, self.last = [], None
        try:
            with open(PRIOR) as f:
                self.prior = json.load(f)
        except (OSError, ValueError):
            self.prior = {}
        try:
            with open(TRIES) as f:
                self.tries = [json.loads(x) for x in f if x.strip()][-300:]
        except (OSError, ValueError):
            pass

    def guess(self, place, foresight=True):
        """[(expected score, unsure, style)] for every style, best bet first."""
        styles = [s for s in STYLES if foresight or not s["foresight"]]
        before = lambda p, s: self.prior.get(p, {}).get(named(s), 0.6)
        done = [((t["place"], t["style"]), t["score"] - before(t["place"], t["style"])) for t in self.tries[-RECENT:]]
        if done:
            k = np.array([[alike(a, b) for b, _ in done] for a, _ in done]) * 0.09 + self.NOISE ** 2 * np.eye(len(done))
            fix, inside = np.linalg.solve(k, np.array([m for _, m in done])), np.linalg.inv(k)
        out = []
        for s in styles:
            mean, var = before(place, s), 0.09
            if done:
                near = np.array([alike((place, s), b) for b, _ in done]) * 0.09
                mean, var = mean + float(near @ fix), max(0.0, 0.09 - float(near @ inside @ near))
            out.append((mean, var ** 0.5, s))
        return sorted(out, key=lambda x: -(x[0] + self.TRUST * x[1]))

    def pick(self, place, foresight=True):
        """Its first few real doorways are flown calmly. Speed and looking ahead have only been proven in the simulator."""
        new = len(self.tries) < CALM_TRIES
        return next(s for _, _, s in self.guess(place, foresight and not new) if not new or s["cruise"] < 2)

    def score(self, place, style, score, why=""):
        self.last = {"time": round(time.time(), 1), "place": place, "style": style, "score": round(score, 2), "why": why}
        self.tries.append(self.last)
        self.save()

    def told(self, worked):
        """He was watching, so what he says beats what it thought happened."""
        if not self.last or time.time() - self.last["time"] > 900:
            return False
        self.last["score"], self.last["why"] = (max(0.9, self.last["score"]) if worked else 0.1), "you told me"
        self.save()
        return True

    def save(self):
        with open(TRIES + ".new", "w") as f:
            f.writelines(json.dumps(t) + "\n" for t in self.tries[-300:])
        os.replace(TRIES + ".new", TRIES)


class Learner:
    """Both parts together, for the dashboard and the agent."""

    def __init__(self, foresight=None):
        self.foresight, self.styles, self.busy, self.known = foresight or Foresight().load(), Styles(), False, -1

    def study(self, say=None):
        """In the background, only when there are new recordings."""
        n = len(glob.glob("flights/*/data_*.jsonl"))
        if self.busy or n == self.known:
            return
        self.busy, self.known = True, n

        def work():
            try:
                before, book = self.foresight.book, self.foresight.study()
                if book and say and before and book["flights"] > before["flights"]:
                    say(f"Learned from that flight. That's {book['flights']} flights now, and I'm {book['better'][0]:.0%} better at guessing my own sideways slide.")
            except Exception as e:                  # learning must never get in the way of flying
                self.trouble = str(e)
            finally:
                self.busy = False
        threading.Thread(target=work, daemon=True).start()

    def status(self):
        b, s = self.foresight.book, self.styles
        key = (len(s.tries), s.last and s.last["score"], b and b["flights"])
        if key != getattr(self, "key", None):
            self.key, self.told = key, self.sum_up(b, s)
        return self.told

    def sum_up(self, b, s):
        return {"flights": b["flights"] if b else 0, "better": b["better"] if b else None, "using": self.foresight.good(), "tries": len(s.tries),
                "worked": sum(t["score"] > 0.5 for t in s.tries), "best": {p: named(s.pick(p, self.foresight.good())) for p in PLACES}}
