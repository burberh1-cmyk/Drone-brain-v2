# code: what each file does

Open only the row you need. Every program calls `drone_files.home()` first, so paths are relative to the project folder.

## Flying (a mistake here can crash the drone)

| File | Job |
|---|---|
| `drone_fly.py` | The 25-times-a-second control loop, every safety limit, crash detection, landing. All orders end up here |
| `drone_run.py` | Drift assist: `Axis` and `Steering`. Also the wiggle test and hallway run |
| `drone_eyes.py` | Works out sliding from the video. Decides "tumbling", "dropped" and "dark" |
| `drone_skills.py` | Hold still, photo, scan, go to a place |
| `drone_auto.py` | Map this spot, and starting the 3D map maker |
| `agent_job.py` | The AI agent's flying: doorways, searching, following |

## Learning (adjusts the numbers flying uses)

| File | Job | Writes in `settings` |
|---|---|---|
| `drone_tune.py` | After each run: trim, and how hard the drone answers a push | `learned.json`, and through `drone_fly.py` `trim.json`, `steer.json` |
| `agent_crew.py` | Checker, Spotter, Reviewer, Trainer | `reviews.jsonl`, `motion.json` |
| `agent_learn.py` | Foresight (guesses the next slide) and Styles (which way of flying doorways works) | `agent_foresight.json`, `agent_lessons.npz`, `agent_tries.jsonl` |
| `agent_state.py` | The running guess of speed, shove and response | nothing |

Drift assist and the learning model are separate. Drift assist works without any learning, once the wiggle test has made `steer.json`. Learning only fine-tunes it.

## Seeing, talking and the page

| File | Job |
|---|---|
| `drone_view.py` | Receives the video, records flights, base web page |
| `agent_see.py` | Runs the three vision models as a separate program |
| `agent_where.py` | Finds its spot in a room from `settings/room.npz` |
| `drone_places.py` | Remembers saved places |
| `drone_camera.py` | Camera calibration |
| `agent_plan.py`, `agent_styles.json` | Turns words into steps. Starting scores for the doorway styles |
| `drone_bot.py` | The older word rules, and the call to Ollama |
| `agent_dash.py`, `dash_page.html` | The main dashboard and its chat |
| `drone_dash.py` | The older dashboard, and most of the web orders |
| `drone_map.py`, `drone_map_page.html` | The 3D map maker. Needs `pycolmap`, from the `mapper` Python |

## Run by hand

| File | Job |
|---|---|
| `drone_files.py` | Folder names, used by everything |
| `drone_check.py` | Finds the drone's address. Never sends flight orders |
| `drone_motor_test.py` | Propellers off. Unlocks takeoff |
| `drone_camera_test.py`, `drone_camera_switch.py`, `drone_port_scan.py` | Hunting for the bottom camera. Propellers off |
| `DEBUG_NOTES.md` | Every bug so far: what was seen, the cause, the fix. Newest last |
