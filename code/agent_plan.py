"""Turns what you say, or just what you want, into steps the agent can fly.

Ordinary orders are understood by rules, instantly. Looser wording goes to your own Ollama
model on this laptop. Either way it is only a plan until you press Go, and every step flies
inside the limits in drone_fly.py.
"""
import json
import math
import os
import re

import drone_bot
from agent_see import THINGS
from drone_files import setting

ALSO = {"tv": "television", "sofa": "couch", "fridge": "refrigerator", "bathroom sink": "sink", "staircase": "stairs", "trash": "trash can",
        "garbage can": "trash can", "bin": "trash can", "hamper": "laundry basket", "laundry": "laundry basket", "bag": "backpack", "puppy": "dog",
        "me": "person", "someone": "person", "human": "person", "desk": "table", "light": "lamp"}
try:                        # your own names for things, like {"rex": "dog"}
    with open(setting("names.json"), encoding="utf-8") as f:
        NAMES = {str(k).lower(): v for k, v in json.load(f).items() if v in THINGS}
except (OSError, ValueError, AttributeError, TypeError):
    NAMES = {}
ALSO.update(NAMES)
PETS = [n for n, v in NAMES.items() if v == "dog"]
NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "a": 1, "an": 1, "a few": 3, "couple": 2, "half a": .5}
KINDS = ("takeoff", "land", "wait", "turn", "move", "up", "down", "photo", "door", "find", "goto", "follow", "place", "scan", "explore", "room", "seek", "back", "tell", "where", "middle", "face")
ROOMS = {"kitchen": ["refrigerator", "sink"], "bathroom": ["toilet", "sink"], "bedroom": ["bed"], "living room": ["couch", "television"]}
ROOM_WORDS = {"kitchen": "kitchen", "bathroom": "bathroom", "restroom": "bathroom", "toilet room": "bathroom", "bedroom": "bedroom", "my room": "bedroom", "living room": "living room",
              "lounge": "living room", "den": "living room", "family room": "living room", "tv room": "living room"}
LEARNED = setting("agent_phrases.json")
SEEK, ROOM, EXPLORE, PIC, END = lambda n: {"do": "seek", "name": n}, lambda n: {"do": "room", "name": n}, {"do": "explore", "rooms": 3}, {"do": "photo"}, {"do": "land"}
DOOR = {"do": "door", "side": None, "through": True}
# Ways people say what they want. Anything close to one of these is understood without Ollama.
WANTS = [
    ([EXPLORE, END], ["explore", "explore the house", "go explore", "fly around", "fly around the house", "check out the house", "look through the house", "go wander around", "go have fun", "do your thing",
                      "do whatever you want", "surprise me", "tour the house", "give me a tour", "go look around the house", "see what you can find", "map my house", "scan the whole house", "go through every room", "patrol the house", "is everything ok in the house"]),
    ([{"do": "explore", "rooms": 2}, END], ["check the next room", "whats in the next room", "see what is in the other room", "go look in the next room", "peek in the other room", "look in there and tell me what you see", "what is behind that door"]),
    ([{"do": "tell"}, END], ["what room is this", "take off and tell me what you see", "look around the room and tell me what is here", "what is in this room", "tell me what you see in here", "where are you right now", "describe the room"]),
    ([SEEK("dog"), PIC, END], ["check on the dog", "wheres my dog", "go see what the dog is doing", "find my dog", "is the dog ok", "take a picture of my dog",
                                *(w.format(p) for p in PETS for w in ("check on {}", "where is {}", "wheres {} at", "spy on {}", "what is {} up to"))]),
    ([SEEK("person"), PIC, END], ["is anyone home", "is anybody home", "is anybody here", "see who is there", "find somebody", "go find my girlfriend", "check if someone is in the house", "who is in the other room", "look for people"]),
    ([{"do": "goto", "name": "person"}], ["come here", "come to me", "come over here", "fly to me", "get over here", "find me"]),
    ([DOOR], ["get out of here", "leave", "leave the room", "go out", "go to the hallway", "get into the hallway", "go in there", "go into the next room", "keep going to the next room"]),
    ([{"do": "back"}], ["go back", "come back", "go back the way you came", "return", "go home", "go back to where you started", "turn back", "head back"]),
    ([SEEK("stairs")], ["go downstairs", "go down the stairs", "go to the basement", "head downstairs", "go upstairs", "go up the stairs", "fly down the steps", "find the stairs"]),
    ([{"do": "wait", "seconds": 5}], ["chill for a sec", "hang tight", "stay right there", "hold up a second", "relax"]),
    ([{"do": "scan"}, END], ["do a spin", "look all around", "spin in a circle", "do a 360"]),
    ([{"do": "up"}, {"do": "scan"}, END], ["show off", "do something cool", "do a trick", "impress my friend"]),
]
SMALL = set("a an the to of in on at and is are it my me you your this that there please can could would will want i im id like just now go for with what whats up some if its be do".split())
MOST = 14


