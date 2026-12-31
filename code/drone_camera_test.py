"""Bottom camera test. Propellers OFF. Finds out if the drone can show its bottom camera,
and whether it can send both videos at once. Double-click RUN CAMERA TEST to use it.

It sends the camera switch command published for a sister E88 drone (06 then 01 or 02)
to the camera ports only. It never sends anything to the flight port. It writes down every
kind of packet the drone sends back, in settings/camera_test.json and photos/.
"""
import json
import os
import socket
import time

import cv2
import numpy as np

from drone_check import KNOWN_IP, MODE_PORT, my_ip
from drone_files import home, setting

HELLO, BYE = b"\x42\x76", b"\x42\x77"
PORTS = (MODE_PORT, 7099)           # ours, and the port the sister drone uses
COMMANDS = {"camera 2": b"\x06\x02", "camera 1": b"\x06\x01"}


class Listener:
    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("", 0))
        self.sock.settimeout(0.05)
        self.other, self.kinds = {}, {}

    def send(self, data, port):
        try:
            self.sock.sendto(data, (KNOWN_IP, port))
        except OSError:
            pass

    def watch(self, seconds):
        """Collect whole pictures for a while. Returns [(time, picture)], and notes everything else."""
        end, said, pics, parts = time.time() + seconds, 0, [], {}
        while time.time() < end:
            if time.time() - said > 1:
                said = time.time()
                if not pics or time.time() - pics[-1][0] > 1:
                    self.send(HELLO, MODE_PORT)
            try:
                p, who = self.sock.recvfrom(4096)
            except (socket.timeout, OSError):
                continue
            if len(p) < 9 or len(p) < 200 and not p[1]:
                key = f"port {who[1]}: {p[:24].hex(' ')}"
                self.other[key] = self.other.get(key, 0) + 1
                continue
            kind = f"port {who[1]}, header ends {p[3:8].hex(' ')}"      # two cameras could differ here
            self.kinds[kind] = self.kinds.get(kind, 0) + 1
            stream = parts.setdefault((who[1], bytes(p[3:8])), {"n": -1, "b": []})
            if p[0] != stream["n"]:
                stream["n"], stream["b"] = p[0], []
            stream["b"].append(p[8:])
            if p[1]:
                whole = b"".join(stream["b"])
                pic = cv2.imdecode(np.frombuffer(whole, np.uint8), cv2.IMREAD_COLOR) if whole[:2] == b"\xff\xd8" else None
                if pic is not None:
                    pics.append((time.time(), pic))
                stream["b"] = []
        return pics


def small(pic):
    return cv2.GaussianBlur(cv2.resize(cv2.cvtColor(pic, cv2.COLOR_BGR2GRAY), (80, 60)), (5, 5), 0).astype(float)


def compare(before, after):
    """How different the view is, against how much it changes by itself. Above 4 means a new view."""
    a, b = [small(p) for _, p in before[-8:]], [small(p) for _, p in after[-8:]]
    own = np.mean([np.abs(x - a[-1]).mean() for x in a[:-1]] or [1]) + 1.5
    return float(np.abs(np.mean(a, 0) - np.mean(b, 0)).mean() / own)


def main():
    home()
    print("BOTTOM CAMERA TEST\n\nTake the PROPELLERS OFF first. This never starts the motors on purpose,")
    print("but the command was published for a sister drone, so be safe.\n")
    if input("Type OFF when the propellers are off: ").strip().lower() != "off":
        return print("Stopped. Nothing was sent.")
    if not my_ip(KNOWN_IP).startswith("192.168.4."):
        return print("Join the drone's Wi-Fi first, and close the dashboard.")
    input("\nProp the drone up so the front and the bottom see different things, like on the edge\n"
          "of a table with the lights on. Don't move it during the test. Then press Enter.")
    ear = Listener()
    ear.send(HELLO, MODE_PORT)
    first = ear.watch(4)
    if len(first) < 10:
        return print("No video from the drone. Close the dashboard, check the Wi-Fi and try again.")
    stamp = time.strftime("%Y%m%d_%H%M%S")
    cv2.imwrite(f"photos/camtest_{stamp}_start.jpg", first[-1][1])
    results, found, latest = [], None, first
    for port in PORTS:
        for name, data in COMMANDS.items():
            print(f"Trying {name} on port {port}...", end=" ", flush=True)
            sent = time.time()
            for _ in range(3):
                ear.send(data, port)
                time.sleep(0.05)
            pics = ear.watch(4)
            if len(pics) < 5:                       # the switch may need the video restarted
                ear.send(BYE, MODE_PORT)
                time.sleep(0.5)
                ear.send(HELLO, MODE_PORT)
                pics = ear.watch(4)
            score = compare(latest, pics) if len(pics) >= 5 else 0.0
            row = {"command": name, "port": port, "pictures": len(pics), "change": round(score, 1),
                   "size": list(pics[-1][1].shape[1::-1]) if pics else None}
            if pics:
                cv2.imwrite(f"photos/camtest_{stamp}_{port}_{name[-1]}.jpg", pics[-1][1])
                if score > 4:
                    for t, p in pics:               # how long the change took
                        if np.abs(small(p) - small(pics[-1][1])).mean() < np.abs(small(p) - small(latest[-1][1])).mean():
                            row["seconds_to_switch"] = round(t - sent, 2)
                            break
                    found = found or {"port": port, "command": data.hex(" ")}
                latest = pics
            print("VIEW CHANGED" if score > 4 else "no change" if pics else "video stopped", f"({score:.1f})")
            results.append(row)
    ear.send(BYE, MODE_PORT)
    time.sleep(0.3)
    ear.send(HELLO, MODE_PORT)
    ear.watch(2)
    out = {"time": stamp, "found": found, "results": results, "video_kinds": ear.kinds, "other_packets": ear.other}
    with open(setting("camera_test.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)
    print("\nVideo types seen:", len(ear.kinds), "(2 at the same time would mean both cameras can run together)")
    print("RESULT:", "The view changed, so there is a second camera we can use!" if found else
          "No second view with these commands.")
    print("Saved. Go back to your normal Wi-Fi and tell Claude the camera test is done.")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("Problem:", e)
