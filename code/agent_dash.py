"""The dashboard, with the AI built in. Double-click RUN DASHBOARD.

Everything is on one page: live video with the AI's boxes on it, one chat for every order, and all
the regular buttons. The old dashboard (/old) and Bert's page, if he is here, are in the same program.
"""
import json
import os
import re
import sys
import threading
import time
import webbrowser

import agent_plan
import drone_bot
import drone_dash
import drone_skills
try:
    import fly_dash
except ImportError:         # Bert, the fly brain, is optional
    fly_dash = None
from agent_crew import Crew
from agent_job import AgentJob, Sight
from agent_learn import Learner
from agent_where import Where
from drone_run import load_steer
from drone_view import WEB_PORT

HERE = os.path.dirname(os.path.abspath(__file__))
HELLO = "Tell me what you want, in your own words. Like: check on the dog, or go see what's in the next room. You can also click a box on the video."


EXTRA = r"\b(please|now|right|just|it|the|drone|down|immediately|asap|emergency|quick|quickly|hey|ok|okay|bert|and|motors|everything)\b"


def urgent(text):
    """'land' or 'stop' when that is all it says, however it is worded. These never wait for anything."""
    bare = " ".join(re.sub(EXTRA, " ", re.sub(r"[^a-z' ]", " ", text.lower())).split())
    if bare in ("land", "abort", "come", "touch") and (bare != "come" and bare != "touch" or "down" in text.lower()) or re.search(r"^(stop|cancel) (and )?land$", bare):
        return "land"
    return "stop" if bare in ("stop", "wait", "hold on", "hold", "freeze", "cancel", "never mind", "nevermind", "no", "stop stop") else ""


def words(step):
    return step["title"] if step["do"] == "skill" else agent_plan.words(step)