def number(text, words):
    m = re.search(r"(\d+(?:\.\d+)?|\b(?:a few|half a|" + "|".join(k for k in NUMBERS if " " not in k) + r"))\s*(?:" + words + r")\b", text)
    return (NUMBERS.get(m[1]) or float(m[1])) if m else None


def thing(text):
    for name in sorted([*THINGS, *ALSO], key=len, reverse=True):
        if re.search(rf"\b{re.escape(name)}s?\b", text):
            return ALSO.get(name, name)
    return None


def pieces(text):
    """Words and bits of words, so typos and endings still match."""
    out = {}
    for w in re.findall(r"[a-z0-9]+", text.lower().replace("'", "")):
        weight = 0.25 if w in SMALL else 1.0
        out["=" + w] = out.get("=" + w, 0) + weight
        for k in range(len(w) - 2):
            out[w[k:k + 3]] = out.get(w[k:k + 3], 0) + 0.4 * weight
    return out


def close(a, b):
    a, b = pieces(a), pieces(b)
    return sum(v * b.get(k, 0) for k, v in a.items()) / (math.sqrt(sum(v * v for v in a.values()) * sum(v * v for v in b.values())) or 1)


def phrases():
    try:
        with open(LEARNED) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def remember(text, steps):
    """You pressed Go on what it guessed, so next time it knows."""
    book = phrases()
    book[re.sub(r"[^a-z0-9 ]", "", text.lower()).strip()] = steps
    with open(LEARNED, "w") as f:
        json.dump(dict(list(book.items())[-200:]), f, indent=1)


def wants(text):
    """A goal in his own words. Returns (steps, how close it is to something it knows)."""
    t = re.sub(r"[^a-z0-9 ]", " ", text.lower().replace("'", ""))
    t = re.sub(r"\b(and )?(see )?(whats|what is) up\b", " ", t)
    if re.search(r"\b(dont|do not|never|unless|until|without|except|open|close|shut)\b", t):
        return None, 0.0
    known = phrases()
    if t.strip() in known:
        return known[t.strip()], 1.0
    t = re.sub(r"\b(please|can you|could you|would you|will you|i want you to|i need you to|i want to|i wanna|you to|lets|hey|okay|ok|drone|bert|now|just|for me|go ahead and)\b", " ", t)
    land = [END] if re.search(r"\bland\b|\bcome down\b", t) else []
    photo = [PIC] if re.search(r"\b(picture|photo|pic|snapshot)\b", t) else []
    bare = re.sub(r"\b(and|then|land|come down|take|get|snap|a|picture|photo|pic|snapshot|of|it)\b", " ", t)
    room = next((r for w, r in sorted(ROOM_WORDS.items(), key=lambda x: -len(x[0])) if re.search(rf"\b{w}\b", t)), None)
    if room:
        thing_there = thing(re.sub(r"\b(living|bed|bath|tv) ?room\b|\bmy room\b", " ", t))
        return [ROOM(room)] + ([{"do": "tell"}, END] if not photo and re.search(r"\b(whats|what|check|look|show|see|going on)\b", t) and not thing_there else []) + ([SEEK(thing_there)] if thing_there and thing_there != "person" else []) + photo + (land or ([END] if photo else [])), 0.9
    near = max(((close(bare, e), steps) for steps, examples in WANTS for e in examples), key=lambda x: x[0])
    seen = thing(bare)
    looking = re.search(r"\b(find|where|wheres|look for|search|locate|check on|check if|see if|have you seen|lost)\b", t)
    if seen and seen != "person" and looking and near[0] < 0.8:
        return [SEEK(seen)] + (photo or [PIC]) + [END], 0.9
    if seen and seen != "person" and near[0] < 0.55:                             # it names something it can look for, so ask
        return [SEEK(seen), PIC, END], 0.6
    steps = list(near[1])
    if photo and PIC not in steps:
        steps = [s for s in steps if s != END] + photo + [END]
    if land and steps[-1] != END:
        steps.append(END)
    return steps, near[0]


