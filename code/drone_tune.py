"""Learns from every hallway run, on this laptop. No internet needed.

After each run it asks: "how hard did steering have to lean, on average, to stay
put?" That lean is drift, so it moves a little of it into the trim. It also
re-measures how strongly the drone answers forward pushes.
Small steps, hard limits, and it goes back to the best settings if runs get worse.
"""
import json
import os
import time

import numpy as np

from drone_files import setting

FILE = setting("learned.json")
STEP = 0.4              # share of the measured drift to fix per run
MOST = 0.02             # biggest trim change per run
LEAST_TIME = 6.0        # seconds of steady flying for a full lesson
SHORT_TIME = 1.0        # a run that failed early still shows which way it leaned


def load():
    try:
        with open(FILE) as f:
            d = json.load(f)
        if isinstance(d.get("runs"), list):
            return d
    except (OSError, ValueError, AttributeError):
        pass
    return {"runs": [], "best": None}


def measure(rows, crashed=False):
    """rows: [time, side, grow, side_sum, grow_sum, points, right push, forward push]"""
    from drone_run import clear, fit
    if not rows:
        return None
    long = rows[-1][0] - rows[0][0] >= LEAST_TIME + 1.5
    end = rows[-1][0] - ((1.5 if long else 0.4) if crashed else 0)   # a tumble itself teaches nothing
    rows = [r for r in rows if r[0] <= end]
    if len(rows) < 8 or rows[-1][0] - rows[0][0] < SHORT_TIME:
        return None
    full = rows[-1][0] - rows[0][0] >= LEAST_TIME
    a = np.array(rows, float)
    rest = np.abs(a[:, 7]) < 0.25                   # ignore the moments it was travelling
    out = {"full": full, "seconds": round(float(a[-1, 0] - a[0, 0]), 1), "wander": round(float(a[:, 3].std()), 3),
           "lean_right": round(float(a[:, 6].mean()), 4),
           "lean_forward": round(float(a[rest, 7].mean()), 4) if rest.sum() > 20 and full else 0.0}
    grow = fit(a[:, 0], a[:, 2], list(zip(a[:, 0], a[:, 7])))
    out["grow"] = round(grow[0], 3) if full and clear(grow, 5) else None
    return out


def answers(rows, steer):
    """How hard it answers a push, corrected a little by this flight. A calm hover barely pushes, so it
    says almost nothing and barely counts. (A plain fit on hovers once fed itself from 3 up to 52.)"""
    from agent_state import LIMITS, replay
    if steer["side"] <= 0 or steer["grow"] <= 0:            # wired the other way round: leave it to the wiggle test
        return dict(steer)
    a = np.array(rows, float)
    push = np.column_stack([a[:, 0], a[:, 6], a[:, 7], np.zeros(len(a))])
    body, _ = replay(push, np.column_stack([a[:, 0], a[:, 1:3], a[:, 1:3]]), [steer["side"], steer["grow"]])
    new = dict(steer)
    for k, key in enumerate(("side", "grow")):
        new[key] = round(float(np.clip(steer[key] + 0.3 * (body.axes[k].x[2] - steer[key]), *LIMITS[k])), 3)
    return new


def tally(book=None):
    """How often each skill has worked: {skill: [worked, tried]}"""
    out = {}
    for r in (book or load())["runs"]:
        t = out.setdefault(r.get("skill", "hallway run"), [0, 0])
        t[0] += bool(r["finished"])
        t[1] += 1
    return out


def learn(rows, trim, steer, finished, crashed, skill="hallway run", attempt=1, why=""):
    """Returns (new trim, new steer, sentence for the dashboard)."""
    book, seen = load(), measure(rows, crashed or "lost track" in (why or "") or "stuck" in (why or ""))
    run = {"time": time.strftime("%Y-%m-%d %H:%M"), "finished": finished, "crashed": crashed,
           "skill": skill, "attempt": attempt, "why": why,
           "trim": list(trim), "grow_used": steer["grow"], **(seen or {})}
    book["runs"] = (book["runs"] + [run])[-200:]
    new_trim, new_steer, words = list(trim), dict(steer), "Too short to learn from."
    if finished and seen and seen["full"] and (not book["best"] or seen["wander"] < book["best"]["wander"]):
        book["best"] = {"wander": seen["wander"], "trim": list(trim), "steer": dict(steer)}
    # Not finding a room says nothing about steering, so it does not count as bad flying.
    # Neither does brushing a wall or losing the picture.
    bad = [r for r in book["runs"][-3:] if not r["finished"] and
           (r["crashed"] or r.get("why") is None or "slid" in r["why"])]
    if len(bad) == 3 and book["best"] and (book["best"]["trim"] != list(trim) or book["best"]["steer"] != steer):
        new_trim, new_steer = list(book["best"]["trim"]), dict(book["best"]["steer"])
        words = "Three bad runs in a row, so I went back to the best settings."
    elif seen:
        for i, key in enumerate(("lean_right", "lean_forward")):
            change = max(-MOST, min(MOST, STEP * seen[key]))
            new_trim[i] = round(max(-0.2, min(0.2, trim[i] + change)), 3)
        if seen["full"]:
            new_steer = answers(rows, steer)
        words = f"Learned from run {len(book['runs'])}. It wandered {seen['wander'] * 100:.0f}% of the picture." \
            if seen["full"] else "Short run, so it only made a small drift correction."
    part = FILE + ".new"
    with open(part, "w") as f:
        json.dump(book, f, indent=1)
    os.replace(part, FILE)
    return new_trim, new_steer, words