class Agent:
    def __init__(self, video, flight, eyes, places):
        self.video, self.flight, self.eyes, self.places = video, flight, eyes, places
        self.sight, self.job, self.lines, self.number = Sight(video, eyes), None, [], 0
        self.waiting, self.done, self.thinking = [], [], False
        self.learner, self.asked, self.landed = Learner(), None, 0.0
        self.where = Where(video, eyes).start()
        self.say(HELLO)
        self.crew = Crew(video, flight, eyes, self.say).start()
        self.sight.start()
        threading.Thread(target=self.watch, daemon=True).start()

    def say(self, text, who="agent"):
        self.number += 1
        self.lines = (self.lines + [{"id": self.number, "text": text, "who": who}])[-200:]

    def names(self):
        return [p["name"] for p in self.places.book["places"]] if self.places else []

    def flying(self):
        return self.flight.state == "flying" and self.job is not None and self.flight.auto is self.job

    def watch(self):
        """Says how it ended, once, whoever ended it."""
        while True:
            time.sleep(0.15)
            job = self.job
            if self.flight.state != "ground":
                self.landed = time.time()
            elif time.time() - self.landed > 4:             # the recording is closed by now
                self.learner.study(self.say if self.landed else None)
            if job and job.trying and self.flight.crashed:
                job.graded(0.0, "crashed")
            if job and self.flight.auto is not job and (job.began or self.flight.state != "flying"):
                self.job, self.sight.want = None, ""
                if self.flight.crashed and self.learner.styles.last and time.time() - self.learner.styles.last["time"] < 3 and not job.trying:
                    self.learner.styles.told(False)         # "through", then straight into something: that wasn't a good one
                if self.flight.state == "flying" and not job.finished:      # a button, a skill or Bert took over
                    self.say("You took over, so I let go. Tell me when you want me flying again.")
                    continue
                note = self.flight.note.replace("Landing: ", "").replace("Landed: ", "")
                self.say("Landing. All done." if job.finished else "Landing." if note.strip(". ").lower() in ("", "landing") else f"I stopped: {note[:1].lower() + note[1:]}")

    def ready(self):
        if not load_steer():
            raise ValueError("Do the wiggle test first, so I know left from right. It's under Setup.")
        if not self.sight.latest():
            raise ValueError(self.sight.trouble or "My sight is still waking up, or there's no video yet. Give it a few seconds.")
        if self.flight.state == "ground" and self.eyes.blind() > 1 and not self.eyes.dark():
            raise ValueError("The camera can't make out the room. More light, or face me at something with detail.")

    def go(self, steps, add=False):
        self.ready()
        f = self.flight
        with f.lock:
            if self.flying():
                self.job.add(steps) if add else self.job.replace(steps)
            else:
                job = AgentJob(self.eyes, load_steer(), self.sight, steps, self.places, self.say, self.learner, self.where)
                job.flight = f
                if f.state == "flying":                     # take over from the regular bot or Bert, in the air
                    f.steps, f.sticks, f.step_end, f.settle_end = [], (0, 0, 0, 0), 0, 0
                    f.mission, f.retry_at, f.auto = None, 0.0, job
                else:
                    f.run_auto(job)
                    self.say("Taking off.")
                self.job = job
            self.waiting = []

    def hear(self, text):
        text = re.sub(r"\s+", " ", str(text)).strip()[:400]
        if not text:
            return
        self.say(text, "you")
        t, flying = text.lower(), self.flight.state == "flying"
        if urgent(t) == "land" and self.flight.state != "ground":
            self.waiting = []
            self.flight.land("Landing: you told me to")
            return self.say("Landing now.")
        if urgent(t) == "stop":
            self.waiting = []
            if self.flying():
                self.job.replace([])
                return self.say("Stopped. Holding still. Say land, or tell me what's next.")
            if flying:                                      # a skill, Bert or a hand push has it: catch it and hold
                try:
                    self.go([])
                    return self.say("I've got it. Holding still.")
                except ValueError:
                    self.flight.land("Landing: you said stop")
                    return self.say("I can't see well enough to hold it, so I'm landing.")
            return self.say("Okay, cancelled.")
        verdict = re.search(r"^\W*((good (job|one|boy))|(that )?(was )?(it )?(worked|perfect|nice|good)|you (did it|made it))\W*$|^\W*((that )?(was )?(bad|wrong)|(that|it|you) (missed|crashed|didn'?t (work|make it))|bad (job|one)|you hit (it|the \w+|something))\W*$", t)
        if verdict and self.learner.styles.told(bool(verdict[1])):
            return self.say("Nice. I'll fly it that way more." if verdict[1] else "Got it. I'll count that as a miss and try it differently.")
        if self.waiting and re.search(r"^\W*(yes|yeah|yep|go|go for it|do it|ok|okay|sure|start|confirm)\W*$", t):
            return self.confirm()
        if re.search(r"\b(what|which|can) (do|can|are) you (see|looking at|see anything)|what'?s (in front|there|ahead)", t):
            return threading.Thread(target=self.describe, daemon=True).start()
        if re.search(r"^\W*(do you know )?where (are you|r u|am i|is it|you at)( at| now| right now)*\W*$", t):
            return self.say(self.where.words())
        if re.search(r"\b(check|review|look at) (the |my )?(last )?(runs?|flights?)\b|\bhow('?d| did| was| were) (that|it|the (last )?(runs?|flights?))( go| do)?\W*$", t):
            return self.say(self.crew.reviewer.summary())
        if re.search(r"\b(crew|sub ?agents?|helpers)\b", t):
            return self.say(self.crew.words())
        if re.search(r"what can you do|\bhelp\b|commands", t):
            return self.say("Just tell me what you want. I can explore the house, find a room, search room to room for the dog, a person or furniture, "
                            "go through open doorways and back, turn around, tell you where I am, follow you, fly to saved places, take pictures and come back. After a flight, tell me if it worked and I'll learn from it.")
        if re.search(r"^\W*(hi|hey|hello|yo|thanks|thank you)\b[\w\s]{0,10}\W*$", t):
            return self.say("Hey. What do you want to do? You can just say it, like: check on the dog, or explore the house.")
        if re.search(r"\b(how('?s| is|) the battery|battery left|how long)\b", t):
            return self.say(f"We've flown {self.flight.flown / 60:.0f} minutes on this battery. I can't read the exact level.")
        try:
            if self.regular(text, t):
                return
        except (ValueError, OSError) as e:
            return self.say(str(e))
        threading.Thread(target=self.think, args=(text, flying), daemon=True).start()

    def regular(self, text, t):
        """Orders the regular dashboard already knew. True if this was one."""
        video, places = self.video, self.places
        answer = places.answer(t) if places else None
        if answer:
            self.say(answer)
            return True
        m = re.search(r"^\W*(?:remember|save) (?:this|here|this \w+|it) as (?:the |my )?(.{1,40}?)\W*$", text, re.I)
        if m and places:
            p = places.remember(m[1])
            self.say(f"Saved. {p['name']} has {len(p['photos'])} view{'s' if len(p['photos']) != 1 else ''} now.")
            return True
        if re.search(r"^\W*(start |stop )?(record(ing)?|filming|the video|video)\W*$", t):
            on = bool(video.status().get("recording"))
            if on == ("stop" in t):
                video.record()
                self.say("Stopped recording. It's in your flights folder." if on else "Recording.")
            else:
                self.say("It's already recording." if on else "It isn't recording.")
            return True
        found = drone_bot.skill(text, self.names()) if re.search(r"\bhallway( run)?\W*$|\bmap (this|the|my) (spot|room)\W*$", t) else None
        if not found:
            return False
        kind, options = found
        self.waiting = [{"do": "skill", "kind": kind, "options": options, "title": drone_skills.NAMES[kind]}]
        self.say("Ready. Press Go, or say yes.")
        return True

    def start_skill(self, step):
        if self.eyes.blind() > 1 and not self.eyes.dark():
            raise ValueError("The camera can't make out the room. More light, or face something with detail.")
        make = drone_skills.build(step["kind"], self.eyes, self.places, step["options"])
        self.flight.do_skill(make, make().name)
        self.waiting = []
        self.say("Doing it: " + step["title"].lower() + ".")

    def think(self, text, flying):
        self.thinking = True
        try:
            add = flying and bool(re.search(r"^\W*(then|and then|after that|also|next)\b", text.lower()))
            steps, who, say = agent_plan.plan(text, flying, self.names())
            if flying and not add and [s["do"] for s in steps] == ["land"]:
                self.waiting = []
                self.flight.land("Landing: you told me to")     # landing never waits for sight or steering
                return self.say("Landing now.")
            self.asked = None if who == "rules" else (text, [s for s in steps if s["do"] != "takeoff"])
            if flying and who == "rules":                   # already up: do it straight away
                self.go(steps, add)
                return self.say(("After this: " if add else "Okay: ") + ", then ".join(words(s).lower() for s in steps) + ".")
            self.waiting = steps
            self.say(say or "Here's my plan. Press Go, or say yes.")
            if any(s["do"] in ("door", "room") for s in steps) and self.where.room:
                self.say("Open the door all the way first. Part open, the gap is too tight for me.")
        except ValueError as e:
            self.say(str(e))
        except Exception as e:                              # Ollama can answer with anything
            self.say(f"I couldn't make sense of that one ({type(e).__name__}). Say it another way?")
        finally:
            self.thinking = False

    def confirm(self):
        if not self.waiting:
            return self.say("There's no plan yet. Tell me what to do.")
        try:
            if self.waiting[0]["do"] == "skill":
                return self.start_skill(self.waiting[0])
            self.go(self.waiting)
            if self.asked:                                  # you agreed with my guess, so next time I'll know
                agent_plan.remember(*self.asked)
                self.asked = None
        except ValueError as e:
            self.say(str(e))

    def describe(self):
        before, self.sight.want = self.sight.want, self.sight.want or "anything"
        began = time.time()
        while time.time() - began < 6 and not [a for a in self.sight.since(began) if "things" in a]:
            time.sleep(0.1)
        time.sleep(0.8)
        looks, self.sight.want = self.sight.since(began), before
        if not looks:
            return self.say("I can't see anything. Is the drone on and connected?")
        side = lambda g: "on the left" if g["left"] + g["right"] < 0.7 else "on the right" if g["left"] + g["right"] > 1.3 else "straight ahead"
        door, things, parts = AgentJob.best_door()(looks[-1]), {}, []
        for a in looks:
            for g in a.get("things", []):
                if g["sure"] > 0.3:
                    things[g["name"]] = g
        if door:
            parts.append("an open doorway " + side(door) + "")
        parts += [f"maybe a {n} {side(g)}" for n, g in things.items()]
        self.say(("I see " + "; ".join(parts) + ".") if parts else "Nothing I recognize. " + ("It's pretty dark in here." if self.eyes.dark() else "Mostly walls."))


