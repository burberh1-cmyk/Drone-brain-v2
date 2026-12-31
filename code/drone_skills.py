"""The bot's built-in skills. Each one is a self-flying job that steers by camera.

hover       hold still
photo       hold still, take a picture
scan        turn in a full circle in small steps, recording
goto        turn until it sees a saved place, then fly toward it
hallway     out and back (in drone_run.py)
"""
import json

import cv2
import numpy as np

from drone_eyes import ROOM

from drone_files import setting
from drone_run import MAX_PUSH, Auto, Hallway, Steering, load_steer

TURN_FILE = setting("turning.json")
FENCE = {"feet": 3.0}       # how far it may wander from where a skill began (set on the dashboard)
LEARN = 5.0                 # seconds of holding still first, to learn the drift before any turning
STEP_WIDTH = 0.55           # how far the picture should shift per turn, in picture-widths
MOST_TURNS = 28
NAMES = {"hover": "Hold still", "photo": "Take a picture", "scan": "Scan room",
         "goto": "Go to place", "hallway": "Hallway run", "map": "Map this spot"}


def load_turn():
    try:
        with open(TURN_FILE) as f:
            t = json.load(f)
        return {"push": max(0.15, min(0.6, float(t["push"]))), "way": 1 if t["way"] >= 0 else -1,
                "scale": max(0.6, min(1.6, float(t.get("scale", 1.0))))}
    except (OSError, ValueError, KeyError, TypeError):
        return {"push": 0.5, "way": 1, "scale": 1.0}


class Skill(Auto):
    wait, limit, slack, fenced = 1.8, 60, 0.40, True

    def __init__(self, eyes, steer):
        super().__init__(eyes)
        self.steer, self.steering = steer, Steering(eyes, steer)
        self.phase, self.phase_began, self.size, self.steady = "start", 0.0, 0.0, True

    def go(self, phase, now):
        self.phase, self.phase_began = phase, now

    def hold(self, now):
        return self.steering.push(now), self.steering.stay(self.size), 0.0

    def fresh(self, now):
        """Take the view right now as the one to hold."""
        self.eyes.reset()
        self.size, self.steering.last = 0.0, now

    def come_home(self, now):
        """After a turn: hold this view, but shifted by how far it has wandered from where the
        skill began, so it eases back instead of adding a little drift every turn."""
        self.fresh(now)
        dx, dy = self.eyes.x - self.origin[0], self.eyes.y - self.origin[1]
        c, s = np.cos(self.eyes.heading), np.sin(self.eyes.heading)
        self.eyes.side_sum = float(np.clip((dx * c - dy * s) / ROOM * self.eyes.focal / 640, -0.25, 0.25))
        self.eyes.grow_sum = float(np.clip((dx * s + dy * c) / ROOM, -0.2, 0.2))

    def problem(self, now):
        if self.eyes.blind() > (0.8 if self.steady else 2.0):
            return "Landing: the camera lost track (blank wall, dark or blurry)"
        if now - self.began > self.limit:
            return "Landing: took too long"
        if self.steady and abs(self.eyes.side_sum) > self.slack:
            return "Landing: it slid too far off line"
        if self.fenced:
            away = np.hypot(self.eyes.x - self.origin[0], self.eyes.y - self.origin[1])
            if away > FENCE["feet"]:
                return f"Landing: it drifted too far out (about {away:.0f} feet)"
        return ""

    def step(self, now):
        if not self.began:
            self.began = now
            self.origin = (self.eyes.x, self.eyes.y)
            self.fresh(now)
            self.go("start", now)
        return self.act(now, now - self.phase_began)

    def finish(self):
        self.finished = not self.why
        return self.why or self.done_text()


class Hover(Skill):
    name = "hold still"

    def __init__(self, eyes, steer, seconds=8, forever=False):
        super().__init__(eyes, steer)
        self.seconds, self.forever, self.limit = seconds, forever, 1e9 if forever else 60
        if forever:
            self.name, self.slack = "holding for your next order", 0.6

    def act(self, now, t):
        return None if t > self.seconds and not self.forever else self.hold(now)

    def done_text(self):
        return f"Held still for {self.seconds:.0f} seconds."


class Photo(Hover):
    name = "take a picture"

    def __init__(self, eyes, steer):
        super().__init__(eyes, steer, 4)

    def finish(self):
        if not self.why:
            self.eyes.video.photo()
        return super().finish()

    def done_text(self):
        return "Took the picture."


class Turner(Skill):
    """Shared by scan and goto: turn a bit, let it settle, look."""
    TURN, SETTLE = 0.5, 1.0
    step_width = STEP_WIDTH

    def __init__(self, eyes, steer):
        super().__init__(eyes, steer)
        self.origin = (0.0, 0.0)
        self.turn, self.turns, self.turned, self.weak, self.toward = load_turn(), 0, 0.0, 0, 1
        eyes.turn_scale = self.turn["scale"]

    def begin_turn(self, now, toward=1, share=1.0):
        self.steady, self.toward, self.share = False, toward, share
        self.eyes.reset()
        self.go("turn", now)

    def turning(self, now, t):
        """Returns True once the turn is over and it has settled."""
        if t < self.TURN:
            self.push = (*self.steering.during_turn(False), self.toward * self.turn["way"] * self.turn["push"] * self.share)
            return False
        self.push = (*self.steering.during_turn(t > self.TURN + 0.35), 0.0)     # 31 real turns: over within 0.3 s
        if t < self.TURN + self.SETTLE:
            return False
        moved = self.eyes.side_sum * self.toward
        self.turns += 1
        self.turned += abs(moved)
        if self.share == 1.0:
            if moved < -0.12:                   # the picture went the other way
                self.turn["way"] *= -1
            hard = self.turn["push"] > 0.4          # a gentle push may simply be too gentle
            self.weak = self.weak + 1 if hard and abs(moved) < 0.06 else 0 if abs(moved) >= 0.06 else self.weak
            wanted = self.turn["push"] * self.step_width / max(abs(moved), 0.15)
            self.turn["push"] = round(max(0.15, min(0.6, 0.5 * self.turn["push"] + 0.5 * wanted)), 3)
        self.steady = True
        self.come_home(now)
        return True

    def finish(self):
        if self.turns >= 3 and self.weak < 2:
            with open(TURN_FILE, "w") as f:
                json.dump(self.turn, f)
        return super().finish()