STARTS = re.compile(r"(?<!^)(?<=\s)(?=\S)(take ?off\b|lift ?off\b|hover\b|hold still\b|hold (it|there|on)\b|wait\b|pause\b|turn (around|left|right|all|back|toward|towards|to|\d+)\b|spin\b|do a (180|360|spin|u ?turn)\b|"
                    r"(come|go|fly|head) (back|home)\b|return\b|(go|fly|move) (through|thru|forwards?|backwards?|left|right|up|down|straight|out|into)\b|land\b|look (around|left|right)\b|"
                    r"take (a|another) (picture|photo|pic)\b|follow (me|the|my)\b|face the\b|scan\b)")


def rules(text, places=()):
    """Returns a list of steps, or None when it isn't sure. It never guesses at half an order."""
    t = " " + re.sub(r"[!?]|\b(and )?(see )?what'?s up\b", " ", text.lower()) + " "
    if re.search(r"\b(don'?t|do not|never|unless|if|until|without|except)\b", t):
        return None
    t = re.sub(r"\b(please|can you|could you|i want you to|i need you to|hey|okay|ok|now|just|go ahead and|bert|drone|the drone|yourself)\b", " ", t)
    t = STARTS.sub(lambda m: " , " + m[0], t)           # "hover turn around and land" is three orders
    steps = []
    for part in re.split(r",|;|\.(?!\d)|\bthen\b|\band then\b|\bafter that\b|\band\b", t):
        p = re.sub(r"\s+", " ", part).strip()
        if not p or p in ("the", "it", "to", "go", "fly", "slowly", "in place", "back", "for", "around"):
            continue
        side = "left" if re.search(r"\bleft\b", p) else "right" if re.search(r"\bright\b", p) else None
        place = next((n for n in sorted(places, key=len, reverse=True) if n.lower() in p), None)
        seen = thing(p)
        if not seen and not place and steps and re.search(r"\b(it|there|them|him|her)\b", p):      # "find the couch and land next to it"
            seen = next((s["name"] for s in reversed(steps) if s["do"] in ("find", "goto")), None)
        if re.fullmatch(r"(where are you|where am i|where is it|do you know where you are)", p):
            steps.append({"do": "where"})
        elif re.search(r"\b(come|go|fly|head|turn) (back|home)\b|\breturn\b|\bback (the way|to (where|the start|start))|\bto (the |your )?start", p) and not re.search(r"\d+ ?(ft|feet|foot)|\bmiddle\b", p) and not place and not seen:
            steps.append({"do": "back"})
        elif re.search(r"\b(middle|center) of (the |my |this )?room\b", p):
            steps.append({"do": "middle"})
        elif re.search(r"\b(turn|face|look|point|aim|rotate)\b.*\b(to|toward|towards|at|face|facing)\b.*\bdoor", p) or re.search(r"\bface\b.*\bdoor", p):
            steps.append({"do": "face", "name": "door"})
        elif seen and re.search(r"\b(face|point at|aim at|turn (to|toward|towards)|look (toward|towards|at))\b", p):
            steps.append({"do": "face", "name": seen})
        elif re.search(r"\b(take ?off|lift ?off|launch)\b", p):
            steps.append({"do": "takeoff"})
        elif re.search(r"\bdoor(way|s|ways)?\b|\b(out of|leave|exit) (the |this |my )?room\b", p) and not re.search(r"\b(open|close|shut|lock)\b", p):
            stop = re.search(r"\b(find|look for|to the|up to|in front of|at the|where)\b", p) and not re.search(r"\b(through|thru|out|leave|exit|into|past)\b", p)
            steps.append({"do": "door", "side": side, "through": not stop})
        elif re.search(r"\b(follow|chase|track|stay with|keep up with|come with)\b", p):
            steps.append({"do": "follow", "name": "dog" if seen in ("dog", "cat") or any(n in p.split() for n in PETS) else "person"})
        elif re.search(r"\b(land|touch ?down|come down|set down)\b", p):
            if place or seen:                                   # "land by the couch"
                steps.append({"do": "place", "name": place} if place else {"do": "goto", "name": seen})
            steps.append({"do": "land"})
        elif re.search(r"\b(photo|picture|pic|snapshot)\b", p):
            if place or seen:
                steps.append({"do": "place", "name": place} if place else {"do": "find", "name": seen})
            steps.append({"do": "photo"})
        elif re.search(r"\b(all the way around|full circle|360|look around|scan)\b", p):
            steps.append({"do": "scan"})
        elif re.search(r"\bturn around\b|\bspin around\b|\bface the other way\b|\b(do a |turn |a )?(180|one eighty|u ?turn)\b", p):
            steps.append({"do": "turn", "degrees": 180})
        elif side and re.search(r"\b(turn|rotate|spin|face|look|yaw)\b", p):
            degrees = number(p, r"degrees?|deg|°") or (30 if re.search(r"\b(little|bit|slightly)\b", p) else 90)
            steps.append({"do": "turn", "degrees": degrees * (1 if side == "right" else -1)})
        elif place and re.search(r"\b(go|fly|head|find|get|move)\b", p):
            steps.append({"do": "place", "name": place})
        elif seen and re.search(r"\b(go|fly|head|move|get|come)\b", p):
            steps.append({"do": "goto", "name": seen})
        elif seen and re.search(r"\b(find|look for|look at|where|see|search)\b", p):
            steps.append({"do": "find", "name": seen})
        elif re.search(r"\b(up|higher|climb|rise)\b", p) or re.search(r"\b(lower|down|descend)\b", p):
            steps.append({"do": "up" if re.search(r"\b(up|higher|climb|rise)\b", p) else "down"})
        elif re.search(r"\b(wait|hover|hold|stay|pause)\b", p):
            steps.append({"do": "wait", "seconds": number(p, r"seconds?|secs?|s") or 4})
        elif side or re.search(r"\b(forwards?|ahead|straight|backwards?|back)\b", p):
            way = side or ("back" if re.search(r"\bback", p) else "forward")
            feet = number(p, r"feet|foot|ft") or (1 if re.search(r"\b(little|bit)\b", p) else 3)
            steps.append({"do": "move", "way": way, "feet": feet})
        else:
            return None
    return steps or None


