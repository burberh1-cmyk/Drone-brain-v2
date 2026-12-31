"""Full scan of your own drone, to find the bottom camera. Propellers OFF.
Double-click RUN PORT SCAN.

1  Tries every TCP port (1 to 65535) and says hello to each one that opens.
2  Tries every UDP port and writes down who answers, who is closed and who stays quiet.
3  Sends the published "bottom camera" command (06 02) to every UDP port and watches the picture.
4  Lets you press the buttons on the drone's own remote while it watches the picture.
Everything goes in settings/port_scan.json, and any new view is saved in photos/.
"""
import json
import select
import socket
import time

import cv2

from drone_camera_test import BYE, HELLO, Listener, compare
from drone_check import KNOWN_IP, MODE_PORT, my_ip
from drone_files import home, setting

FLIGHT = 8090
LEVEL = bytes([0x66, 128, 128, 128, 128, 0, 0, 0x99])       # sticks centered, no command
BOTTOM, FRONT = b"\x06\x02", b"\x06\x01"
LIKELY = [FLIGHT, MODE_PORT, 7099, 8800, 50000, 40000, 7070, 8888, 9999, 6666]
KNOWN = {FLIGHT: "flying commands", MODE_PORT: "video, and the app on/off switch"}
BATCH, LAST = 200, 65535


def bar(done, text):
    print(f"\r  {done * 100 // LAST:3d}%  {text}        ", end="", flush=True)


def tcp_batch(host, ports, wait):
    """Which of these TCP ports accept a connection."""
    socks = {}
    for p in ports:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setblocking(False)
        s.connect_ex((host, p))
        socks[s] = p
    found, end = [], time.time() + wait
    while socks and time.time() < end:
        _, ready, bad = select.select([], list(socks), list(socks), max(0.0, end - time.time()))
        if not ready and not bad:
            break
        for s in set(ready) | set(bad):
            p = socks.pop(s)
            if s in ready and s.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR) == 0:
                found.append(p)
            s.close()
    for s in socks:
        s.close()
    return found


def hello(host, port):
    """What an open TCP port says, first by itself, then to a web and a video greeting."""
    said = {}
    for name, data in (("by itself", b""), ("web page", b"GET / HTTP/1.0\r\n\r\n"), ("video", f"OPTIONS rtsp://{host}:{port}/ RTSP/1.0\r\nCSeq: 1\r\n\r\n".encode())):
        try:
            with socket.create_connection((host, port), 1.5) as s:
                s.settimeout(1.2)
                if data:
                    s.sendall(data)
                back = s.recv(600)
                if back:
                    said[name] = back.decode("latin1") if back[:4].isascii() else back[:80].hex(" ")
        except OSError:
            pass
    return said


def udp_batch(host, ports, wait):
    """(answers, closed): a closed port gets a 'nobody here' note back from the drone."""
    socks, answers, closed = {}, {}, set()
    for p in ports:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setblocking(False)
        try:
            s.connect((host, p))
            s.send(LEVEL if p == FLIGHT else b"\x00")
        except OSError:
            closed.add(p)
        socks[s] = p
    end = time.time() + wait
    while time.time() < end:
        ready, _, _ = select.select(list(socks), [], [], max(0.0, end - time.time()))
        for s in ready:
            p = socks[s]
            try:
                data = s.recv(2048)
                answers.setdefault(p, data[:40].hex(" "))
            except OSError:
                closed.add(p)
                socks.pop(s)
                s.close()
        if not ready or not socks:
            break
    for s in socks:
        s.close()
    return answers, closed - set(answers)


def ranges(ports):
    """[1,2,3,7] -> '1-3, 7'"""
    out, ports = [], sorted(ports)
    for p in ports:
        if out and p == out[-1][1] + 1:
            out[-1][1] = p
        else:
            out.append([p, p])
    return ", ".join(f"{a}-{b}" if a != b else str(a) for a, b in out)


