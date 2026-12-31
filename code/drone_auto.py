"""Mapping by itself: plans each flight, flies it, and learns from how it ended.

A small drone rarely survives one long scan, so it builds the map from several short
flights. Each flight looks around a few turns, then lands while things are still going
well. A clean flight earns longer flights. A bad one makes the next one shorter and
gentler, in whichever part went wrong. Directions already seen are kept, so nothing
is wasted, and it works out which way to face next.
"""
import json
import os
import re
import subprocess
import threading
import time

import numpy as np

from drone_files import setting
from drone_skills import LEARN, MAX_PUSH, Turner

FILE = setting("mapping.json")
BINS = 24                       # the circle in 15 degree slices
SEES = 2                        # a look also covers this many slices in total, beyond its middle
NEW_LESSONS = {"reach": 3, "width": 0.45, "settle": 1.2, "push": 0.0, "clean": 0, "flights": 0}
MOST_REACH = 26                 # enough for a full circle in one flight
LOCK = threading.RLock()


def load():
    try:
        with open(FILE, encoding="utf-8") as f:
            b = json.load(f)
        if isinstance(b["spots"], list) and b["spots"] and isinstance(b["lessons"], dict):
            b["lessons"] = {**NEW_LESSONS, **b["lessons"]}
            return b
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return {"lessons": dict(NEW_LESSONS), "spots": [new_spot("Spot 1", 1)]}


def new_spot(name, number):
    return {"name": name, "folder": f"spot{number}", "seen": [0] * BINS, "flights": 0, "videos": []}


def save(book):
    with LOCK:
        with open(FILE + ".new", "w", encoding="utf-8") as f:
            json.dump(book, f, indent=1)
        os.replace(FILE + ".new", FILE)


def start_spot(name):
    name = re.sub(r"\s+", " ", str(name)).strip()[:40]
    if not name:
        raise ValueError("Name the room or spot first.")
    LOCK.acquire()
    try:
        return pick_spot(name)
    finally:
        LOCK.release()


def pick_spot(name):
    book = load()
    old = next((s for s in book["spots"] if s["name"].lower() == name.lower()), None)
    if old:                                     # go back to a spot it already knows
        book["spots"].remove(old)
    elif len(book["spots"]) == 1 and not book["spots"][0]["videos"]:
        old = {**book["spots"].pop(), "name": name}
    top = max([int(s["folder"][4:]) for s in book["spots"]] + [0]) + 1
    book["spots"].append(old or new_spot(name, top))
    save(book)
    return book["spots"][-1]


