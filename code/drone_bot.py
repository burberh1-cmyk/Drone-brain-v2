"""Turns plain English into drone steps.

Simple orders are handled by rules, instantly. Anything else goes to your own
Ollama model, on this laptop. Either way the result is only a plan: it goes
through the limits in drone_fly.py and waits for you to press Go.
"""
import json
import re
import urllib.request

from drone_fly import MOVES, OTHER, clean

OLLAMA = "http://127.0.0.1:11434"
FEET_TO_SECONDS = 0.4      # a guess until it has learned from real flights
SCAN = [{"do": "record"}] + [{"do": "turn_right", "seconds": 0.4}, {"do": "hold", "seconds": 1.0}] * 12 \
       + [{"do": "stop_recording"}]

PATTERNS = [
    (r"take ?off|launch|lift ?off", "takeoff"), (r"\bland\b|come down and land", "land"),
    (r"stop recording|stop video", "stop_recording"), (r"\brecord\b|start video", "record"),
    (r"\b(photo|picture|pic|snapshot)\b", "photo"),
    (r"(turn|look|spin|rotate|face)\b.*\bleft", "turn_left"),
    (r"(turn|look|spin|rotate|face)\b.*\bright", "turn_right"),
    (r"\b(forwards?|ahead|straight)\b", "forward"), (r"\b(backwards?|back up|back)\b", "back"),
    (r"\bleft\b", "left"), (r"\bright\b", "right"),
    (r"\b(up|higher|climb|rise)\b", "up"), (r"\b(down|lower)\b", "down"),
    (r"\b(hover|hold|wait|stay|pause)\b", "hold")]
WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "a": 1, "an": 1, "half": 0.5}


def skill(text, places):
    """Built-in skills by name. Returns (kind, options), or None if it's something else."""
    t = re.sub(r"\s+", " ", text.lower()).strip(" .!?")
    rest = t
    for p in places:
        rest = rest.replace(p.lower(), "")          # a label may contain a comma
    if re.search(r"\b(don'?t|do not|never|if|unless|until|then)\b|,", rest):
        return None
    n = re.search(r"(\d+) ?(?:s|sec|secs|seconds?)\b", t)
    if re.search(r"\bmap\b", t):
        return "map", {}
    if re.search(r"\bscan\b|\blook (all )?around\b", t):
        return "scan", {}
    if re.search(r"\b(run|fly|do|go)\b.*\bhallway( run)?$", t) and not any(p.lower() in t for p in places):
        return "hallway", {}
    if re.search(r"\b(go|fly|head|navigate|find)\b", t):
        for p in sorted(places, key=len, reverse=True):
            if p.lower() in t or t.split(" to ")[-1].removeprefix("the ").strip() == p.lower():
                return "goto", {"place": p}
        m = re.search(r"\b(?:go|fly|head|navigate) to (?:the |my )?(.+)$", t)
        if m:
            raise ValueError(f"I don't know a place called {m[1]}. Save it under Places first.")
    if re.search(r"^(hover|hold still|stay still|hold)\b", t):
        return "hover", {"seconds": int(n[1]) if n else 8}
    if re.search(r"^take (a |one )?(photo|picture|pic)$", t):
        return "photo", {}
    return None


def how_long(text):
    m = re.search(r"(\d+(?:\.\d+)?|\b(?:one|two|three|four|five|an?|half)\b)\s*(?:a\s+)?"
                  r"(feet|foot|ft|seconds?|secs?|s|degrees?|deg)\b", text)
    if not m:
        return 0.3 if re.search(r"\b(little|bit|slightly|tiny)\b", text) else 0.6
    n = WORDS.get(m[1]) or float(m[1])
    unit = m[2]
    return n * FEET_TO_SECONDS if unit[0] == "f" else n / 90 if unit[0] == "d" else n


def by_rules(text):
    text = text.lower().strip()
    if re.search(r"\b(don'?t|do not|never|without|unless|until|if)\b", text):
        return None
    if re.search(r"\b(map|scan)\b", text):
        return [{"do": "takeoff"}] + SCAN + [{"do": "land"}]
    steps = []
    for part in re.split(r",|;|\.(?!\d)|\bthen\b|\band\b", text):
        part = part.strip()
        if not part:
            continue
        if re.search(r"\b(turn|spin|look) (all the way )?around\b", part):
            steps += [{"do": "turn_right", "seconds": 1.0}] * 2
            continue
        do = next((name for pattern, name in PATTERNS if re.search(pattern, part)), None)
        if not do:
            return None
        steps.append({"do": do, "seconds": how_long(part)} if do in MOVES else {"do": do})
    return steps or None


def ollama(path, body=None, timeout=90):
    data = json.dumps(body).encode() if body else None
    request = urllib.request.Request(OLLAMA + path, data, {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as r:
        return json.load(r)


def by_model(text):
    names = [m["name"] for m in ollama("/api/tags", timeout=3)["models"] if "embed" not in m["name"]]
    if not names:
        raise OSError("no models")
    names.sort(key=lambda n: ("vl" in n, "qwen" not in n))
    kinds = list(MOVES) + list(OTHER)
    shape = {"type": "object", "required": ["steps"], "properties": {"steps": {"type": "array", "items": {
        "type": "object", "required": ["do"], "properties": {
            "do": {"type": "string", "enum": kinds}, "seconds": {"type": "number"}}}}}}
    answer = ollama("/api/chat", {"model": names[0], "stream": False, "format": shape,
                                  "options": {"temperature": 0}, "messages": [
        {"role": "system", "content":
            "You plan moves for a small indoor drone. Reply with JSON steps only. Allowed: "
            + ", ".join(kinds) + ". Moves take seconds from 0.2 to 1.5: about 0.4 per foot, and "
            "1.0 turns about 90 degrees. The drone cannot see obstacles or know where rooms are. "
            "If the request is unclear, impossible or unsafe, return an empty list of steps."},
        {"role": "user", "content": text}]})
    return json.loads(answer["message"]["content"])["steps"]


def plan(text, flying):
    """Returns (steps, who planned it). Raises ValueError with a message to show."""
    steps, who = by_rules(text), "rules"
    if steps is None:
        try:
            steps, who = by_model(text), "your Ollama model"
        except (OSError, ValueError, KeyError, TypeError):
            raise ValueError("I didn't get that. Try: take off, turn left, forward 2 feet, take a photo, land. "
                             "(Start Ollama for looser wording.)")
        if not steps:
            raise ValueError("I can't turn that into safe moves. Try simpler steps.")
    steps = clean(steps)
    if flying:
        steps = [s for s in steps if s["do"] != "takeoff"]
    elif any(s["do"] in MOVES for s in steps) and steps[0]["do"] != "takeoff":
        steps = [{"do": "takeoff"}] + [s for s in steps if s["do"] != "takeoff"]
    if not steps:
        raise ValueError("It's already flying.")
    return steps, who
