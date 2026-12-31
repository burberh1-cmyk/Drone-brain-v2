"""Safety checks that need no drone and no video. Run from the project folder:  python -m unittest discover tests"""
import os
import re
import socket
import sys
import tempfile
import threading
import time
import types
import unittest

CODE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "code")
sys.path.insert(0, CODE)
os.chdir(tempfile.mkdtemp())                    # never touch real settings or flights
for folder in ("settings", "flights", "photos", "places", "maps"):
    os.makedirs(folder)

import agent_dash
import agent_job
import agent_learn
import agent_plan
import drone_fly
import drone_view
from drone_run import Axis


try:
    import fly_job
except ImportError:
    fly_job = None


class Video:
    host, count, recording, sock, box = "192.0.2.1", 1, None, None, None

    def __init__(self):
        self.sent = []

    def note(self, kind, value=""):
        if kind == "sent":
            self.sent.append(bytes.fromhex(value))

    joined = lambda self: True
    age = lambda self: 0
    shaky = lambda self: ""
    extra = photo = set_record = lambda self, *a: None


class Eyes:
    side = grow = side_sum = grow_sum = side_all = grow_all = heading = x = y = last_look = turn_until = seen = 0.0
    points, light, focal, calm, turn_scale, history = 150, 90, 1080, False, 1, []
    blind = still = lambda self: 0
    dark = tumbling = tipped = dropped = lambda self: False
    reset = zero = turning = lambda self, *a: None


class Sight:
    want, speed, trouble = "", 0.1, ""
    since = lambda self, when: []
    latest = lambda self: None


def flight():
    f = drone_fly.Flight(Video())
    f.sock.close()
    f.sock = types.SimpleNamespace(sendto=lambda *a: None)
    f.eyes, f.passed_test = Eyes(), lambda: True
    return f


class Flying(unittest.TestCase):
    def test_a_software_problem_in_the_air_still_lands(self):
        f, now = flight(), time.time()
        f.state, f.started, f.page_seen = "flying", now - 10, now
        f.tick = lambda now: 1 / 0
        f.hear = lambda: None
        f.start()
        time.sleep(1.5)
        lands = [p for p in f.video.sent if p[0] == 0x66 and p[5] == drone_fly.LAND]
        self.assertEqual(f.state, "landing")
        self.assertGreater(len(lands), 10)
        self.assertGreater(len(f.video.sent), 25)           # and it never goes quiet
        f.landed_at = 0
        time.sleep(0.3)
        self.assertEqual(f.state, "ground")
        self.assertEqual(f.video.sent[-1][5], drone_fly.CUT)

    def test_job_that_cuts_its_own_motors(self):
        f = flight()
        f.state, f.started = "flying", time.time() - 10
        job = agent_job.AgentJob(f.eyes, {"side": 6.0, "grow": 3.0}, Sight(), [], None, print)
        job.flight, job.began, job.origin, job.fallen, f.auto = f, time.time() - 9, (0, 0), lambda *a: True, job
        f.fly_auto(time.time())
        self.assertEqual(f.state, "ground")


class Steering(unittest.TestCase):
    def test_drift_guess_works_whichever_way_the_drone_answers(self):
        for gain in (6.0, -6.0):
            a, x, v, t = Axis(gain, 0.2, 2.5, 0.22, (0.6, 6.0, 3.0)), 0.0, 0.0, 100.0
            for _ in range(500):                            # 20 seconds against a steady shove
                push = a.push(t, 0.0)
                a.pushed(t, push)
                v += (gain * a.acting(t - 0.2) + 0.3) * 0.04
                x += v * 0.04
                t += 0.04
                a.see(t, x, v, True)
            self.assertLess(abs(x), 0.05, gain)
            self.assertAlmostEqual(a.drift, 0.3, delta=0.05)

    def test_agent_leans_against_a_slide_either_way(self):
        for side in (6.0, -6.0):
            e = Eyes()
            e.side = 0.2
            j = agent_job.AgentJob(e, {"side": side, "grow": 3.0}, Sight(), [], None, print)
            j.clock = 100.0
            for _ in range(50):
                j.clock += 0.04
                push = j.fly_at(0.0, 0.0)
            self.assertLess(side * push[0], 0)


class Talking(unittest.TestCase):
    def agent(self):
        a, self.landed = object.__new__(agent_dash.Agent), []
        a.lines, a.number, a.waiting, a.job, a.places, a.asked, a.thinking = [], 0, [], None, None, None, False
        a.flight = types.SimpleNamespace(state="flying", auto=None, flown=0, land=self.landed.append)
        a.eyes, a.sight, a.where = Eyes(), Sight(), types.SimpleNamespace(room=None)
        a.learner = types.SimpleNamespace(styles=types.SimpleNamespace(told=lambda w: False))
        return a

    def test_land_works_however_it_is_said_even_when_blind(self):
        for text in ("land", "land please", "Please land", "land the drone", "LAND!!!", "emergency land", "just land it", "land right now", "come down", "stop please"):
            a = self.agent()
            a.hear(text)
            time.sleep(0.05)
            self.assertTrue(self.landed, text)

    def test_other_orders_are_not_mistaken_for_land(self):
        for text in ("don't land", "never land", "land by the couch", "find the dog and land"):
            self.assertNotEqual(agent_dash.urgent(text), "land", text)

    def test_planner_survives_nonsense_from_the_model(self):
        a, old = self.agent(), agent_plan.model
        agent_plan.model = lambda *x: ([{"do": "turn", "degrees": [1]}], "")
        try:
            a.think("flibber the wobble", True)
        finally:
            agent_plan.model = old
        self.assertIn("Say it another way", a.lines[-1]["text"])