def facing(seen, reach):
    """Which way to set it down (0, 90, 180 or 270), so the flight sees the most new."""
    far = min(BINS, int(reach) + 2)             # one turn is about one slice, and it goes one way
    def fresh(q):
        return max(sum(not seen[(q * BINS // 4 + way * k) % BINS] for k in range(-1, far)) for way in (1, -1))
    return max(range(4), key=lambda q: (fresh(q), -q)) * 90


def plan():
    book = load()
    spot, learned = book["spots"][-1], book["lessons"]
    done = sum(map(bool, spot["seen"]))
    return {"spot": spot["name"], "seen": [bool(v) for v in spot["seen"]], "percent": round(100 * done / BINS),
            "face": facing(spot["seen"], learned["reach"]) if done < BINS else 0, "turns": learned["reach"],
            "pushes": learned["push"] > 0, "flights": spot["flights"], "full": done == BINS,
            "spots": [s["name"] for s in book["spots"]], "folder": spot["folder"]}


def add_video(video):
    """Every recording made while a spot is open becomes part of its map."""
    with LOCK:
        book = load()
        videos = book["spots"][-1]["videos"]
        if video and video not in videos:
            videos.append(video)
            save(book)


def lesson(learned, finished, crashed, why, phase, turns):
    """Returns (new lessons, sentence). Small changes, only to the part that went wrong."""
    new = {**learned, "flights": learned["flights"] + 1}
    if finished:
        new["clean"] += 1
        new["reach"] = min(MOST_REACH, learned["reach"] + max(2, learned["reach"] // 3))
        new["settle"] = round(max(0.9, learned["settle"] - 0.1), 2)
        words = f"Clean flight, so next time it gets {new['reach']} turns."
        if new["clean"] >= 2:
            new["push"] = round(min(0.6, max(0.35, learned["push"] + 0.05)), 2)
            words += " It also moves forward and back a little, which sharpens the map." if not learned["push"] else ""
        return new, words
    new["clean"] = 0
    if "took too long" in why or "software" in why:
        return new, "Nothing to learn from that ending."
    new["reach"] = max(2, min(learned["reach"], turns - 1 if turns > 2 else 2))
    if phase in ("out", "home"):
        new["push"] = 0.0 if crashed else round(learned["push"] - 0.1, 2) if learned["push"] > 0.45 else 0.0
        return new, f"It went wrong while moving forward, so next time: {new['reach']} turns and " + \
            ("smaller moves." if new["push"] else "no moving forward.")
    new["width"] = round(max(0.25, learned["width"] - 0.06), 2)
    new["settle"] = round(min(2.0, learned["settle"] + 0.2), 2)
    return new, f"It went wrong after {turns} turns, so next time: {new['reach']} turns, smaller ones, with longer pauses."


class MapSpot(Turner):
    """Look ahead, then turn toward whichever side has the most unseen, looking as it goes."""
    name, limit, lands = "map this spot", 150, True

    def __init__(self, eyes, steer):
        super().__init__(eyes, steer)
        self.book = load()
        self.learned, self.spot = self.book["lessons"], self.book["spots"][-1]
        self.SETTLE = self.learned["settle"]
        self.step_width = self.learned["width"]
        self.seen = list(self.spot["seen"])
        self.face = facing(self.seen, self.learned["reach"]) if not all(self.seen) else 0
        self.fresh_seen, self.side, self.looked, self.moved, self.taught = 0, 1, 0.0, -1, False

    def here(self):
        return int(round((np.degrees(self.eyes.heading) + self.face) / (360 / BINS))) % BINS

    def look(self):
        """Mark what it can see right now, only while the picture is good."""
        if self.eyes.blind() < 0.2 and self.eyes.points >= 20:
            for k in range(-(SEES // 2), SEES // 2 + 1):
                b = (self.here() + k) % BINS
                self.fresh_seen += not self.seen[b]
                self.seen[b] += 1

    def pick_side(self):
        """The side whose nearest unseen slice is closer. Keeps going the same way on a tie."""
        far = {}
        for side in (1, -1):
            far[side] = next((k for k in range(1, BINS) if not self.seen[(self.here() + side * k) % BINS]), BINS)
        return self.side if far[self.side] <= far[-self.side] else -self.side

    def act(self, now, t):
        if self.phase == "turn":
            if self.turning(now, t):
                self.go("look", now)
            return self.push
        if self.phase in ("out", "home"):
            return self.travel(now, t)
        if t < (LEARN if self.phase == "start" else 0.8):
            return self.hold(now)
        if self.looked != self.phase_began:         # once per stop
            self.looked = self.phase_began
            self.look()
            if self.learned["push"] and self.turns % 2 == 0 and self.moved != self.turns:
                self.moved = self.turns             # once per direction
                self.size = self.eyes.grow_sum
                self.go("out", now)
                return self.travel(now, 0.0)
        if self.weak >= 2:
            self.why = "Landing: it looks stuck against something (told it to turn twice, nothing moved)"
            return None
        if all(self.seen) or self.turns >= self.learned["reach"]:
            return None
        self.side = self.pick_side()
        self.begin_turn(now, self.side)
        return self.push if hasattr(self, "push") else (0.0, 0.0, 0.0)

    def travel(self, now, t):
        """One short push, stop, and the same back again. Two views from two places give depth."""
        secs, d = self.learned["push"], (1 if self.steer["grow"] > 0 else -1) * (1 if self.phase == "out" else -1)
        steer = self.steering.push(now)
        close = self.phase == "out" and self.eyes.grow > 0.45
        if t < secs and not close:
            return steer, d * MAX_PUSH, 0.0
        if t < secs + 0.5 and not close:
            return steer, 0.0, 0.0
        if t < secs * 1.75 + 0.5 and not close:
            return steer, -d * MAX_PUSH, 0.0
        if close or t > secs * 1.75 + 1.3:
            self.look()
            if self.phase == "out":
                self.go("home", now)
            else:
                self.come_home(now)
                self.go("look", now)
        return steer, 0.0, 0.0

    def lesson(self, crashed):
        """Called once, however the flight ended."""
        if self.taught:
            return ""
        self.taught = True
        new, words = lesson(self.learned, self.finished, crashed, self.why, self.phase, self.turns)
        with LOCK:
            book = load()                           # a video may have been added meanwhile
            book["lessons"] = new
            for s in book["spots"]:
                if s["folder"] == self.spot["folder"]:
                    s["seen"], s["flights"] = self.seen, s["flights"] + 1
            save(book)
        return f"{words} Seen {round(100 * sum(map(bool, self.seen)) / BINS)}% of the way around."

    def done_text(self):
        return f"Looked in {self.turns + 1} directions and landed on purpose."


class Mapper:
    """Builds the 3D map after each flight, in a separate low-priority program.
    It never runs in the air: flying needs the whole laptop."""

    def __init__(self, video, flight):
        self.video, self.flight = video, flight
        self.job, self.say, self.folder, self.built = None, "", "", {}
        self.last_air, self.known = time.time(), ""
        self.flew, self.walked = False, False

    @staticmethod
    def python():
        for p in ("mapper/Scripts/python.exe", "mapper/bin/python"):
            if os.path.exists(p):
                return os.path.abspath(p)
        return ""

    def start(self):
        threading.Thread(target=self.loop, daemon=True).start()

    def loop(self):
        while True:
            time.sleep(1)
            try:
                self.check()
            except Exception as e:      # map trouble must never reach the flying code
                self.say = f"Map problem: {e}"

    def check(self):
        now = time.time()
        tape = self.video.recording
        if tape:
            self.known = tape.name.replace("\\", "/")
            self.flew = self.flew or self.flight.state != "ground"
        elif self.known:
            add_video(self.known)
            self.walked = self.walked or not self.flew       # recorded by hand, carried around
            self.known, self.flew = "", False
        if self.flight.state != "ground" or self.flight.retry_at or self.video.recording:
            self.last_air = now
            if self.job:
                self.job.kill()
                self.job, self.say = None, "Map paused while flying."
            return
        if self.job:
            line = self.read()
            if line:
                self.say = line
            if self.job.poll() is not None:
                self.built[self.folder] = self.want
                if self.job.returncode:
                    self.say = "The map maker stopped early. Details are in maps/" + self.folder + "/log.txt"
                self.job = None
            return
        spot = load()["spots"][-1]
        self.folder, want = spot["folder"], list(spot["videos"])
        if not spot["flights"] and not self.walked:
            return                      # only after Map this spot, or a walk-through
        if not want or now - self.last_air < 8 or self.built.get(self.folder) == want:
            return
        if not self.python():
            self.say = "To build 3D maps, run RUN SETUP once on your normal Wi-Fi."
            return
        self.want = want
        os.makedirs("maps/" + self.folder, exist_ok=True)
        with open(f"maps/{self.folder}/jobs.json", "w", encoding="utf-8") as f:
            json.dump({"name": spot["name"], "videos": want}, f)
        with open(f"maps/{self.folder}/say.txt", "w", encoding="utf-8") as f:
            f.write("Building the 3D map...")
        with open(f"maps/{self.folder}/log.txt", "w") as log:
            low = {"creationflags": 0x4000 | 0x08000000} if os.name == "nt" else {"preexec_fn": lambda: os.nice(10)}
            self.job = subprocess.Popen([self.python(), os.path.join(os.path.dirname(os.path.abspath(__file__)), "drone_map.py"),
                                         "maps/" + self.folder], stdout=log, stderr=log, stdin=subprocess.DEVNULL, **low)

    def read(self):
        try:
            with open(f"maps/{self.folder}/say.txt", encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return ""

    def status(self):
        p = plan()
        page = f"maps/{p['folder']}/map.html"
        return {**p, "say": self.say, "busy": bool(self.job), "page": os.path.exists(page)}

    def page(self):
        with open(f"maps/{plan()['folder']}/map.html", "rb") as f:
            return f.read()