def model(text, places):
    names = [m["name"] for m in sorted(drone_bot.ollama("/api/tags", timeout=3)["models"], key=lambda m: ("qwen" not in m["name"], m.get("size", 0)))
             if "embed" not in m["name"]]
    if not names:
        raise OSError("no models")
    shape = {"type": "object", "required": ["say", "steps"], "properties": {"say": {"type": "string"}, "steps": {"type": "array", "items": {
        "type": "object", "required": ["do"], "properties": {"do": {"type": "string", "enum": list(KINDS)}, "side": {"type": "string", "enum": ["left", "right"]},
        "through": {"type": "boolean"}, "degrees": {"type": "number"}, "way": {"type": "string", "enum": ["forward", "back", "left", "right"]},
        "feet": {"type": "number"}, "rooms": {"type": "number"}, "seconds": {"type": "number"}, "name": {"type": "string"}}}}}}
    answer = drone_bot.ollama("/api/chat", {"model": names[0], "stream": False, "format": shape, "keep_alive": "30m",
        "options": {"temperature": 0, "num_ctx": 2048, "num_predict": 300}, "messages": [{"role": "system", "content":
        "You plan flights for a small indoor drone with a forward camera. Reply in JSON: 'steps' in order, and 'say', one short sentence. "
        "Steps: takeoff; land; wait (seconds); turn (degrees, right is positive); move (way, feet); up; down; photo; scan (look all around); "
        "explore (rooms: go room to room looking); room (find a room: kitchen, bathroom, bedroom, living room); seek (search this room, then the next ones, for name); back (out the way it came in); tell (look around and say what's here); "
        "door (find an open doorway and fly through it, or stop in front with through=false); find (turn until it sees name); goto (fly to name); follow (keep following a person or dog); place (fly to a saved place). "
        f"Names for find and goto: {', '.join(THINGS)}. Saved places: {', '.join(places) or 'none'}. "
        "It cannot open doors, carry things or go outside. If the request is unclear, impossible or unsafe, return no steps and say why."},
        {"role": "user", "content": text}]}, timeout=40)
    d = json.loads(re.sub(r"<think>.*?</think>", "", answer["message"]["content"], flags=re.S))
    return d.get("steps") or [], str(d.get("say", ""))[:200]


