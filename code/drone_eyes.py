"""Watches the live video and works out which way the drone is sliding.

side:  + means sliding right, in picture-widths per second
grow:  + means moving forward (things get bigger), per second
It has no real distances. Turning looks partly like sliding.

It also keeps a rough compass and coordinates, measured from takeoff. The drone
sends no compass or position, so these are worked out from the picture: while it
is told to turn, picture movement counts as turning. Otherwise it counts as sliding.
"""
import threading
import time

import cv2
import numpy as np

W, H = 320, 240
GOOD = 12           # fewest matched points we trust
JUMP = 28.0         # picture change that counts as violent
SOFT, SHARE = 6.0, 0.2   # a gentler rule for plain walls: change, and change against contrast
STILL = 1.2         # picture change that counts as not moving
FOCAL = 1080.0      # camera zoom in pixels, until the calibration page measures it
DARK = 55           # average brightness, 0 to 255. Good flights began at 62 or more, the too-dark ones near 25
ROOM = 6.5          # feet to a typical wall. A guess: coordinates scale with it.


class Tracker:
    """Compares one picture with the next."""

    def __init__(self):
        self.old, self.points, self.age = None, None, 0
        self.rise = 0.0                 # how far the view moved up or down in the last picture
        self.sharpen = cv2.createCLAHE(3.0, (8, 8))     # brings out faint marks on plain walls

    def step(self, gray):
        """Returns (side, grow, matched points) since the last picture, or None."""
        out = None
        gray = self.sharpen.apply(gray)
        if self.old is not None and self.points is not None and len(self.points) >= GOOD:
            new, ok, _ = cv2.calcOpticalFlowPyrLK(self.old, gray, self.points, None, winSize=(21, 21), maxLevel=3)
            back, ok2, _ = cv2.calcOpticalFlowPyrLK(gray, self.old, new, None, winSize=(21, 21), maxLevel=3)
            keep = (ok.ravel() == 1) & (ok2.ravel() == 1) & (np.abs(back - self.points).max(axis=2).ravel() < 1.0)
            a, b = self.points[keep], new[keep]
            if len(a) >= GOOD:
                m, inside = cv2.estimateAffinePartial2D(a, b, ransacReprojThreshold=2.0)
                if m is not None and inside.sum() >= GOOD:
                    scale = float(np.hypot(m[0, 0], m[1, 0]))
                    middle = m[0, 0] * W / 2 + m[0, 1] * H / 2 + m[0, 2] - W / 2
                    if 0.75 < scale < 1.33:
                        self.rise = float(m[1, 0] * W / 2 + m[1, 1] * H / 2 + m[1, 2] - H / 2) / H
                        out = (-middle / W, float(np.log(scale)), int(inside.sum()))
            self.points = b.reshape(-1, 1, 2)
        self.age += 1
        if self.points is None or len(self.points) < 90 or self.age > 10:
            self.points = cv2.goodFeaturesToTrack(gray, 200, 0.01, 7)
            self.age = 0
        self.old = gray
        return out


