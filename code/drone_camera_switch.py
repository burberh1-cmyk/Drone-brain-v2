"""Sends the camera switch from the drone's own app (42 79) and tries every way of getting the picture going again.
Nothing here touches the motors."""
import json
import socket
import time

import cv2
import numpy as np

from drone_camera_test import KNOWN_IP, MODE_PORT, small
from drone_files import home, setting

START, STOP, TURN, SWITCH = b"\x42\x76", b"\x42\x77", b"\x42\x78", b"\x42\x79"


class Ear:
    def __init__(self, stamp):
        self.stamp, self.log, self.views, self.n = stamp, [], [], 0
        self.fresh()

    def fresh(self):
        """A new connection, like closing and opening the app."""
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("", 0))
        self.sock.settimeout(0.05)

    def send(self, data):
        try:
            self.sock.sendto(data, (KNOWN_IP, MODE_PORT))
        except OSError:
            pass

    def step(self, name, sends, seconds=6, nudge=False):
        """Do something, then see what comes back. nudge: ask for video again every second."""
        self.sock.setblocking(False)
        try:
            while True:
                self.sock.recv(4096)                       # old packets out of the way first
        except OSError:
            pass
        self.sock.settimeout(0.05)
        for data in sends:
            self.send(data)
            time.sleep(0.4)
        began = nudged = time.time()
        kinds, bits, frame, pics, bad = {}, [], None, [], 0
        while time.time() - began < seconds:
            if nudge and time.time() - nudged > 1 and not pics:
                nudged = time.time()
                self.send(START)
            try:
                p, who = self.sock.recvfrom(4096)
            except OSError:
                continue
            key = f"{who[1]} {len(p) if len(p) < 200 else 'big'} " + (p.hex(" ") if len(p) < 24 else p[2:8].hex(" "))
            if key in kinds or len(kinds) < 40:
                kinds[key] = kinds.get(key, 0) + 1
            if len(p) < 200 and not p[1]:
                continue
            if p[0] != frame:
                frame, bits = p[0], []
            bits.append(p[8:])
            if p[1]:
                whole, bits = b"".join(bits), []
                pic = cv2.imdecode(np.frombuffer(whole, np.uint8), cv2.IMREAD_COLOR) if whole[:2] == b"\xff\xd8" else None
                if pic is None:
                    bad += 1
                elif time.time() - began > 1.2 or not pics:
                    pics.append(pic)
        self.n += 1
        if pics:
            cv2.imwrite(f"photos/switch_{self.stamp}_{self.n}.jpg", pics[-1])
            self.views.append((self.n, np.mean([small(p) for p in pics[-10:]], axis=0)))
        self.log.append({"n": self.n, "did": name, "pictures": len(pics), "broken": bad, "size": list(pics[-1].shape[:2]) if pics else None, "packets": kinds})
        print(f"  {self.n:2d}. {name}: {f'{len(pics)} pictures' if pics else 'no picture'}")
        return len(pics)


def back(ear):
    """Get the video going again, whatever it takes."""
    if ear.step("start the video", [START], 4, True):
        return True
    ear.fresh()
    return bool(ear.step("stop and start, new connection", [STOP, START], 5, True))


def main():
    home()
    print("BOTTOM CAMERA TEST 3\n\nClose the dashboard, join the drone's Wi-Fi, and turn the lights on.")
    input("Turn the drone off and on. Prop it on the edge of a table so its belly hangs over the floor.\nThen don't touch it. This takes about 2 minutes. Press Enter. ")
    stamp = time.strftime("%Y%m%d_%H%M%S")
    ear = Ear(stamp)
    try:
        if not ear.step("normal video", [START], 4, True):
            return print("No video from the drone. Check the Wi-Fi, turn the drone off and on, and try again.")
        ear.step("switch, then just wait", [SWITCH], 9)
        ear.step("ask for video", [START], 6, True)
        if not back(ear):
            ear.step("switch again, then ask", [SWITCH, START], 8, True)
        ear.step("switch and ask right away", [SWITCH, START], 8, True)
        back(ear)
        ear.step("stop, switch, start", [STOP, SWITCH, START], 8, True)
        back(ear)
        ear.step("switch twice", [SWITCH, SWITCH], 8, True)
        back(ear)
        ear.step("turn the picture around", [TURN], 5, True)
        ear.step("turn it back", [TURN], 5, True)
        ear.send(STOP)
    finally:
        base = ear.views[0][1] if ear.views else 0
        differ = {n: round(float(np.abs(v - base).mean()), 1) for n, v in ear.views}
        with open(setting("camera_switch.json"), "w", encoding="utf-8") as f:
            json.dump({"time": stamp, "steps": ear.log, "different_from_first": differ}, f, indent=1)
    print("\nSaved. Go back to your normal Wi-Fi and tell Claude the camera test is done.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
    except Exception as e:
        print("Problem:", e)