class Watch:
    """The live picture, and whether it has turned into a different view."""

    def __init__(self):
        self.ear, self.stamp, self.saved = Listener(), time.strftime("%Y%m%d_%H%M%S"), 0
        self.ear.send(HELLO, MODE_PORT)
        self.now = self.ear.watch(4)

    def catch_up(self):
        """Throw away the pictures that piled up while it was busy sending."""
        self.ear.sock.setblocking(False)
        try:
            while True:
                self.ear.sock.recv(4096)
        except OSError:
            pass
        self.ear.sock.settimeout(0.05)

    def changed(self, seconds, why):
        self.catch_up()
        pics = self.ear.watch(seconds)
        if len(pics) < 4:                                  # it may have stopped the video to switch
            self.ear.send(BYE, MODE_PORT)
            time.sleep(0.4)
            self.ear.send(HELLO, MODE_PORT)
            pics = self.ear.watch(3)
        if len(pics) < 4 or len(self.now) < 4:
            return 0.0
        score = compare(self.now, pics)
        if score > 4:
            self.saved += 1
            cv2.imwrite(f"photos/scan_{self.stamp}_{self.saved}_{why}.jpg", pics[-1][1])
            self.now = pics
        return score

    def look(self, seconds=1.0):
        """Pictures from now on, not the ones already on their way."""
        time.sleep(0.4)
        self.catch_up()
        pics = self.ear.watch(seconds)
        if len(pics) < 4:
            self.ear.send(BYE, MODE_PORT)
            time.sleep(0.4)
            self.ear.send(HELLO, MODE_PORT)
            pics = self.ear.watch(3)
        return pics

    def turns_it(self, ports, everyone, front):
        """Back to the front view first, checked, then: do these ports turn it to the other one?"""
        for _ in range(3):
            for _ in range(2):
                self.spray(everyone, FRONT)
            pics = self.look()
            if len(pics) >= 4 and compare(front, pics) <= 2:
                break
        for _ in range(3):
            self.spray(ports, BOTTOM)
        pics = self.look()
        self.now = pics if len(pics) >= 4 else self.now
        return len(pics) >= 4 and compare(front, pics) > 2

    def spray(self, ports, data):
        for i, p in enumerate(ports):
            self.ear.send(data, p)
            if i % 25 == 24:
                time.sleep(0.012)                          # too fast and the drone drops them