class Eyes:
    def __init__(self, video):
        self.video = video
        self.side = self.grow = 0.0             # smoothed speeds
        self.side_sum = self.grow_sum = 0.0     # total since reset()
        self.side_all = self.grow_all = 0.0     # total since the program started, never reset
        self.points, self.seen = 0, 0.0
        self.history = []                       # (time, side, grow)
        self.faint, self.churn, self.turn_until, self.zero_at = [], [], 0.0, 0.0
        self.heading = self.x = self.y = 0.0        # turned right (radians), feet right, feet forward
        self.turn_scale = 1.0
        self.light, self.rough_at, self.calm = 0.0, 0.0, True
        self.focal = FOCAL
        try:
            import drone_camera
            self.focal = float((drone_camera.load() or {}).get("focal", FOCAL))
        except (ImportError, ValueError, TypeError):
            pass
        self.jumps, self.still_since, self.soft, self.last_look, self.change = [], 0.0, None, 0.0, 0.0

    def start(self):
        threading.Thread(target=self.run, daemon=True).start()

    def reset(self):
        self.side_sum = self.grow_sum = 0.0

    def tumbling(self):
        """Violent and untrackable for 4 of the last 6 pictures. In the Dec 25
        flights every tumble reached 5 or more, and no good flight passed 2.
        White walls change too little for that rule, so a fainter one also counts: 7 of
        the last 8, or half a second of churning blur. Fast turns look the same, so not then."""
        if self.tipped() or sum(self.faint[-8:]) >= 7:
            return True
        return time.time() > self.turn_until and self.blind() > 0.5 and sum(self.churn[-14:]) >= 10

    def dark(self):
        return self.light < DARK

    def tipped(self):
        """Only the strict rule. For landing, where the floor rushes past anyway."""
        return sum(self.jumps[-6:]) >= 4

    def turning(self, now):
        """The flight code calls this whenever it is telling the drone to turn."""
        self.turn_until = now + 0.7

    def zero(self, when=0.0):
        """Here is 0,0 and this way is 0 degrees. Can be set for a moment from now."""
        self.zero_at = when or time.time()
        self.calm = True

    def where(self):
        return {"heading": round(np.degrees(self.heading) % 360), "x": round(self.x, 1),
                "y": round(self.y, 1)}

    def move(self, side, grow, now):
        if self.zero_at and now >= self.zero_at:
            self.zero_at = 0.0
            self.heading = self.x = self.y = 0.0
        self.calm = self.calm and abs(side) < 0.004 and abs(grow) < 0.006
        across = side * 640 / self.focal
        if now < self.turn_until:
            self.heading += across * self.turn_scale
        else:
            right, ahead = across * ROOM, grow * ROOM
            c, s = np.cos(self.heading), np.sin(self.heading)
            self.x += float(right * c + ahead * s)
            self.y += float(ahead * c - right * s)

    def still(self):
        """Seconds the picture has hardly changed. Alone this does not mean it is on the floor:
        a good steady hover looks just the same. See dropped()."""
        return time.time() - self.still_since if self.still_since and time.time() - self.last_look < 0.5 else 0.0

    def dropped(self):
        """Still, right after something violent: it hit something and fell.
        A calm hover that becomes even calmer is not that."""
        if self.still() < 1.2 or self.dark() or self.blind() > 0.3 or self.points < 30:
            return False                # if it can't see, it lands. Never cut the motors on a guess.
        return self.still_since - self.rough_at < 1.0

    def look(self, gray, tracked, now):
        soft = cv2.GaussianBlur(gray, (5, 5), 0)
        self.light = float(soft.mean()) if self.soft is None else self.light + 0.15 * (float(soft.mean()) - self.light)
        if self.soft is not None:
            change = float(cv2.absdiff(soft, self.soft).mean())
            self.jumps = (self.jumps + [change > JUMP and not tracked])[-12:]
            faint = not tracked and change > SOFT and change > SHARE * max(8.0, float(soft.std()))
            self.churn = (self.churn + [faint])[-16:]
            self.rough_at = now if faint else self.rough_at
            self.calm = self.calm and change < 3 and tracked        # a real takeoff always loses the picture for a moment
            self.faint = (self.faint + [faint and now > self.turn_until - 0.4])[-12:]
            if change >= STILL:
                self.still_since = 0.0
            elif not self.still_since:
                self.still_since = now
            self.change = change
        self.soft, self.last_look = soft, now

    def blind(self):
        """Seconds since it last understood a picture."""
        return time.time() - self.seen

    def run(self):
        tracker, count, before = Tracker(), 0, 0.0
        while True:
            with self.video.new:
                self.video.new.wait_for(lambda: self.video.count != count)
                jpeg, skipped, count = self.video.jpeg, self.video.count - count, self.video.count
            now = time.time()
            try:
                gray = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_REDUCED_GRAYSCALE_2)
                got = tracker.step(gray) if gray is not None and gray.shape == (H, W) else None
            except cv2.error:
                gray, tracker, got = None, Tracker(), None
            if gray is not None and gray.shape == (H, W):
                self.look(gray, got is not None, now)
            # Wi-Fi delivers pictures in clumps, so smooth the clock: about 20 a second.
            gap = min(0.5, max(0.045 * skipped, now - before))
            before = now
            if got is None:
                self.points = 0
                continue
            side, grow, self.points = got
            self.side += 0.35 * (side / gap - self.side)
            self.grow += 0.35 * (grow / gap - self.grow)
            self.side_sum += side
            self.side_all += side
            self.grow_sum += grow
            self.grow_all += grow
            self.seen = now
            self.calm = self.calm and abs(tracker.rise) < 0.008       # going up is what a takeoff looks like
            self.move(side, grow, now)
            self.video.note("eyes", [round(v, 4) for v in (side, grow, self.side, self.grow, self.side_sum, self.grow_sum)] + [self.points, round(self.change, 1)])
            w = self.where()
            self.video.note("place", [w["heading"], w["x"], w["y"]])
            self.history.append((now, self.side, self.grow))
            del self.history[:-600]
