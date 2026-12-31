"""Knows what it's doing before the picture shows it.

The video is about a third of a second late. This keeps a running guess of three things for each
direction: how fast it's moving, what steady shove is on it (drift), and how hard it answers a push.
Every push it sends moves the guess right away. Every picture then corrects the guess, by more when
the picture is good and the guess is shaky. (An extended Kalman filter with the control input in it,
from embodied.dev's reel about an underwater vehicle.)
"""
import numpy as np

DELAY = (0.30, 0.25)                    # from sending a push to seeing it: sideways, forward
START = (6.0, 4.5)                      # how hard it answers a push, from the Dec 27 flights
LIMITS = ((3.5, 10.0), (2.5, 6.0))      # nothing it learns may leave these. A learner without limits once ran off to 52
DRAG = 0.25
WANDER = np.array([0.5, 0.25, 0.25])    # how fast each guess may go stale: speed, drift, answer
BLUR = 0.05                             # how wrong a good picture's speed usually is


class Axis:
    def __init__(self, k, answer=None):
        self.k, self.answer = k, answer or START[k]
        self.reset()

    def reset(self):
        self.x = np.array([0.0, 0.0, self.answer])
        self.p = np.diag([0.04, 0.04, 1.0])
        self.at, self.surprise = None, 0.0

    def move(self, push, dt):
        """The guess, dt later, with this push landing on it."""
        v, shove, answer = self.x
        self.x = np.array([v + (answer * push + shove - DRAG * v) * dt, shove, answer])
        f = np.array([[1 - DRAG * dt, dt, push * dt], [0, 1, 0], [0, 0, 1]])
        self.p = f @ self.p @ f.T + np.diag(WANDER ** 2) * dt

    def saw(self, speed, blur=BLUR):
        """A picture came in. Correct the guess by how much it can be trusted."""
        off = speed - self.x[0]
        s = self.p[0, 0] + blur ** 2
        if off * off > 16 * s:          # a wild jump is more likely a bad picture, so believe it less
            s = off * off / 16
        gain = self.p[:, 0] / s
        self.x = self.x + gain * off
        self.p = self.p - np.outer(gain, self.p[0])
        self.p = (self.p + self.p.T) / 2
        self.x[1] = np.clip(self.x[1], -1.5, 1.5)
        self.x[2] = np.clip(self.x[2], *LIMITS[self.k])
        self.surprise += (abs(off) - self.surprise) * 0.05


class Body:
    """Both directions together, fed with every push and every picture."""

    def __init__(self, answers=None):
        self.answers = answers or START
        self.axes = [Axis(k, self.answers[k]) for k in (0, 1)]
        self.sent = []

    def reset(self):
        for a in self.axes:
            a.reset()
        self.sent = []

    def pushed(self, now, right, forward):
        self.sent = [s for s in self.sent if now - s[0] < 1.2] + [(now, right, forward)]

    def landed(self, k, t):
        """The push that is acting at moment t."""
        out = 0.0
        for s in self.sent:
            if s[0] > t - DELAY[k]:
                break
            out = s[1 + k]
        return out

    def saw(self, now, side, forward, turning=False, blind=False):
        for k, speed in enumerate((side, forward)):
            a = self.axes[k]
            if a.at is None or now - a.at > 0.6:
                a.reset()
                a.at = now
                a.x[0] = speed
                continue
            while a.at < now - 1e-6:
                dt = min(0.04, now - a.at)
                a.move(self.landed(k, a.at), dt)
                a.at += dt
            if not blind:
                a.saw(speed, BLUR * (6 if turning and k == 0 else 1))   # turning looks like sliding

    def ahead(self, k, now):
        """How fast it will be going when a push sent right now lands."""
        a = self.axes[k]
        if a.at is None or now - a.at > 0.3:
            return None
        v, shove, answer = a.x
        t = a.at
        while t < now + DELAY[k] - 1e-6:
            dt = min(0.04, now + DELAY[k] - t)
            v += (answer * self.landed(k, t) + shove - DRAG * v) * dt
            t += dt
        return float(np.clip(v, -1.5, 1.5))


def replay(push, eyes, answers=None):
    """One recorded flight. Returns the body at the end, and (time, guess ahead) for each direction."""
    body, i, out = Body(answers or list(START)), 0, []
    for t, _, _, side, grow in eyes:
        while i < len(push) and push[i, 0] <= t:
            body.pushed(*push[i, :3])
            turning = abs(push[i, 3]) > 0.03
            i += 1
        body.saw(t, side, grow, turning=i > 0 and turning)
        out.append((t, body.ahead(0, t), body.ahead(1, t)))
    return body, np.array(out, float)
