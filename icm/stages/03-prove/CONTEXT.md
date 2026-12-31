# 03 Prove

**Reads:** the change's file and the diff. Not the reasoning behind it, so mistakes stand out.

**Does**

1. `python -m unittest discover tests`. Then run the new test on the old code and see it fail.
2. `python tests/pretend_drone.py`: a new user's first run, takeoff, landing, and no silence longer than half a second.
3. If steering or crash rules changed, replay real recordings from the owner's `flights` folder. Every old crash must still be caught, with no false alarms on good flights.
4. Go through `icm/references/safety.md` line by line.

**Writes:** a "Proved" part with real numbers, and what was not tested.

**Done when:** it all passes. If not, go back to 01, not to a quick patch.
