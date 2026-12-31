# Drone-brain-v2

AI software that flies a $20 camera drone from a laptop. It takes plain-English orders, corrects its own drift using the camera, detects crashes, and learns from every flight.

> **UNTESTED BETA. Use at your own risk.** The newest steering and safety fixes have passed tests on a computer but have not been flown on a real drone yet. Do the motor test with the propellers off first. Fly indoors over something soft, away from people, pets and anything breakable, and keep a finger on Esc.

It is for E88-style toy drones whose Wi-Fi name starts with `WIFI_8K_`.

## Start

1. On normal Wi-Fi, run `RUN SETUP.bat`. It needs Windows and Python 3.
2. **Take the propellers off**, join the drone's Wi-Fi and run `RUN MOTOR TEST.bat`. Takeoff stays locked until the motors stop on command and also stop when the laptop goes silent.
3. Run `RUN DASHBOARD.bat`. Space lands, Esc cuts the motors.
4. Put the propellers back on, and do the wiggle test (under Setup) in a bright room. Until then there is no camera drift correction, only the steady trim.

Only one kind of drone has been tested: "Drone Pro", at address 192.168.4.153. If `python code/drone_check.py` finds yours somewhere else, set `DRONE_IP` to that address first.

## What a new copy knows

Nothing about you or your house. Drift correction starts with numbers measured on one real drone, then adjusts to yours. The learning model starts blank.

To teach it your pet's name, make `settings/names.json` like this: `{"rex": "dog"}`

## Not in this repo

The AI's sight needs three model files in `code`. Without them you can still fly by hand and use the basic skills.

- `agent_depth.onnx`: Depth Anything V2 small
- `agent_people.onnx`: YOLO11 (AGPL-3.0), 416 x 416
- `agent_things.onnx`: YOLO-World (AGPL-3.0), 480 x 480, with the word list in `agent_see.py`

## Known problems

- The drone does not report its battery level. The dashboard only counts minutes flown.
- In simulated flights with a much stronger drone, flying through a door and back crashed more often with the new steering than the old.
- Knowing its exact spot in a room needs a `settings/room.npz` file, and the tool that builds one is not included.
- On a drone that answers sideways pushes in reverse, the Left and Right buttons may be swapped.

## Tests

`python -m unittest discover tests` and `python tests/pretend_drone.py` need no drone.

## Where things are

- `code`: the programs, and `DEBUG_NOTES.md`
- `ROADMAP.md`: the build plan
- `CLAUDE.md`, `CONTEXT.md` and `icm`: a map for AI assistants working on the code

## License

AGPL-3.0, see `LICENSE`. The model files are not included and have their own licenses.