def hunt(watch):
    """The command to every port. If the view changes, narrow it down to the one port that did it."""
    order = LIKELY + [p for p in range(1, LAST + 1) if p not in LIKELY]
    groups = [[p] for p in LIKELY] + [order[i:i + 4096] for i in range(len(LIKELY), LAST, 4096)]
    for n, group in enumerate(groups):
        print(f"\r  group {n + 1} of {len(groups)}, port {group[0]}...        ", end="", flush=True)
        before = watch.now
        for _ in range(2):
            watch.spray(group, BOTTOM)
        if watch.changed(1.6, "all") <= 4:
            continue
        print("\n  The view changed! Finding the port...")
        front, found = before, group
        while len(found) > 1:
            half, rest = found[:len(found) // 2], found[len(found) // 2:]
            hit = watch.turns_it(half, found, front)
            if not hit and not watch.turns_it(rest, found, front):   # neither half did it: a lost packet, so ask once more
                hit = watch.turns_it(half, found, front)
                if not hit and not watch.turns_it(rest, found, front):
                    break
            found = half if hit else rest
        if len(found) == 1 and watch.turns_it(found, found, front) and watch.turns_it(found, found, front):
            watch.spray(found * 5, FRONT)                   # leave it on the front camera
            return found[0]
        group = found
        print(f"\n  I couldn't pin it to one port (somewhere in {group[0]} to {group[-1]}). Carrying on.")
    return None


def scan(host=KNOWN_IP, ask=input, last=LAST):
    out = {"time": time.strftime("%Y-%m-%d %H:%M"), "drone": host}

    def save():
        with open(setting("port_scan.json"), "w", encoding="utf-8") as f:
            json.dump(out, f, indent=1)

    watch = Watch()
    if len(watch.now) < 10:
        return print("No video from the drone. Close the dashboard, check the Wi-Fi and try again.")
    print("\nStep 1 of 4: every TCP port")
    tcp = []
    for a in range(1, last + 1, BATCH):
        tcp += tcp_batch(host, range(a, min(last, a + BATCH - 1) + 1), 0.35)
        bar(a, f"open so far: {tcp or 'none'}")
    out["tcp_open"] = {p: hello(host, p) for p in sorted(tcp)}
    save()
    print("\n\nStep 2 of 4: every UDP port")
    answers, quiet = {}, []
    for a in range(1, last + 1, BATCH):
        ports = list(range(a, min(last, a + BATCH - 1) + 1))
        got, closed = udp_batch(host, ports, 0.35)
        left = [p for p in ports if p not in got and p not in closed]
        if left and closed:                                # some notes get lost, so ask those twice
            more, gone = udp_batch(host, left, 0.4)
            got.update(more)
            left = [p for p in left if p not in more and p not in gone]
        answers.update(got)
        quiet += left
        bar(a, f"answered: {sorted(answers) or 'none'}")
    out["udp_answered"] = answers
    tells = len(quiet) < last * 0.9                        # does this drone say when a port is closed?
    out["udp_open_but_quiet"] = ranges(quiet) if tells else "The drone never says when a port is closed, so quiet ports can't be told apart."
    save()
    print("\n\nStep 3 of 4: the bottom camera command to every port. Don't move the drone.")
    watch.ear.send(HELLO, MODE_PORT)
    watch.now = watch.ear.watch(3)
    out["camera_port"] = hunt(watch)
    save()
    if out["camera_port"]:
        print(f"\n  FOUND: port {out['camera_port']} switches the camera.")
    else:
        print("\n  No port changed the view.")
        ask("\nStep 4 of 4: the drone's own remote. Turn it on, then press Enter.\n"
            "For the next 45 seconds press each button on it one at a time, short then long. Leave the sticks alone. ")
        watch.now = watch.ear.watch(3)
        start, seen = time.time(), []
        while time.time() - start < 45:
            score = watch.changed(1.5, "remote")
            at = round(time.time() - start)
            print(f"\r  {45 - at:2d} seconds left  {'VIEW CHANGED' if score > 4 else ''}            ", end="", flush=True)
            if score > 4:
                seen.append(at)
        out["remote_changed_view_at"] = seen
    out["video_kinds"], out["other_packets"] = watch.ear.kinds, watch.ear.other
    save()
    watch.ear.send(BYE, MODE_PORT)
    print("\n\nWHAT I FOUND")
    print("  TCP open:", ", ".join(map(str, out["tcp_open"])) or "none")
    for p in sorted(set(answers) | set(quiet if tells else [])):
        print(f"  UDP {p}: {'answers' if p in answers else 'open but quiet'}{' (' + KNOWN[p] + ')' if p in KNOWN else ''}")
    print("  Bottom camera:", f"port {out['camera_port']}" if out["camera_port"] else "the remote changed the view" if out.get("remote_changed_view_at") else "not found")
    print("\nSaved. Go back to your normal Wi-Fi and tell Claude the port scan is done.")
    return out


def main():
    home()
    print("FULL PORT SCAN\n\nTake the PROPELLERS OFF first. Nobody has published what every port does,")
    print("so the motors could start, or the drone could freeze until you turn it off and on.\n")
    if input("Type OFF when the propellers are off: ").strip().lower() != "off":
        return print("Stopped. Nothing was sent.")
    if not my_ip(KNOWN_IP).startswith("192.168.4."):
        return print("Join the drone's Wi-Fi first, and close the dashboard.")
    input("\nProp the drone up so the front and the bottom see different things, like on the edge of a\n"
          "table with the lights on. It takes 6 to 10 minutes, so start with a full battery. Press Enter.")
    scan()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
    except Exception as e:
        print("Problem:", e)