def clean(steps, places=()):
    """Only known steps, inside sensible limits."""
    out, known = [], {p.lower(): p for p in places}
    limit = lambda v, low, high: max(low, min(high, float(v)))
    for s in steps[:MOST + 1]:
        do = s.get("do") if isinstance(s, dict) else None
        if do not in KINDS:
            raise ValueError(f"I don't know how to do: {do}")
        if do == "turn":
            out.append({"do": do, "degrees": round(limit(s.get("degrees") or 90, -360, 360))})
        elif do == "move":
            out.append({"do": do, "way": s.get("way") if s.get("way") in ("forward", "back", "left", "right") else "forward", "feet": limit(s.get("feet") or 3, 0.5, 15)})
        elif do == "wait":
            out.append({"do": do, "seconds": limit(s.get("seconds") or 4, 1, 30)})
        elif do == "door":
            out.append({"do": do, "side": s.get("side") if s.get("side") in ("left", "right") else None, "through": s.get("through") is not False})
        elif do == "explore":
            out.append({"do": do, "rooms": round(limit(s.get("rooms") or 3, 1, 5))})
        elif do == "room":
            if ROOM_WORDS.get(str(s.get("name", "")).lower(), s.get("name")) not in ROOMS:
                raise ValueError(f"I can tell these rooms apart: {', '.join(ROOMS)}. Or save it under Places and I'll go by sight.")
            out.append({"do": do, "name": ROOM_WORDS.get(str(s["name"]).lower(), s["name"])})
        elif do == "face" and s.get("name") == "door":
            out.append({"do": do, "name": "door"})
        elif do in ("find", "goto", "seek", "face"):
            name = thing(str(s.get("name", "")).lower())
            if not name:
                raise ValueError(f"I can't recognize that. I can look for: {', '.join(THINGS)}.")
            out.append({"do": do, "name": name})
        elif do == "follow":
            out.append({"do": do, "name": "dog" if s.get("name") == "dog" else "person"})
        elif do == "place":
            name = known.get(str(s.get("name", "")).lower())
            if not name:
                raise ValueError("I don't know that place. Save it under Places on the regular dashboard first.")
            out.append({"do": do, "name": name})
        else:
            out.append({"do": do})
    if len(steps) > MOST:
        raise ValueError("That's too much for one battery. Give me fewer steps.")
    if any(s["do"] == "land" for s in out[:-1]):                # nothing sensible can follow a landing
        out = out[:next(i for i, s in enumerate(out) if s["do"] == "land") + 1]
    return out


