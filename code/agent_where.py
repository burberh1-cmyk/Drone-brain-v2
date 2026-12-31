"""Knows where the drone is in your room, from one picture.

settings/room.npz is the room's 3D structure, built from your recordings: a few thousand spots it
can recognize and where each one is, in feet. A live picture is matched to those spots, which
gives where the camera must be. The origin is the middle of the doorway: x is right, y is
through the door, z is up. Facing straight out of the door is 0 degrees, clockwise is plus.
"""
import json
import math
import os
import threading
import time

import cv2
import numpy as np

from drone_files import setting

ROOM = setting("room.npz")
FOCAL, NEED = 1080.0, 14            # matched spots needed before it believes an answer


class Room:
    def __init__(self, path=ROOM):
        z = np.load(path, allow_pickle=False)
        self.desc, self.xyz, self.piece = z["desc"].astype(np.float32), z["xyz"], z["piece"]
        self.desc /= np.linalg.norm(self.desc, axis=1, keepdims=True) + 1e-6
        self.spot = z["spot"]                               # which 3D spot each description belongs to
        self.info = json.loads(str(z["info"]))
        where = np.zeros((self.spot.max() + 1, 3), np.float32)
        where[self.spot] = self.xyz
        self.leaf = np.zeros(len(where), bool)              # spots on the door itself, where it stood when the room was recorded
        if self.info["door"].get("edge"):
            a, b = np.array(self.info["door"]["hinge_at"]), np.array(self.info["door"]["edge"])
            along = np.clip(((where[:, :2] - a) @ (b - a)) / ((b - a) @ (b - a)), 0, 1)
            self.leaf = (np.linalg.norm(where[:, :2] - (a + along[:, None] * (b - a)), axis=1) < 0.35) & (along > 0.3)
        self.sift, self.even = cv2.SIFT_create(1500, contrastThreshold=0.01), cv2.createCLAHE(4, (8, 8))
        self.k = np.array([[self.info.get("focal", FOCAL), 0, 320], [0, self.info.get("focal", FOCAL), 240], [0, 0, 1.0]])

    def find(self, gray):
        """{x, y, z, heading, sure, exact} or None. Some walls only give a heading: then exact is False."""
        pts, d = self.sift.detectAndCompute(self.even.apply(cv2.GaussianBlur(gray, (3, 3), 0)), None)
        if d is None or len(pts) < NEED:
            return None
        d = np.sqrt(d / (d.sum(axis=1, keepdims=True) + 1e-6))
        like = d @ self.desc.T
        top = np.argpartition(-like, 4, axis=1)[:, :5]
        rows = np.arange(len(d))
        order = np.argsort(-like[rows[:, None], top], axis=1)
        top = top[rows[:, None], order]
        score = like[rows[:, None], top]
        first = self.spot[top[:, 0]]
        other = np.where(self.spot[top] != first[:, None], score, -1).max(axis=1)     # the best match that is a different spot
        good = np.arccos(np.clip(score[:, 0], -1, 1)) < 0.85 * np.arccos(np.clip(np.maximum(other, 0), -1, 1))
        good &= score[:, 0] > 0.8
        if good.sum() < NEED:
            return None
        uv, idx = np.array([p.pt for p in pts])[good], top[good, 0]
        best = None
        for piece in np.unique(self.piece[idx]):
            m = self.piece[idx] == piece
            if m.sum() < NEED:
                continue
            ok, r, t, inside = cv2.solvePnPRansac(self.xyz[idx[m]].astype(np.float64), uv[m].astype(np.float64), self.k, None, iterationsCount=300, reprojectionError=7.0, confidence=0.999, flags=cv2.SOLVEPNP_EPNP)
            if not ok or inside is None or len(np.unique(self.spot[idx[m][inside[:, 0]]])) < NEED:
                continue
            if best is None or len(inside) > best[0]:
                q = inside[:, 0]
                r, t = cv2.solvePnPRefineLM(self.xyz[idx[m][q]].astype(np.float64), uv[m][q].astype(np.float64), self.k, None, r, t)
                best = (len(inside), piece, cv2.Rodrigues(r)[0], t, np.unique(self.spot[idx[m][q]]))
        if best is None:
            return None
        n, piece, turn, t, spots = best
        at, ahead, right = (-turn.T @ t)[:, 0], turn[2], turn[0]
        if abs(right[2]) > 0.35 or abs(ahead[2]) > 0.6:     # tipped over: that isn't how it flies
            return None
        about = self.info["pieces"][str(int(piece))]
        return {"x": float(at[0]), "y": float(at[1]), "z": float(at[2]), "heading": math.degrees(math.atan2(ahead[0], ahead[1])) + about["turn"], "sure": int(n), "exact": about["exact"],
                "leaf": int(self.leaf[spots].sum()) if about["exact"] else 0}


def near(a, b=0.0):
    """Degrees from b to a, the short way round."""
    return (a - b + 180) % 360 - 180


