# Status, Dec 31, 2026

**Has not flown:** everything since Dec 29, which is the new drift steering, the crew, and the Dec 31 safety fixes and learner speedup.

**Next:** stage 04. Motor test with the propellers off, then 10 clean takeoffs, holds and landings. This is floor 1 of `ROADMAP.md`.

## Open problems

| Problem | Where |
|---|---|
| In simulated flights with a much stronger drone, a door and back crashed more often with the new steering (5 of 40, then 10 of 40) | `drone_run.py`, `agent_job.py` |
| No battery level, only minutes flown | the drone doesn't send one |
| New users must find and convert the three vision models themselves | `RUN SETUP.bat`, `README.md` |
| The tool that builds `settings/room.npz` is not in the repo | `agent_where.py` |
| Room distances in the agent are set for one room | constants at the top of `agent_job.py` |
| Left and Right buttons may be swapped on a drone that answers in reverse | `drone_fly.py`, `agent_job.py` |
| Finding its spot in a room takes about 0.4 s | `icm/references/speed.md` |

## Fixed Dec 31

Each has a test in `tests/test_drone.py` unless marked.

- An error in the air left the drone with no orders. Now it lands
- Drift assist and doorway steering pushed the wrong way on drones that answer in reverse
- "Please land" could be refused when sight was down
- The agent hit an error after cutting its own motors
- A full disk stopped the video, and odd AI answers froze the chat
- Missing vision models gave no useful message
- The learner redid every old flight at each start
- No test yet: the motor test needs both stops to pass, Ctrl+C waits for the landing, and the plain video page refuses other websites
