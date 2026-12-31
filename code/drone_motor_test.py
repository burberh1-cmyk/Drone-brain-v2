"""Motor test. PROPELLERS OFF. Proves the laptop can start AND stop the motors.

Double-click RUN MOTOR TEST. The dashboard stays locked until this passes.
"""
import json
import os
import sys
import threading
import time

from drone_files import home
from drone_check import KNOWN_IP
from drone_fly import TEST_FILE, Flight
from drone_view import Video

try:
    import msvcrt
except ImportError:
    msvcrt = None

WAYS = [{"sum_all": True, "same_port": False, "unlock_first": False},
        {"sum_all": True, "same_port": True, "unlock_first": False},
        {"sum_all": True, "same_port": True, "unlock_first": True},
        {"sum_all": False, "same_port": True, "unlock_first": True}]


def key_pressed():
    if msvcrt and msvcrt.kbhit():
        msvcrt.getch()
        return True
    return False


def yes(question):
    while True:
        a = input(question + " (y/n): ").strip().lower()
        if a in ("y", "yes", "n", "no"):
            return a[0] == "y"


def spin(flight, silent=0):
    """Start the motors, then always cut them. Any key cuts them early."""
    while key_pressed():
        pass
    try:
        flight.bench()
        end = time.time() + (3 if flight.way["unlock_first"] else 2)
        while time.time() < end and not key_pressed():
            time.sleep(0.02)
        if silent:
            flight.silent = True
            print("  Laptop is now SILENT. Watch the motors...")
            end = time.time() + silent
            while time.time() < end and not key_pressed():
                time.sleep(0.02)
            print("  Silence over.")
    finally:
        flight.cut("test stop")
        print("  STOP sent.")
    time.sleep(2.2)


def main(host=KNOWN_IP):
    home()
    result = {"passed": False}
    print("MOTOR TEST\n\nThis spins the motors. ALL FOUR PROPELLERS MUST BE OFF.")
    print("Lay the drone flat. Keep fingers, hair and cables away from it.")
    if input("\nType OFF if all four propellers are off: ").strip().upper() != "OFF":
        print("Stopped. Nothing was sent.")
        return 1
    video = Video(host)
    threading.Thread(target=video.run, daemon=True).start()
    print("Looking for the drone...")
    end = time.time() + 12
    while video.age() > 1 and time.time() < end:
        time.sleep(0.1)
    if video.age() > 1:
        print("No video from the drone. Connect to WIFI_8K__..., close any other drone window, and try again.")
        return 1
    flight = Flight(video)
    flight.start()
    print("Connected.\n\nPress ANY KEY while the motors spin to stop them early.")

    print("I'll try up to 4 ways of starting them. We stop at the first one that works.")
    for number, way in enumerate(WAYS, 1):
        flight.way = dict(way)
        input(f"\nTry {number} of {len(WAYS)}: about 2 seconds. It may be loud. Press Enter to begin.")
        spin(flight)
        if yes("Did the motors spin?"):
            result["way"] = way
            break
    result["tried"] = number
    if "way" in result:
        result["stop_works"] = yes("Did they stop right when it said STOP sent?")
        input("\nLast test: what happens if the laptop dies? The motors start, then I go silent"
              " for 5 seconds.\nPress Enter to begin.")
        spin(flight, silent=5)
        result["stops_when_silent"] = yes("Did the motors stop by themselves BEFORE it said Silence over?")
        result["passed"] = result["stop_works"] and result["stops_when_silent"]
        if result["stop_works"] and not result["stops_when_silent"]:
            print("\nThis drone keeps its motors on after the laptop goes silent. It could fly away if the laptop"
                  "\nor Wi-Fi quits, so the dashboard stays locked.")
    if not result["passed"] and yes("\nAre the motors still spinning now?"):
        flight.cut("still spinning")
        print("STOP sent again. If they keep going, hold the drone's power button to turn it off.")
        time.sleep(2)
    with open(TEST_FILE, "w") as f:
        json.dump(result, f, indent=1)
    print("\nPASSED. The dashboard is unlocked." if result["passed"] else
          "\nNOT PASSED. The dashboard stays locked. Your answers are in settings/motor_test.json.")
    print("Saved motor_test.json. You can go back to your normal Wi-Fi.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