class Where:
    """Runs beside the flying. Keeps the last few answers and drops the odd ones out."""

    def __init__(self, video, eyes, path=ROOM):
        self.video, self.eyes, self.fixes, self.offset, self.speed, self.room, self.path, self.stamp = video, eyes, [], None, 0.0, None, path, 0
        self.wanted = True

    def start(self):
        threading.Thread(target=self.run, daemon=True).start()
        return self

    def load(self):
        stamp = os.path.getmtime(self.path) if os.path.exists(self.path) else 0
        if stamp != self.stamp:
            self.stamp, self.room = stamp, Room(self.path) if stamp else None
        return self.room

    def run(self):
        seen = -1
        while True:
            try:
                if not self.load() or not self.wanted:
                    time.sleep(1)
                    continue
                with self.video.new:
                    self.video.new.wait_for(lambda: self.video.count != seen, 2)
                    jpeg, seen = self.video.jpeg, self.video.count
                at, facing = time.time(), self.eyes.heading
                gray = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE) if jpeg else None
                if gray is not None and gray.shape == (480, 640):
                    self.add(self.room.find(gray), at, facing)
                self.speed = 0.8 * self.speed + 0.2 * (time.time() - at)
                time.sleep(max(0.05, 0.6 * (time.time() - at)))        # leave the laptop room to breathe
            except Exception as e:
                self.trouble = str(e)
                time.sleep(1)

    def add(self, fix, at, facing):
        """facing: the drone's own compass, in radians, when the picture was taken."""
        if not fix:
            return
        fix.update(at=at, offset=near(fix["heading"], math.degrees(facing)))
        self.fixes = [f for f in self.fixes if at - f["at"] < 6][-12:] + [fix]
        same = [f for f in self.fixes if abs(near(f["offset"], fix["offset"])) < 12]
        if self.offset is None or len(same) < 2 and fix["sure"] < 40:
            if len(same) >= 2 or fix["sure"] >= 25:
                self.offset = fix["offset"]
        elif fix["exact"] or not any(f["exact"] for f in same):     # its own compass picks up a little error in every turn, so believe the room
            self.offset = near(self.offset + (0.7 if fix["exact"] else 0.4) * near(fix["offset"], self.offset))

    def part_open(self):
        """True when the door stands where it stood in the recording, half in the way."""
        looks = [f for f in self.fixes if f["exact"]][-8:]
        return sum(f.get("leaf", 0) >= 4 for f in looks) >= 2

    def heading(self):
        """Which way it faces in the room, in degrees, even between fixes. None if it has never known."""
        return None if self.offset is None else near(math.degrees(self.eyes.heading) + self.offset)

    def spot(self, now=None, old=2.0):
        """Where it is, or None. The middle of its last few exact answers, so one bad one can't move it."""
        now = now or time.time()
        good = [f for f in self.fixes if f["exact"] and now - f["at"] < old]
        if len(good) < 2:
            return None
        p = np.array([[f["x"], f["y"], f["z"]] for f in good[-5:]])
        m = np.median(p, axis=0)
        p = p[np.abs(p - m).max(axis=1) < 1.2]
        return None if len(p) < 2 else {"x": float(np.median(p[:, 0])), "y": float(np.median(p[:, 1])), "z": float(np.median(p[:, 2])), "at": good[-1]["at"]}

    def bearing(self, name):
        """Which way something in the room is from here, in degrees."""
        thing = self.room and self.room.info["things"].get(name)
        if not thing:
            return None
        here = self.spot(old=4.0)
        if here and thing.get("x") is not None:
            return math.degrees(math.atan2(thing["x"] - here["x"], thing["y"] - here["y"]))
        return thing["heading"]

    def facing(self):
        """What is in front of it."""
        h = self.heading()
        if h is None or not self.room:
            return ""
        name = min(self.room.info["things"], key=lambda n: abs(near(self.bearing(n), h)))
        return name if abs(near(self.bearing(name), h)) < 25 else ""

    def drawing(self):
        """The room from above, for the dashboard: dots, names and the door."""
        if not self.room:
            return {"dots": []}
        r, every = self.room, max(1, len(self.room.xyz) // 1500)
        flat = r.xyz[r.piece == 0][:, :2] if hasattr(r, "piece") else r.xyz[:, :2]
        flat = flat[(abs(flat[:, 0]) < 9) & (flat[:, 1] > -10) & (flat[:, 1] < 5)][::every]
        return {"dots": np.round(flat, 1).tolist(), "door": r.info["door"]["width"],
                "things": [[n, t["x"], t["y"]] for n, t in r.info["things"].items() if t.get("x") is not None and n != "door"]}

    def now(self):
        """For the dashboard, every tick."""
        h, here = self.heading(), self.spot(old=4.0)
        fresh = bool(self.fixes) and time.time() - self.fixes[-1]["at"] < 5
        return {"ready": self.room is not None, "heading": round(h) if h is not None and fresh else None,
                "x": round(here["x"], 1) if here else None, "y": round(here["y"], 1) if here else None, "words": self.words() if fresh else ""}

    def words(self):
        if not self.room:
            return "I don't have your room's structure yet."
        h, here = self.heading(), self.spot(old=5.0)
        if h is None:
            return "I don't recognize anything yet. Lift me up or turn me toward something with detail."
        face = self.facing()
        text = f"I'm facing the {face}" if face else "I know which way I'm facing, but nothing I have a name for is there"
        if here:
            d = math.hypot(here["x"], here["y"])
            text += f", about {d:.0f} feet from the door" if here["y"] < 0 else f", about {d:.0f} feet out in the hall"
        return text + "."
