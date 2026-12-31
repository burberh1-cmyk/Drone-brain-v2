"""Runs the whole dashboard against a pretend drone, the way a new user would, in a temporary folder.

  python tests/pretend_drone.py          takes about 20 seconds. Close the real dashboard first
"""
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

import cv2
import numpy as np

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = tempfile.mkdtemp()
shutil.copytree(os.path.join(HERE, "code"), os.path.join(ROOT, "code"), ignore=shutil.ignore_patterns("*.onnx", "__pycache__"))
os.environ["DRONE_IP"] = "127.0.0.1"
sys.path.insert(0, os.path.join(ROOT, "code"))
os.chdir(ROOT)
PAGE, orders, viewer = "http://127.0.0.1:8765", [], [None]


def port(number):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", number))
    return s


def hello(video):
    while True:
        viewer[0] = video.recvfrom(100)[1]


def listen(flying):
    while True:
        orders.append((time.time(), flying.recvfrom(100)[0]))


def film(video):
    noise = np.random.default_rng(1).integers(0, 255, (900, 1300, 3), np.uint8)
    wall = cv2.normalize(cv2.GaussianBlur(noise, (0, 0), 4), None, 20, 235, cv2.NORM_MINMAX)
    n = 0
    while True:
        time.sleep(0.045)
        if not viewer[0]:
            continue
        n += 1
        x, y = 200 + int(6 * np.sin(n / 20)), 150 + int(4 * np.cos(n / 17))
        jpeg = cv2.imencode(".jpg", wall[y:y + 480, x:x + 640], [1, 60])[1].tobytes()
        parts = [jpeg[i:i + 1200] for i in range(0, len(jpeg), 1200)]
        for i, p in enumerate(parts):
            video.sendto(bytes([n % 256, i == len(parts) - 1, len(parts) % 256, 0, 0, 0, 0, 0]) + p, viewer[0])


def ask(path, body=None, headers=None):
    data = None if body is None else json.dumps(body).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(PAGE + path, data, headers or {"X-Drone": "1"}), timeout=5) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        return str(e.code).encode()


def status():
    return json.loads(ask("/agent/status"))


def check(what, ok, seen=""):
    print(("ok    " if ok else "WRONG ") + what + (f"  ({seen})" if seen != "" else ""), flush=True)
    results.append(ok)


results, errors = [], []


def main():
    video, flying = port(8080), port(8090)
    for work, sock in ((hello, video), (film, video), (listen, flying)):
        threading.Thread(target=work, args=(sock,), daemon=True).start()
    threading.excepthook = lambda a: errors.append(repr(a.exc_value))
    import agent_dash
    threading.Thread(target=agent_dash.main, kwargs={"browser": False}, daemon=True).start()
    time.sleep(4)
    check("video arrives", status()["fps"] > 10, status()["fps"])
    check("other websites can't give orders", ask("/cut", {}, {"X": "1"}) == b"403" and ask("/status", None, {"Host": "example.com"}) == b"403")
    check("takeoff is locked before the motor test", b"motor test" in ask("/run", {"steps": [{"do": "takeoff"}]}))
    with open("settings/motor_test.json", "w") as f:
        json.dump({"passed": True}, f)
    check("skills wait for the wiggle test", b"wiggle test" in ask("/skill", {"kind": "hover"}))
    time.sleep(5)
    began = time.time()
    check("takeoff is accepted", ask("/run", {"steps": [{"do": "takeoff"}]}) == b"{}")
    while time.time() - began < 2.5:
        state = status()["state"]
        time.sleep(0.2)
    check("it is flying", state == "flying", state)
    ask("/agent/say", {"text": "please land"})
    time.sleep(0.5)
    check("'please land' lands", status()["state"] == "landing", status()["state"])
    sent = [p for _, p in orders if len(p) == 8]
    check("the drone heard takeoff and land", any(p[5] == 1 for p in sent) and any(p[5] == 2 for p in sent))
    time.sleep(9)
    check("it ends on the ground", status()["state"] == "ground", status()["state"])
    quiet = max(b[0] - a[0] for a, b in zip(orders, orders[1:]))
    check("never quiet for half a second", quiet < 0.5, f"{quiet:.2f} s")
    check("no hidden errors", not errors, "; ".join(errors))
    print("\nALL GOOD" if all(results) else "\nSOMETHING IS WRONG")
    os.chdir(HERE)
    shutil.rmtree(ROOT, True)
    os._exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