def words(s):
    do = s["do"]
    if do == "turn":
        return "Turn around" if abs(s["degrees"]) == 180 else f"Turn {'right' if s['degrees'] > 0 else 'left'} about {abs(s['degrees'])}°"
    if do == "move":
        return f"Move {s['way']} about {s['feet']:g} feet"
    if do == "explore":
        return f"Explore up to {s['rooms']} rooms" if s["rooms"] > 1 else "Look around this room"
    if do == "room":
        return f"Find the {s['name']}"
    if do == "face":
        return f"Turn to face {'the door' if s['name'] == 'door' else 'you' if s['name'] == 'person' else 'the ' + s['name']}"
    if do == "seek":
        return f"Search for {'someone' if s['name'] == 'person' else 'the ' + s['name']}, room by room"
    if do == "door":
        return ("Go through the" if s["through"] else "Fly up to the") + (f" {s['side']}" if s["side"] else "") + " open doorway"
    return {"takeoff": "Take off", "land": "Land", "photo": "Take a picture", "scan": "Look all the way around", "back": "Come back to where it started", "where": "Tell you where it is", "middle": "Go to the middle of the room", "tell": "Look around and tell you what's here", "up": "Go up a little", "down": "Come down a little",
            "wait": f"Hold still for {s.get('seconds', 0):g} seconds", "follow": "Follow you" if s.get("name") == "person" else "Follow the dog", "find": f"Find the {s.get('name')}", "goto": f"Fly to the {s.get('name')}",
            "place": f"Fly to {s.get('name')}"}[do]


def plan(text, flying, places=()):
    """Returns (steps, who planned it, something to say)."""
    for wrong, right in (("arr?o?u?nd|aroud|aroun", "around"), ("turnaround", "turn around"), ("throu?|thru|throught|threw|thorugh", "through"), ("lan|alnd|landd", "land"), ("hoover|hovver|hovr", "hover"), ("foward|forwrd|foreward", "forward"), ("dorr|doorr|dor", "door")):
        text = re.sub(rf"\b(?:{wrong})\b", right, text, flags=re.I)
    if re.search(r"\b(outside|outdoors|out the window|the yard|backyard|the street)\b", text.lower()):
        raise ValueError("I stay inside. Wind would carry me off, and I can't feel it.")
    goal, sure = wants(text)
    steps, who, say = rules(text, places), "rules", ""
    exact = steps and len(steps) > 1 or steps and steps[0]["do"] in ("follow", "turn", "move", "place", "land", "takeoff", "wait", "door", "photo")
    if goal and (sure > 0.75 and not (exact and sure < 0.99) or steps is None and sure > 0.55):
        steps = goal
        if sure < 0.75:                                     # close, but check with him first
            who, say = "a guess", "I think this is what you want. Press Go if I got it."
    if steps is None:
        try:
            steps, say = model(text, places)
            who = "your Ollama model"
        except (OSError, ValueError, KeyError, TypeError):
            raise ValueError("I didn't get that one. Say it another way? I can explore, find rooms, people, the dog or furniture, go through doors, follow, take pictures and land.")
        if not steps:
            raise ValueError(say or "I can't turn that into a safe flight.")
    steps = clean(steps, places)
    if not steps:
        raise ValueError("I can't turn that into a flight.")
    if flying:
        steps = [s for s in steps if s["do"] != "takeoff"]
    elif steps[0]["do"] == "land":
        raise ValueError("It's already on the ground.")
    elif steps[0]["do"] != "takeoff":
        steps.insert(0, {"do": "takeoff"})
    if not steps:
        raise ValueError("It's already flying.")
    if any(s.get("name") == "stairs" for s in steps):
        say = "I can find the stairs and stop there, but I can't fly up or down them. I have no way to feel how high I am."
    return steps, who, say
