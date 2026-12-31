"""Flight control for WIFI_8K_ drones, with the safety limits in one place.

Used by drone_motor_test.py and drone_dash.py. Run those, not this.
"""
import json
import socket
import threading
import time

from drone_files import setting
from drone_check import FLIGHT_PORT

TAKEOFF, LAND, CUT, UNLOCK, LEVEL = 0x01, 0x02, 0x04, 0x40, 0x80
TRIM_FILE = setting("trim.json")
MAX_TRIM = 0.25         # a trim is a small steady push that cancels drift
TEST_FILE = setting("motor_test.json")

# Safety limits. The bot, the buttons and the AI model all go through these.
STICK = 0.35            # how hard it may push, 0 to 1
MAX_MOVE = 1.5          # seconds per move
MAX_UP = 1.5            # total seconds of climbing above takeoff height
MAX_FLIGHT = 180        # seconds, then it lands
PAGE_TIMEOUT = 3        # dashboard closed or frozen: land
PEEK = 2.6              # seconds after takeoff before judging the light from the air
VIDEO_TIMEOUT = 1.5     # picture lost: land
SETTLE = 0.8            # pause after every move
MAX_STEPS = 60
MAX_RETRY_FLOWN = 300   # seconds flown on this battery, then no automatic retries

#            roll pitch throttle yaw
MOVES = {"forward": (0, 1, 0, 0), "back": (0, -1, 0, 0),
         "right": (1, 0, 0, 0), "left": (-1, 0, 0, 0),
         "up": (0, 0, 1, 0), "down": (0, 0, -1, 0),
         "turn_right": (0, 0, 0, 1), "turn_left": (0, 0, 0, -1),
         "hold": (0, 0, 0, 0)}
OTHER = ("takeoff", "land", "photo", "record", "stop_recording")


def packet(sticks=(0, 0, 0, 0), command=0, sum_all=True):
    body = [max(1, min(254, round(128 + 127 * s))) for s in sticks] + [command]
    check = body[0] ^ body[1] ^ body[2] ^ body[3] ^ (command if sum_all else 0)
    return bytes([0x66] + body + [check, 0x99])


IDLE = bytes([0xAA, 0x80, 0x80, 0x00, 0x80, 0x00, 0x80, 0x55])
# Stop is always sent with both checksums, so it works whichever one the drone wants.
CUT_PACKETS = [bytes([0x66, 0x80, 0x80, 0x00, 0x80, CUT, c, 0x99]) for c in (0x84, 0x80)]


def clean(steps):
    """Keep only known steps, inside the limits. Raises ValueError if not usable."""
    if not isinstance(steps, list) or not steps:
        raise ValueError("I don't have any steps for that.")
    if len(steps) > MAX_STEPS:
        raise ValueError("That's too many steps for one battery.")
    out = []
    for s in steps:
        do = s.get("do") if isinstance(s, dict) else None
        if do in MOVES:
            try:
                secs = float(s.get("seconds", 0.5))
            except (TypeError, ValueError):
                secs = 0.5
            if not secs > 0:        # also catches "not a number"
                secs = 0.5
            out.append({"do": do, "seconds": round(max(0.2, min(MAX_MOVE, secs)), 2)})
        elif do in OTHER:
            out.append({"do": do})
        else:
            raise ValueError(f"I don't know how to do: {do}")
    return out
CLIMB, SOFT_AHEAD = 2.9, 0.03   # seconds a takeoff climbs for, and the most it may push forward or back meanwhile