class Scan(Turner):
    name, limit = "scan room", 100

    def __init__(self, eyes, steer, places):
        super().__init__(eyes, steer)
        self.places, self.closed = places, False

    def act(self, now, t):
        if self.phase == "start":
            if t > LEARN:
                self.places.set_mark()          # remember the first view
                self.begin_turn(now)
            return self.hold(now)
        self.places.busy = now + 3
        if self.phase == "turn":
            if self.turning(now, t):
                self.go("look", now)
            return self.push
        if self.weak >= 2:
            self.why = "Landing: it looks stuck against something (told it to turn twice, nothing moved)"
            return None
        if self.turned > 2.5 and self.places.mark_seen(self.phase_began):
            self.closed = True
            around = abs(self.eyes.heading) / (2 * np.pi)       # a full circle: a chance to fix the compass
            if 0.6 < around < 1.7:
                self.turn["scale"] = round(max(0.6, min(1.6, self.turn["scale"] / around)), 3)
                self.eyes.heading = 0.0
            return None
        if self.turns >= MOST_TURNS:
            self.why = "Landing: turned a lot but never saw the starting view again"
            return None
        if t > 1.0 and (self.steering.sliding() < 0.06 or t > 3.0):     # nothing slows it during a turn, so stop first
            self.begin_turn(now)
        return self.hold(now)

    def done_text(self):
        return f"Scanned all the way around in {self.turns} turns. The video is saved."


class GoTo(Turner):
    limit, fenced = 110, False

    def __init__(self, eyes, steer, places, place):
        super().__init__(eyes, steer)
        self.places, self.place, self.name = places, place, "go to " + place
        self.pushes, self.there, self.lost, self.used = 0, 0, 0, 0.0
        self.way = 1 if steer["grow"] > 0 else -1

    def act(self, now, t):
        self.places.look_for(self.place)
        if self.phase == "turn":
            if self.turning(now, t):
                self.go("look", now)
            return self.push
        if self.phase == "travel":
            if self.eyes.grow > 0.45:
                self.why = "Landing: something is close in front"
                return None
            self.size = self.eyes.grow_sum if t < 1.5 else self.size
            if t < 0.5:
                return self.steering.push(now), self.way * MAX_PUSH, 0.0
            if 1.1 < t < 1.5:
                return self.steering.push(now), -self.way * MAX_PUSH, 0.0
            if t > 2.2:
                self.go("look", now)
            return self.steering.push(now), self.steering.stay(self.size) if t >= 1.5 else 0.0, 0.0
        if t < 0.7 or (self.phase == "start" and t < 2.0):
            return self.hold(now)
        fix = self.places.fix                   # (when, score, size, offset, is the goal picture)
        if fix and fix[0] > max(self.phase_began + 0.3, self.used):
            self.used, self.lost = fix[0], 0
            _, score, size, offset, goal = fix
            if goal and size > 0.92 and abs(offset) < 0.35:
                self.there += 1
                return None if self.there >= 2 else self.hold(now)
            self.there = 0
            if abs(offset) > 0.22:
                self.begin_turn(now, 1 if offset > 0 else -1, max(0.35, min(1.0, abs(offset) / STEP_WIDTH)))
            elif self.pushes >= 10:
                self.why = "Landing: flew 10 pushes and still not there"
                return None
            else:
                self.pushes += 1
                self.go("travel", now)
        elif t > 2.5:
            if self.weak >= 2:
                self.why = "Landing: it looks stuck against something (told it to turn twice, nothing moved)"
                return None
            if self.turns >= MOST_TURNS:
                self.why = f"Landing: looked around and couldn't see {self.place}"
                return None
            self.begin_turn(now)
        return self.hold(now)

    def finish(self):
        self.places.want = ""
        return super().finish()

    def done_text(self):
        return f"I think I'm at {self.place}."


def build(kind, eyes, places, options):
    """Returns a function that makes a new job, so a retry starts clean."""
    steer = load_steer()
    if not steer:
        raise ValueError("Do the wiggle test first, so it knows how to steer.")
    if kind == "hover":
        seconds = max(2, min(30, float(options.get("seconds") or 8)))
        return lambda: Hover(eyes, load_steer() or steer, seconds)
    if kind == "photo":
        return lambda: Photo(eyes, load_steer() or steer)
    if kind == "scan":
        return lambda: Scan(eyes, load_steer() or steer, places)
    if kind == "map":
        from drone_auto import MapSpot
        return lambda: MapSpot(eyes, load_steer() or steer)
    if kind == "goto":
        name = places.find(options.get("place") or "")["name"]
        return lambda: GoTo(eyes, load_steer() or steer, places, name)
    if kind == "hallway":
        pushes = max(1, min(8, int(options.get("pushes") or 2)))
        return lambda: Hallway(eyes, load_steer() or steer, pushes)
    raise ValueError("I don't have that skill.")
