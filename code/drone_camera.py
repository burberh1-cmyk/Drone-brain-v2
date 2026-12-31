"""Camera calibration: measures how zoomed-in and how bent the picture is.

The dashboard shows a checkerboard on the laptop screen. Hold the drone in front
of it and move it around. Needed once per drone, not before every flight.
It gives true angles. It does not measure distance by itself.
"""
import json
import threading
import time

import cv2
import numpy as np

from drone_files import setting

FILE = setting("camera.json")
BOARD = (9, 6)              # inside corners
NEEDED, TILTED = 14, 6


def load():
    try:
        with open(FILE) as f:
            c = json.load(f)
        return c if 200 < float(c["focal"]) < 3000 else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def corners(gray):
    ok, found = cv2.findChessboardCornersSB(gray, BOARD, cv2.CALIB_CB_NORMALIZE_IMAGE)
    return found.reshape(-1, 2).astype(np.float32) if ok else None


def shape(pts):
    """Middle, size and tilt of the board in the picture, to tell views apart."""
    g = pts.reshape(BOARD[1], BOARD[0], 2)
    top, bottom = np.linalg.norm(g[0, -1] - g[0, 0]), np.linalg.norm(g[-1, -1] - g[-1, 0])
    left, right = np.linalg.norm(g[-1, 0] - g[0, 0]), np.linalg.norm(g[-1, -1] - g[0, -1])
    middle = pts.mean(axis=0)
    return np.array([middle[0] / 640, middle[1] / 480, max(top, bottom) / 640,
                     3 * np.log(top / bottom), 3 * np.log(left / right)])


def solve(views):
    grid = np.zeros((BOARD[0] * BOARD[1], 3), np.float32)
    grid[:, :2] = np.mgrid[0:BOARD[0], 0:BOARD[1]].T.reshape(-1, 2)
    flags = cv2.CALIB_FIX_ASPECT_RATIO | cv2.CALIB_ZERO_TANGENT_DIST | cv2.CALIB_FIX_K3
    start = np.array([[700, 0, 320], [0, 700, 240], [0, 0, 1.0]])
    error, k, bend, _, _, spread, _, each = cv2.calibrateCameraExtended(
        [grid] * len(views), [v.reshape(-1, 1, 2) for v in views], (640, 480), start, None,
        flags=flags | cv2.CALIB_USE_INTRINSIC_GUESS)
    return error, k, bend.ravel(), float(spread[:2].max()), each.ravel()


class Calibrator:
    def __init__(self, video):
        self.video, self.on, self.views, self.shapes, self.say = video, 0.0, [], [], ""
        self.done = False

    def status(self):
        self.on = time.time() + 3           # the page keeps asking while it is open
        return {"have": len(self.views), "need": NEEDED, "say": self.say, "done": self.done, "camera": load()}

    def restart(self):
        self.views, self.shapes, self.done, self.say = [], [], False, ""

    def start(self):
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        last = None
        while True:
            time.sleep(0.12)
            if time.time() > self.on or self.done:
                continue
            try:
                if self.video.age() > 1:
                    self.say = "No live video."
                    continue
                last = self.look(cv2.imdecode(np.frombuffer(self.video.jpeg, np.uint8), cv2.IMREAD_GRAYSCALE), last)
            except (cv2.error, OSError, ValueError, TypeError, AttributeError) as e:
                self.say = f"Problem: {e}"

    def look(self, gray, last):
        pts = corners(gray) if gray is not None else None
        if pts is None:
            self.say = "I can't see the whole checkerboard. Move back, or cut the glare."
            return None
        if last is None or np.abs(pts - last).max() > 2.0:
            self.say = "I see it. Hold still for a moment."
            return pts
        s = shape(pts)
        if any(np.abs(s - o).max() < 0.10 for o in self.shapes):
            tilted = sum(np.abs(o[3:]).max() > 0.25 for o in self.shapes)
            self.say = "Got that one. Now tilt the drone more, left, right, up or down." if tilted < TILTED \
                else "Got that one. Now move to a different spot or distance."
            return pts
        self.views.append(pts)
        self.shapes.append(s)
        self.say = "Saved that view."
        tilted = sum(np.abs(o[3:]).max() > 0.25 for o in self.shapes)
        if len(self.views) >= NEEDED and tilted >= TILTED:
            self.finish()
        elif len(self.views) >= NEEDED:
            self.say = "Almost. I need a few more tilted views."
        return pts

    def finish(self):
        views = self.views
        error, k, bend, spread, each = solve(views)
        keep = [v for v, e in zip(views, each) if e < max(1.0, 2.5 * float(np.median(each)))]
        if len(keep) < len(views) and len(keep) >= 10:
            error, k, bend, spread, _ = solve(keep)
        focal = float(k[0, 0])
        if error > 1.5 or spread / focal > 0.03 or not 200 < focal < 3000:
            self.views, self.shapes = self.views[-4:], self.shapes[-4:]
            self.say = "Not accurate enough yet. Keep going, with bigger tilts."
            return
        with open(FILE, "w") as f:
            json.dump({"focal": round(focal, 1), "center": [round(float(k[0, 2]), 1), round(float(k[1, 2]), 1)],
                       "bend": [round(float(b), 4) for b in bend[:4]], "error": round(float(error), 3),
                       "plus_minus": round(spread, 1), "view_degrees": round(float(np.degrees(2 * np.arctan(320 / focal))), 1),
                       "made": time.strftime("%Y-%m-%d %H:%M")}, f, indent=1)
        self.done, self.say = True, "Done. The camera is calibrated."