class Flight:
    def __init__(self, video):
        self.video, self.host = video, video.host
        self.lock = threading.RLock()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("", 0))
        self.flown = 0.0         # seconds in the air since the last fresh battery
        self.last_tick = time.time()
        self.state, self.note = "ground", ""     # ground, flying, landing, bench
        self.steps, self.now_doing = [], ""
        self.sticks, self.step_end, self.settle_end = (0, 0, 0, 0), 0, 0
        self.command, self.command_end, self.cut_end = 0, 0, 0
        self.started, self.landed_at, self.up_used, self.page_seen = 0, 0, 0, 0
        self.silent = False
        self.auto_recording, self.auto, self.auto_push = False, None, (0.0, 0.0, 0.0)
        self.mode, self.mission, self.retry_at = "test", None, 0.0
        self.last_steer_log, self.eyes, self.crashed = 0, None, False
        self.way = {"sum_all": True, "same_port": False, "unlock_first": False}
        self.next_command = 0
        self.load_way()
        self.trim, self.level_end = [0.0, 0.0], 0      # trim: right+, forward+
        try:
            with open(TRIM_FILE) as f:
                saved = json.load(f)
            self.set_trim(saved["right"], saved["forward"], save=False)
        except (OSError, ValueError, KeyError, TypeError):
            pass

    # ---- things people and bots can ask for ----
    def set_trim(self, right, forward, save=True):
        new = [float(right), float(forward)]
        if not all(abs(v) < 100 for v in new):      # also refuses "not a number"
            raise ValueError("That trim isn't a number I can use.")
        with self.lock:
            self.trim = [round(max(-MAX_TRIM, min(MAX_TRIM, v)), 3) for v in new]
            if save:
                self.log("trim", self.trim)
                with open(TRIM_FILE, "w") as f:
                    json.dump({"right": self.trim[0], "forward": self.trim[1]}, f)

    def level(self):
        """Ask the drone to reset its idea of flat. Only while sitting still."""
        with self.lock:
            if self.state != "ground" or self.steps:
                raise ValueError("Land first.")
            self.level_end = time.time() + 1
            self.note = "Level reset sent. Leave it still for 5 seconds."
            self.log("level")

    def load_way(self):
        """Use whichever way of talking worked in the motor test."""
        try:
            with open(TEST_FILE) as f:
                self.way.update(json.load(f).get("way", {}))
        except (OSError, ValueError, AttributeError, TypeError):
            pass

    def start_motors(self, now):
        self.command, self.command_end, self.next_command = TAKEOFF, now + 1, 0
        if self.way["unlock_first"]:
            self.command, self.next_command = UNLOCK, TAKEOFF

    def passed_test(self):
        try:
            with open(TEST_FILE) as f:
                return json.load(f).get("passed") is True
        except (OSError, ValueError, AttributeError):
            return False

    pilot, hold_size, take_view, climbed = None, 0.0, True, False

    def keep_steering(self, now):
        """Steer from takeoff to touchdown. Skills do their own steering while they run. This
        covers every other moment: the light check, between orders, flying by hand, and landing."""
        if self.state not in ("flying", "landing") or not self.pilot or now - self.started < 1.7:
            return
        if self.auto and not self.peek and now >= self.settle_end:
            return                              # a skill is steering
        if any(self.sticks):                    # you are moving it: only cancel the steady drift
            self.auto_push, self.take_view = (*self.pilot.steady(), 0.0), True
            return
        if self.take_view:
            self.eyes.reset()
            self.hold_size, self.take_view = 0.0, False
        far, ahead = self.pilot.far, self.pilot.stay(self.hold_size)
        if self.state == "flying" and now - self.started < CLIMB:
            # Shooting up makes things look smaller, just like sliding backward does. Believing it
            # threw the drone forward, so it only gets a nudge until it has stopped climbing.
            self.pilot.far, self.climbed = far, True     # stay() limits the push itself while climbing
        elif self.climbed:
            self.climbed, self.take_view = False, True      # up there now: hold this view, not the one from the climb
        self.auto_push = (self.pilot.push(now), ahead, 0.0)

    peek = False                # True while checking the light from the air

    def run_auto(self, job):
        """Take off, let the job fly, then land."""
        with self.lock:
            if self.state != "ground" or self.steps:
                raise ValueError("Land first.")
            self.run_steps([{"do": "takeoff"}])
            self.auto = job
            self.sees = 0.0
            self.peek = bool(self.eyes and self.eyes.dark())    # maybe only the floor is dark

    # ---- skills: test mode lands and retries once, run mode stays up ----
    def set_mode(self, mode):
        if mode not in ("test", "run"):
            raise ValueError("Pick test or run.")
        with self.lock:
            if self.state != "ground":
                raise ValueError("Land first, then switch modes.")
            self.mode, self.mission, self.retry_at = mode, None, 0.0

    def do_skill(self, make, name):
        with self.lock:
            if self.state == "flying" and self.mode == "run" and name != "map this spot":
                self.steps, self.sticks, self.step_end, self.settle_end = [], (0, 0, 0, 0), 0, 0
                self.auto = make()
            else:
                self.run_auto(make())
            self.mission = {"make": make, "name": name, "attempt": 1}
            self.retry_at, self.note = 0.0, ""

    def mission_over(self, worked, why, crashed=False):
        """Called once per try, after the learner has been told."""
        m, self.retry_at = self.mission, 0.0
        if not m:
            return
        if worked or self.mode != "test" or m["attempt"] >= 2 or m["name"] == "map this spot":
            if not worked and m["attempt"] >= 2:
                self.note += " That was the second try, so I stopped."
            self.mission = None
        elif any(w in why for w in ("lost track", "stuck", "too far out", "software", "closed", "lost the video")):
            self.mission = None
            self.note += " No automatic second try, because it may be against something. Set it back at the start and press it again."
        elif crashed:
            self.mission = None
            self.note += " No automatic retry after a crash. Check it, then press the skill again."
        else:
            self.retry_at = float("inf")        # set for real once it has landed

    def maybe_retry(self, now):
        m = self.mission
        if not m or not self.retry_at or self.state != "ground":
            return
        if self.retry_at == float("inf"):
            self.retry_at = now + 6
        self.note = f"Trying {m['name']} once more in {max(0, int(self.retry_at - now) + 1)}. Space or Esc cancels."
        if now < self.retry_at:
            return
        self.retry_at = 0.0
        if now - self.page_seen > PAGE_TIMEOUT or self.video.shaky() or not self.eyes or (self.eyes.blind() > 1 and not self.eyes.dark()):
            self.mission, self.note = None, "Skipped the second try: the camera can't see well from here."
            return
        if self.flown > MAX_RETRY_FLOWN:
            self.mission, self.note = None, "Skipped the second try: charge the battery first."
            return
        try:
            self.run_auto(m["make"]())
            m["attempt"], self.mission, self.note = 2, m, ""
        except ValueError as e:
            self.mission, self.note = None, str(e)

    def look_from_above(self, now):
        """It was dark on the ground, where the camera mostly sees floor and shadow. Hold still
        a few feet up and check again. Flights in a lit room read 58 or more by now, dark ones 48 or less."""
        up = now - self.started
        self.auto_push, self.now_doing = (0.0, 0.0, 0.0), "checking the light from the air"
        if up < PEEK:
            return
        # What matters is whether it can see enough to steer by. Dim rooms gave it 60 points
        # or more and flew fine. The rooms that were really too dark gave it under 40.
        self.sees = 0.9 * self.sees + 0.1 * (self.eyes.points if self.eyes.blind() < 0.2 else 0)
        if self.eyes.light > 27 and self.eyes.blind() < 0.2 and (self.sees > 45 or up > PEEK + 0.6 and self.sees > 40):
            self.peek = False
        elif up > PEEK + 1:
            why = (f"Landing: still too dark from up here (light {self.eyes.light:.0f}). Turn on more lights."
                   if self.eyes.dark() else "Landing: bright enough, but nothing up here to steer by. Face it at something with detail.")
            self.land(why)          # nothing to learn from this, and no second try

    def fly_auto(self, now):
        if self.peek:
            return self.look_from_above(now)
        if self.pilot and not self.auto.began and getattr(self.auto, "steering", None):
            self.auto.steering = self.pilot         # one pilot for the whole flight, so nothing learned is lost
        why, push = self.auto.problem(now) if self.auto.began else "", None
        try:
            if not why:
                push = self.auto.step(now)
                if not self.auto:
                    return              # the job itself cut the motors or landed
            if push is None:
                why = why or self.auto.finish()
        except Exception as e:
            why = f"Landing: software problem ({e})"
        if why:
            job, self.auto_push = self.auto, (0.0, 0.0, 0.0)
            if self.mode == "run" and self.mission and job.finished and not getattr(job, "lands", False):
                from drone_skills import Hover
                self.note, self.auto = why + " Holding for your next order.", Hover(job.eyes, job.steer, forever=True)
                self.teach(job)
                return self.mission_over(True, why)
            mission = self.mission
            self.land(why)
            self.mission = mission
            self.teach(job)
            return self.mission_over(job.finished, why)
        self.auto_push, self.now_doing = push, self.auto.name
        if now - self.last_steer_log > 0.09:
            self.last_steer_log = now
            e = self.auto.eyes
            push = tuple(push)[:2]
            row = [round(v, 4) for v in (e.side, e.grow, e.side_sum, e.grow_sum, e.points, *push)]
            self.log("steer", row)
            if getattr(self.auto, "steady", True):
                self.auto.rows.append([now] + row)

    def run_steps(self, steps):
        steps = clean(steps)
        with self.lock:
            self.auto, self.auto_push = None, (0.0, 0.0, 0.0)
            self.peek = False
            self.mission, self.retry_at = None, 0.0
            if any(s["do"] == "takeoff" for s in steps) and self.crashed:
                raise ValueError("It crashed. Check the drone, then press I checked it.")
            if any(s["do"] == "takeoff" for s in steps) and not self.passed_test():
                raise ValueError("Locked. Run the motor test first, propellers off.")
            if self.state in ("landing", "bench"):
                raise ValueError("Wait until it has landed.")
            first = next((s["do"] for s in steps if s["do"] in MOVES or s["do"] == "takeoff"), None)
            if self.state == "ground" and first and first != "takeoff":
                raise ValueError("It's on the ground. Start with takeoff.")
            if first == "takeoff" and self.state == "ground" and self.video.shaky():
                raise ValueError(self.video.shaky())
            self.steps, self.step_end, self.settle_end = steps, 0, 0
            self.sticks = (0, 0, 0, 0)

    def land(self, why="Landing"):
        with self.lock:
            self.steps, self.sticks, self.now_doing = [], (0, 0, 0, 0), "land"
            self.next_command = 0
            job = self.auto
            if job and getattr(job, "began", 0) and getattr(job, "steady", False):
                self.hold_size, self.take_view = getattr(job, "size", 0.0), False   # land under the same view
            elif job:
                self.take_view = True
            self.auto, self.auto_push = None, (0.0, 0.0, 0.0)
            if self.state == "ground" and self.mission:
                self.note = "Second try cancelled."
            self.mission, self.retry_at = None, 0.0
            self.step_end = self.settle_end = 0
            if self.state in ("flying", "landing"):
                self.state, self.note = "landing", why
                self.command, self.command_end = LAND, time.time() + 1
                self.landed_at = time.time() + 8
                self.log("land", why)

    def cut(self, why="Motors cut"):
        with self.lock:
            self.steps, self.sticks, self.command, self.next_command = [], (0, 0, 0, 0), 0, 0
            self.step_end = self.settle_end = 0
            self.silent, self.level_end = False, 0
            self.auto, self.auto_push = None, (0.0, 0.0, 0.0)
            self.mission, self.retry_at = None, 0.0
            self.cut_end = time.time() + 2
            self.state, self.note, self.now_doing = "ground", why, ""
            self.log("cut", why)
        for data in CUT_PACKETS * 3:
            self.raw(data)

    def crash(self, why):
        """Motors off at once, and no more takeoffs until a person has looked."""
        job, mission = self.auto, self.mission
        self.crashed = True             # first, so nothing can take off in between
        self.cut(why)
        self.mission = mission
        self.teach(job, crashed=True)
        self.mission_over(False, why, crashed=True)

    def teach(self, job, crashed=False):
        """After a hallway run, let the learner adjust the settings."""
        if not job or not hasattr(job, "steer") or getattr(job, "forever", False):
            return
        try:
            import drone_tune
            from drone_run import STEER_FILE
            trim, steer, words = drone_tune.learn(job.rows, self.trim, job.steer, job.finished, crashed, job.name,
                                                  self.mission["attempt"] if self.mission else 1, job.why or self.note)
            if trim != self.trim:
                self.set_trim(*trim)
            if steer != job.steer:
                with open(STEER_FILE, "w") as f:
                    json.dump(steer, f)
            if hasattr(job, "lesson"):
                words = job.lesson(crashed)
            self.note = self.note.rstrip(".") + ". " + words
            self.log("learned", [trim, steer, words])
        except Exception as e:          # learning must never get in the way of flying
            self.log("learning problem", str(e))

    def bench(self):
        """Motor test only: start the motors, no propellers."""
        with self.lock:
            self.state, self.sticks = "bench", (0, 0, 0, 0)
            self.start_motors(time.time())

    # ---- the loop that talks to the drone ----
    def raw(self, data):
        if self.video.joined():
            try:
                sock = self.video.sock if self.way["same_port"] and self.video.sock else self.sock
                sock.sendto(data, (self.host, FLIGHT_PORT))
                self.video.note("sent", data.hex(" "))
            except OSError:
                pass

    def log(self, do, detail=""):
        self.video.note(do, detail)
        if do == "steer":
            return          # ten a second: recorder only
        try:
            with open("flights/flight_log.jsonl", "a") as f:
                f.write(json.dumps({"time": round(time.time(), 2), "picture": self.video.count,
                                    "do": do, "detail": detail}) + "\n")
        except OSError:
            pass

    def start(self):
        threading.Thread(target=self.loop, daemon=True).start()
        threading.Thread(target=self.hear, daemon=True).start()

    def hear(self):
        """Log replies on the control link. They never affect flying."""
        while True:
            try:
                data, addr = self.sock.recvfrom(2048)
            except OSError:
                time.sleep(0.1)
                continue
            if addr[0] == self.host:
                self.video.extra("control reply", data[:64])
                self.video.note("drone reply", data[:64].hex(" "))

    def loop(self):
        last_idle = 0
        while True:
            began = time.time()
            try:
                with self.lock:
                    data = self.tick(began)
                if data == IDLE:
                    if began - last_idle > 0.79:
                        last_idle = began
                        self.raw(data)
                elif data:
                    self.raw(data)
            except Exception as e:      # a bug must never leave it flying blind
                self.raw(self.fallback(began, e))
            time.sleep(max(0.005, 0.04 - (time.time() - began)))

    def fallback(self, now, problem):
        """tick() broke. Land without any of the clever parts, because one of them is what broke.
        The drone must keep hearing from us: if it hears nothing, its motors stop in midair."""
        with self.lock:
            if self.state == "bench":
                self.cut(f"Motors off: software problem ({problem})")
            if self.state == "flying":
                self.land(f"Landing: software problem ({problem})")
            self.pilot, self.auto, self.auto_push, self.sticks = None, None, (0.0, 0.0, 0.0), (0, 0, 0, 0)
            if self.state == "landing" and now > self.landed_at:
                self.state, self.now_doing, self.cut_end = "ground", "", now + 1
            if now < self.cut_end:
                self.flip = not getattr(self, "flip", False)
                return CUT_PACKETS[self.flip]
            return packet(command=LAND if self.state == "landing" and now < self.command_end else 0, sum_all=self.way["sum_all"])

    def tick(self, now):
        if self.state in ("flying", "landing"):
            self.flown += min(1, now - self.last_tick)
        self.last_tick = now
        if self.silent:
            return None
        if now < self.cut_end:
            self.flip = not getattr(self, "flip", False)
            return CUT_PACKETS[self.flip]
        if self.state == "flying":
            if now - self.page_seen > PAGE_TIMEOUT:
                self.land("Landing: dashboard closed")
            elif self.video.age() > VIDEO_TIMEOUT:
                self.land("Landing: lost the video")
            elif now - self.started > MAX_FLIGHT:
                self.land("Landing: time limit")
        if self.eyes and self.state == "flying" and now - self.started > 1.0:
            if self.eyes.tumbling():
                self.crash("Crash detected: motors off")
                return CUT_PACKETS[0]
            if 3.5 < now - self.started < 4.5 and self.eyes.calm and self.eyes.points > 60 and self.eyes.blind() < 0.2:
                self.cut("It never left the ground, so I turned the motors off. Try a fresh battery, then turn the drone off and on.")
                return CUT_PACKETS[0]
            if now - self.started > 3.5 and self.eyes.dropped():
                self.crash("Not moving: motors off (it's down, or never took off)")
                return CUT_PACKETS[0]
        if self.eyes and self.state == "landing" and (self.eyes.tipped() or now - self.landed_at > -6 and self.eyes.tumbling()):
            # A bump at touchdown is not a crash. Motors off, but no lock and no second try.
            why = self.note
            self.cut("Landed with a bump, motors off. " + why.replace("Landing: ", "It landed because: ", 1))
            return CUT_PACKETS[0]
        if self.eyes and self.state == "landing" and now - self.landed_at > -6 and self.eyes.still() > 0.6:
            self.landed_at = min(self.landed_at, now)       # touched down: motors off now
        self.maybe_retry(now)
        if self.state in ("ground", "flying"):
            self.next_step(now)
            if self.auto and self.state == "flying" and now >= self.settle_end:
                self.fly_auto(now)
        if self.state == "landing" and now > self.landed_at:
            self.state, self.now_doing = "ground", ""
            self.cut_end = now + 1          # make sure the motors are off
            self.note = "Landed" if self.note == "Landing" else self.note.replace("Landing: ", "Landed: ", 1)
        if self.auto_recording and self.state == "ground":
            self.auto_recording = False
            self.video.set_record(False)
        if self.state == "ground":
            if now < self.level_end:
                return packet(command=LEVEL, sum_all=self.way["sum_all"])
            # Centered sticks 25 times a second, like the real remote. Slower than
            # that and the drone flashes its lights: "no controller".
            return packet(sum_all=self.way["sum_all"])
        if now >= self.command_end and self.next_command:
            self.command, self.command_end, self.next_command = self.next_command, now + 1, 0
        sticks = list(self.sticks)
        self.keep_steering(now)
        if self.state in ("flying", "landing"):
            sticks[0] += self.trim[0] + self.auto_push[0]
            sticks[1] += self.trim[1] + self.auto_push[1]
            sticks[3] += self.auto_push[2] if len(self.auto_push) > 2 else 0.0
            if self.eyes and abs(sticks[3]) > 0.03:
                self.eyes.turning(now)
            if self.pilot:
                self.pilot.pushed(now, sticks[0] - self.trim[0], sticks[1] - self.trim[1])
        return packet(sticks, self.command if now < self.command_end else 0, self.way["sum_all"])

    def next_step(self, now):
        if now < self.step_end:
            return
        if any(self.sticks):
            self.sticks, self.settle_end = (0, 0, 0, 0), now + SETTLE
        if now < self.settle_end:
            return
        self.now_doing = ""
        if not self.steps:
            return
        step = self.steps.pop(0)
        do = self.now_doing = step["do"]
        self.log(do, step.get("seconds", self.trim if do == "takeoff" else ""))
        if do == "takeoff":
            if self.state == "ground":
                self.state, self.note, self.started, self.up_used = "flying", "", now, 0
                self.page_seen = now
                if self.eyes:
                    self.eyes.zero(now + 1.6)       # takeoff spot is 0,0 and facing 0 degrees
                self.load_way()
                self.pilot, self.take_view = None, True
                if self.eyes:
                    from drone_run import Steering, load_steer
                    steer = load_steer()
                    self.pilot = Steering(self.eyes, steer) if steer else None
                    if self.pilot:
                        self.pilot.climbing = now + CLIMB
                self.start_motors(now)
                self.settle_end = now + (self.auto.wait if self.auto else 4)
                if not self.video.recording:
                    self.auto_recording = True
                    self.video.set_record(True)
        elif do == "land":
            self.land()
        elif do == "photo":
            self.video.photo()
        elif do in ("record", "stop_recording"):
            self.auto_recording = False
            self.video.set_record(do == "record")
        elif self.state == "flying":
            secs = step["seconds"]
            if do == "up":
                secs = min(secs, MAX_UP - self.up_used)
                if secs <= 0:
                    self.note = "Height limit reached, so it skipped climbing."
                    return
                self.up_used += secs
            elif do == "down":
                self.up_used = max(0, self.up_used - secs)
            self.sticks = tuple(a * STICK for a in MOVES[do])
            self.step_end = now + secs