class Learning(unittest.TestCase):
    def test_old_flights_are_only_worked_out_once(self):
        os.makedirs("flights/2026-01-01", exist_ok=True)
        paths, worked = [f"flights/2026-01-01/data_{k}.jsonl" for k in range(13)], []
        for p in paths:
            with open(p, "w") as f:
                f.write(p)
        old = agent_learn.read, agent_learn.lessons
        def lessons(path):
            worked.append(path)
            r = agent_learn.np.random.default_rng(len(worked))
            return r.normal(size=(40, agent_learn.INPUTS)), r.normal(size=(40, 2))
        agent_learn.read, agent_learn.lessons = lambda p: (p,), lessons
        try:
            agent_learn.DONE.clear()
            first = agent_learn.train(paths)
            agent_learn.DONE.clear()                        # like closing and opening the dashboard
            self.assertEqual(agent_learn.train(paths), first)
            self.assertEqual(len(worked), 13)
            with open(paths[3], "a") as f:                  # a recording that changed is done again, and only that one
                f.write("more")
            agent_learn.DONE.clear()
            agent_learn.train(paths)
            self.assertEqual(worked[13:], [paths[3]])
            with open(agent_learn.KEPT, "wb") as f:         # a damaged file costs time, nothing else
                f.write(b"broken")
            agent_learn.DONE.clear()
            self.assertIsNotNone(agent_learn.train(paths))
        finally:
            agent_learn.read, agent_learn.lessons = old


class Rest(unittest.TestCase):
    def test_full_disk_does_not_stop_the_video(self):
        v = drone_view.Video("127.0.0.1")
        v.joined = lambda: False
        v.recording = types.SimpleNamespace(write=lambda b: (_ for _ in ()).throw(OSError(28, "full")), close=lambda: None)
        t = threading.Thread(target=v.run, daemon=True)
        t.start()
        time.sleep(0.2)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.sendto(bytes([1, 1, 1, 0, 0, 0, 0, 0]) + b"\xff\xd8\xff abc \xff\xd9", ("127.0.0.1", v.sock.getsockname()[1]))
        time.sleep(0.3)
        self.assertTrue(t.is_alive())
        self.assertEqual(v.count, 1)

    @unittest.skipUnless(fly_job, "Bert is not in this copy")
    def test_new_fly_brain_starts_with_the_fence_on(self):
        self.assertTrue(fly_job.Fly(flight(), Eyes(), lambda *a: None).catch)

    def test_missing_models_are_named(self):
        s, old = agent_job.Sight(Video()), agent_job.MODELS
        agent_job.MODELS = ("nope.onnx",)
        s.start()
        time.sleep(0.2)
        agent_job.MODELS = old
        self.assertIn("nope.onnx", s.trouble)


class Map(unittest.TestCase):
    """The notes an AI finds its way by must match what is really here."""
    ROOT = os.path.dirname(CODE)

    def read(self, *path):
        with open(os.path.join(self.ROOT, *path), encoding="utf-8") as f:
            return f.read()

    def test_every_code_file_is_on_the_map(self):
        text = self.read("code", "CONTEXT.md")
        for name in sorted(os.listdir(CODE)):
            if name.endswith((".py", ".html", ".json", ".md")) and name != "CONTEXT.md" and not name.startswith("fly_"):
                self.assertIn(f"`{name}`", text)

    def test_every_file_the_map_names_exists(self):
        notes = ["CLAUDE.md", "CONTEXT.md", "code/CONTEXT.md", "icm/STATUS.md"]
        for folder, _, files in os.walk(os.path.join(self.ROOT, "icm")):
            notes += [os.path.relpath(os.path.join(folder, f), self.ROOT) for f in files if f.endswith(".md")]
        for note in notes:
            for name in re.findall(r"`([\w./ -]+\.(?:py|md|html|bat)|icm/[\w/-]+)`", self.read(*note.replace("\\", "/").split("/"))):
                if "NN-" in name or "YYYY" in name or name.startswith("python "):
                    continue
                places = [name, "code/" + name]
                self.assertTrue(any(os.path.exists(os.path.join(self.ROOT, *p.split("/"))) for p in places), f"{note} names {name}")


if __name__ == "__main__":
    unittest.main()
