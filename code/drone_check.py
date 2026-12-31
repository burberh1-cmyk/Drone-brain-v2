"""Drone check for WIFI_8K_ toy drones (E88 style). NO MOTORS.

What it does: finds the drone on its own Wi-Fi, says hello, listens for
anything that comes back, and saves a report (plus a picture if one arrives).

What it cannot do: fly. Flight commands go to UDP port 8090, and this script
refuses to send anything to that port.

Run it:  python drone_check.py
Needs:   Python 3 on Windows. Nothing to install.
"""
import os
import re
import socket
import subprocess
import sys
import time

FLIGHT_PORT = 8090           # blocked on purpose
MODE_PORT = 8080
WIFI_ON = bytes([0x42, 0x76])   # "listen to Wi-Fi"
WIFI_OFF = bytes([0x42, 0x77])  # "stop listening to Wi-Fi"
KNOWN_IP = os.environ.get("DRONE_IP", "192.168.4.153")   # set DRONE_IP if drone_check.py finds yours somewhere else
TCP_PORTS = [80, 554, 7070, 8080, 8888]
LISTEN_SECONDS = 10
MAX_BYTES = 5_000_000

report = []


def say(text=""):
    print(text, flush=True)
    report.append(str(text))


def run(cmd):
    try:
        out = subprocess.run(cmd, capture_output=True, timeout=10).stdout
        return out.decode(errors="replace")
    except (OSError, subprocess.SubprocessError):
        return ""


def wifi_name():
    m = re.search(r"^\s*SSID\s*:\s*(.+?)\s*$", run(["netsh", "wlan", "show", "interfaces"]), re.M)
    return m.group(1) if m else ""


def my_ip(target):
    """Which of this computer's addresses would talk to target (sends nothing)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((target, 9))
        return s.getsockname()[0]
    except OSError:
        return ""
    finally:
        s.close()


def find_hosts():
    """Likely drone addresses, only on a network this computer is joined to."""
    guesses = [KNOWN_IP, "192.168.4.1", "192.168.1.1"]
    guesses += re.findall(r"0\.0\.0\.0\s+0\.0\.0\.0\s+(\d+\.\d+\.\d+\.\d+)", run(["route", "print", "-4"]))
    hosts = []
    for ip in guesses:
        same_network = my_ip(ip).rsplit(".", 1)[0] == ip.rsplit(".", 1)[0]
        if same_network and ip not in hosts:
            hosts.append(ip)
    return hosts


def send(sock, data, host, port):
    if port == FLIGHT_PORT:
        raise RuntimeError("Blocked: this script never sends flight commands.")
    try:
        sock.sendto(data, (host, port))
    except OSError as e:
        say(f"  could not send to {host}: {e}")


def tcp_open(host, port):
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


def listen(sock, seconds):
    """Collect whatever arrives. Returns a list of (address, bytes)."""
    got, size, end = [], 0, time.time() + seconds
    sock.settimeout(0.5)
    while time.time() < end and size < MAX_BYTES:
        try:
            data, addr = sock.recvfrom(65535)
        except OSError:      # timeout, or Windows reporting a closed port
            continue
        got.append((addr, data))
        size += len(data)
    return got


def find_jpeg(blob):
    start = blob.find(b"\xff\xd8\xff")
    end = blob.find(b"\xff\xd9", start + 3)
    return blob[start:end + 2] if start >= 0 and end > start else b""


def check(hosts, seconds=LISTEN_SECONDS):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("", 0))
    try:
        for h in hosts:
            ports = [p for p in TCP_PORTS if tcp_open(h, p)]
            say(f"{h}: open TCP ports {ports or 'none'}")
        say(f"Saying hello, then listening for {seconds} seconds...")
        for h in hosts:
            send(sock, WIFI_ON, h, MODE_PORT)
        got = listen(sock, seconds)
    finally:
        for h in hosts:
            send(sock, WIFI_OFF, h, MODE_PORT)
        sock.close()

    say(f"Packets received: {len(got)} ({sum(len(d) for _, d in got)} bytes)")
    for addr, data in got[:8]:
        say(f"  from {addr[0]}:{addr[1]}  {len(data)} bytes  {data[:32].hex(' ')}")
    if got:
        with open("drone_raw.bin", "wb") as f:
            for _, data in got:
                f.write(len(data).to_bytes(4, "big") + data)
        jpeg = find_jpeg(b"".join(d for _, d in got))
        if jpeg:
            with open("drone_picture.jpg", "wb") as f:
                f.write(jpeg)
            say("Possible picture saved as drone_picture.jpg (may look broken, that is OK)")
    return got


def main():
    say("DRONE CHECK (no motors)")
    name = wifi_name()
    say(f"Wi-Fi: {name or 'could not read the name'}")
    if not name.upper().startswith("WIFI_8K"):
        print("\nThis does not look like the drone's Wi-Fi, or Windows hid the name.")
        if input("Type YES if you are sure you are connected to the drone: ").strip() != "YES":
            print("Stopped. Join the WIFI_8K_ network and run this again.")
            return 1
    hosts = find_hosts()
    say(f"Addresses to try: {hosts or 'none'}")
    if not hosts:
        say("No drone address found. Your laptop's IP details:")
        say(run(["ipconfig"]))
    else:
        got = check(hosts)
        say("RESULT: the drone answered." if got else
            "RESULT: no answer. That is still useful, send the report.")
    with open("drone_report.txt", "w", encoding="utf-8") as f:
        f.write("\n".join(report))
    print("\nSaved drone_report.txt. You can rejoin your normal Wi-Fi.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