def add_agent(video, flight, eyes, places, base):
    agent = Agent(video, flight, eyes, places)

    class AgentDash(base):
        def reply(self, body, kind):
            if self.path == "/old" and kind.startswith("text/html"):
                body = body.replace(b"<main>", b'<main><a href="/" style="grid-column:1/-1;justify-self:start">Back to the new dashboard</a>', 1)
            elif self.path == "/map" and kind.startswith("text/html"):      # same page, new colors
                for a, b in ((b"#14181c", b"#0d2c54"), (b"#1c2329", b"#0a2344"), (b"#26303a", b"#174278"), (b"#33404c", b"#1f5291"), (b"#55616b", b"#5f8cc4"), (b"#7cc4ff", b"#b9dcff")):
                    body = body.replace(a, b)
            elif self.path == "/fly" and kind.startswith("text/html"):
                body = body.replace(b'<button id="land">', b'<a href="/" style="color:inherit">Dashboard</a><button id="land">', 1)
            super().reply(body, kind)

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/old" and self.local():
                return self.reply(drone_dash.PAGE.encode(), "text/html; charset=utf-8")
            if path == "/agent/room" and self.local():
                return self.answer(agent.where.drawing())
            if path not in ("/", "/agent", "/agent/status"):
                return super().do_GET()
            if not self.local():
                return self.send_error(403)
            if path != "/agent/status":
                with open(os.path.join(HERE, "dash_page.html"), "rb") as f:
                    page = f.read()
                return self.reply(page if fly_dash else page.replace(b'<a href="/fly">Bert</a>', b""), "text/html; charset=utf-8")
            flight.page_seen = time.time()
            since = int(self.path.split("since=")[-1]) if "since=" in self.path else 0
            look, job, mine = agent.sight.latest() or {}, agent.job, agent.flying()
            return self.answer({**video.status(), "state": flight.state, "note": flight.note, "crashed": flight.crashed, "unlocked": flight.passed_test(),
                "seconds": int(time.time() - flight.started) if flight.state == "flying" else 0, "flown": int(flight.flown), "dark": eyes.dark(),
                "light": round(eyes.light), "mine": mine, "now": job.now_step if mine else "", "next": [words(s) for s in job.todo] if mine else [],
                "plan": [words(s) for s in agent.waiting], "thinking": agent.thinking, "doors": look.get("doors", []), "things": look.get("things", []),
                "map": look.get("map", ""), "seeing": bool(look), "trouble": agent.sight.trouble, "speed": round(agent.sight.speed * 1000), "room": agent.where.now(), "learned": agent.learner.status(), "crew": agent.crew.status(), "graded": bool(agent.learner.styles.last and time.time() - agent.learner.styles.last["time"] < 120),
                "lines": [x for x in agent.lines if x["id"] > since]})

        def do_POST(self):
            if not self.path.startswith("/agent/"):
                return super().do_POST()
            if not self.local() or self.headers.get("X-Drone") != "1":
                return self.send_error(403)
            try:
                body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 20000)) or b"{}")
                if self.path == "/agent/say":
                    agent.hear(body.get("text", ""))
                elif self.path == "/agent/go":
                    agent.confirm()
                elif self.path == "/agent/cancel":
                    agent.waiting = []
                    agent.say("Okay, cancelled.")
                else:
                    return self.send_error(404)
                self.answer({})
            except (ValueError, AttributeError, TypeError, OSError) as e:
                self.answer({"error": str(e)})

    return AgentDash


def main(*args, browser=True, **more):
    if not drone_dash.Eyes:
        print("Run RUN SETUP first, on your normal Wi-Fi.")
        return 1
    regular = drone_dash.dashboard

    def all_three(video, flight, eyes, places=None, *rest, **extra):
        return add_agent(video, flight, eyes, places, regular(video, flight, eyes, places, *rest, **extra))

    drone_dash.dashboard = all_three
    if browser:
        threading.Timer(1.5, webbrowser.open, [f"http://127.0.0.1:{WEB_PORT}/"]).start()
    return (fly_dash or drone_dash).main(*args, browser=False, **more)


if __name__ == "__main__":
    sys.exit(main())
