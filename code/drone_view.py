"""Live drone video in your browser. NO MOTORS: it cannot send flight commands.

Run it:  python drone_view.py
Needs drone_check.py in the same folder. Nothing to install.
"""
import json
import os
import socket
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from drone_files import PHOTOS, home, setting, today
from drone_check import KNOWN_IP, MODE_PORT, WIFI_ON, my_ip, send

WEB_PORT = 8765
HEADER = 8      # each packet: picture number, last-piece flag, piece count, 5 more bytes


class Server(ThreadingHTTPServer):
    # Windows would otherwise let two copies share one address, and the old page wins.
    allow_reuse_address = os.name != "nt"
    daemon_threads = True


class Frames:
    """Turns packets back into whole JPEG pictures."""

    def __init__(self):
        self.number, self.parts = None, []

    def add(self, p):
        if len(p) <= HEADER:
            return None
        if p[HEADER:HEADER + 2] == b"\xff\xd8":
            self.number, self.parts = p[0], []
        if self.number != p[0]:
            self.number = None          # joined midway or lost a piece: skip it
            return None
        self.parts.append(p[HEADER:])
        if not p[1]:
            return None
        whole = b"".join(self.parts) if len(self.parts) == p[2] else b""
        self.number = None
        end = whole.rfind(b"\xff\xd9")
        return whole[:end + 2] if end > 0 else None


class Video:
    def __init__(self, host):
        self.host, self.new = host, threading.Condition()
        self.jpeg, self.count, self.times = b"", 0, []
        self.recording, self.saved = None, ""
        self.last, self.sock, self.wifi_changed = 0.0, None, False
        self.extras, self.extra_lines, self.box = {}, 0, None
        self.drops, self.back_at = [], 0.0       # times the video stopped, and when it last came back

    def joined(self):
        return my_ip(self.host).rsplit(".", 1)[0] == self.host.rsplit(".", 1)[0]

    def run(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("", 0))
        sock.settimeout(0.5)
        self.sock = sock
        frames, last, hello = Frames(), 0.0, 0.0
        while True:
            now = time.time()
            if now - last > 1 and now - hello > 1:      # no video: say hello again
                hello = now
                on = self.joined()
                self.wifi_changed = self.wifi_changed or not on
                if on:
                    send(sock, WIFI_ON, self.host, MODE_PORT)
            try:
                data, addr = sock.recvfrom(65535)
            except OSError:
                continue
            if addr[0] != self.host:
                continue
            if len(data) <= HEADER:
                self.note("drone status", data.hex(" "))
                self.extra("status", data[:64])
            else:
                self.extra("picture header", data[3:HEADER])
            jpeg = frames.add(data)
            if jpeg:
                if last and time.time() - last > 1:
                    self.dropped(last, time.time())
                last = self.last = time.time()
                with self.new:
                    self.jpeg, self.count = jpeg, self.count + 1
                    self.times = [t for t in self.times if last - t < 2] + [last]
                    if self.recording:
                        try:
                            self.recording.write(jpeg)
                            self.note("picture", [self.count, len(jpeg)])
                        except OSError:         # disk full. The live video matters more than the recording
                            self.recording = self.box = None
                            self.saved = "nothing: the disk is full"
                    self.new.notify_all()

    def dropped(self, began, back):
        """Keep a list of every time the video stopped, so we can see a pattern."""
        self.back_at = back
        self.drops = (self.drops + [[round(began, 1), round(back - began, 1)]])[-50:]
        self.note("video came back", round(back - began, 1))
        try:
            with open("flights/link_log.jsonl", "a") as f:
                f.write(json.dumps({"time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(began)),
                                    "seconds": round(back - began, 1), "wifi_changed": self.wifi_changed,
                                    "recording": bool(self.recording)}) + "\n")
        except OSError:
            pass
        self.wifi_changed = False

    def shaky(self):
        """Why this is a bad moment to take off, or nothing."""
        now = time.time()
        if now - self.last > 1:
            return "No live video, so no takeoff."
        if now - self.back_at < 10:
            return f"The video just dropped out. Wait {int(10 - now + self.back_at) + 1} seconds to be sure it holds."
        if len([t for t in self.times if now - t < 2]) < 20:
            return "The Wi-Fi is weak right now. Bring the laptop closer."
        return ""

    def status(self):
        with self.new:
            fps = len([t for t in self.times if time.time() - t < 2]) / 2
            return {"joined": self.joined(), "fps": fps, "saved": self.saved,
                    "recording": bool(self.recording)}

    def photo(self):
        with self.new:
            if self.jpeg:
                self.saved = PHOTOS + "/" + time.strftime("photo_%Y%m%d_%H%M%S.jpg")
                with open(self.saved, "wb") as f:
                    f.write(self.jpeg)

    def note(self, kind, value):
        """Flight recorder: one line per event, only while recording video."""
        box = self.box
        if box:
            try:
                box.write(json.dumps([round(time.time(), 4), kind, value]) + "\n")
            except (ValueError, OSError):
                pass            # just closed, or the disk is full

    def extra(self, where, data):
        """Log anything the drone says besides pictures, when it changes.
        Battery level is probably in here. We need full and low samples to tell."""
        if self.extras.get(where) == data or self.extra_lines > 5000:
            return
        self.extras[where] = data
        self.extra_lines += 1
        try:
            with open(setting("drone_says.jsonl"), "a") as f:
                f.write(json.dumps({"time": round(time.time(), 1), "where": where, "data": data.hex(" ")}) + "\n")
        except OSError:
            pass

    def age(self):
        """Seconds since the last picture."""
        return time.time() - self.last

    def record(self):
        self.set_record(not self.recording)

    def set_record(self, on):
        with self.new:
            if self.recording and not on:
                self.recording.close()
                self.recording = None
                box, self.box = self.box, None
                if box:
                    box.close()
            elif on and not self.recording and self.jpeg:
                try:
                    self.saved = today() + time.strftime("video_%Y%m%d_%H%M%S.mjpeg")
                    self.recording = open(self.saved, "wb")
                    self.box = open(self.saved.replace("video_", "data_").replace(".mjpeg", ".jsonl"), "w", buffering=1)
                except OSError as e:
                    self.saved = f"nothing: {e.strerror}"


PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><title>Drone video</title>
<meta name="viewport" content="width=device-width">
<style>
body{margin:0;background:#14181c;color:#eef1f3;font:16px system-ui,sans-serif}
main{max-width:860px;margin:auto;padding:20px}
h1{font-size:20px;margin:0 0 12px}
#box{background:#000;border-radius:8px;overflow:hidden;aspect-ratio:4/3;max-height:70vh;margin:auto}
img{width:100%;height:100%;object-fit:contain;display:block}
img.bright{filter:brightness(4) contrast(1.4)}
#bar{display:flex;gap:10px;flex-wrap:wrap;margin:14px 0}
button{font:inherit;padding:10px 16px;border-radius:6px;border:1px solid #55616b;background:#26303a;color:inherit;cursor:pointer}
button:hover{background:#33404c}button.on{background:#a52a2a;border-color:#d66}
#s{min-height:24px}small{color:#a9b4bd}
</style><main><h1>Drone video</h1><div id="box"><img id="v" src="/video" alt="Live drone camera"></div>
<div id="bar"><button id="p">Take photo</button><button id="r">Record</button><button id="b">Brighten</button></div>
<div id="s" role="status">Starting...</div><small>View only. This page cannot fly the drone.</small></main>
<script>
const $=i=>document.getElementById(i),post=u=>fetch(u,{method:'POST',headers:{'X-Drone':'1'}}).then(tick);
$('p').onclick=()=>post('/photo');$('r').onclick=()=>post('/record');
$('b').onclick=()=>$('b').textContent=$('v').classList.toggle('bright')?'Normal':'Brighten';
async function tick(){let t;try{const d=await(await fetch('/status')).json();
t=!d.joined?'Not on the drone Wi-Fi. Connect the laptop to WIFI_8K__...':
!d.fps?'On the drone Wi-Fi, waiting for video...':'Live, '+d.fps+' pictures a second';
if(d.saved)t+=(d.recording?'. Recording ':'. Saved ')+d.saved;
$('r').textContent=d.recording?'Stop recording':'Record';$('r').className=d.recording?'on':''}
catch{t='The black window was closed. Run it again.'}$('s').textContent=t}
setInterval(tick,1000);tick()</script></html>"""


def web(video):
    class Web(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def reply(self, body, kind):
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def local(self):
            return self.headers.get("Host") == f"127.0.0.1:{WEB_PORT}"

        def do_GET(self):
            if not self.local():
                return self.send_error(403)
            if self.path == "/":
                self.reply(PAGE.encode(), "text/html; charset=utf-8")
            elif self.path == "/status":
                self.reply(json.dumps(video.status()).encode(), "application/json")
            elif self.path == "/video":
                self.stream()
            else:
                self.send_error(404)

        def do_POST(self):
            if not self.local() or self.headers.get("X-Drone") != "1":      # keeps other websites out
                return self.send_error(403)
            action = {"/photo": video.photo, "/record": video.record}.get(self.path)
            if not action:
                return self.send_error(404)
            action()
            self.reply(b"ok", "text/plain")

        def stream(self):
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.end_headers()
            seen = 0
            try:
                while True:
                    with video.new:
                        video.new.wait_for(lambda: video.count != seen)
                        jpeg, seen = video.jpeg, video.count
                    self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n"
                                     % len(jpeg) + jpeg + b"\r\n")
            except OSError:
                pass     # browser tab closed

    return Web


def main(host=KNOWN_IP, browser=True):
    home()
    video = Video(host)
    try:
        server = Server(("127.0.0.1", WEB_PORT), web(video))
    except OSError:
        print("It looks like the video is already running. Close the other black window first.")
        return 1
    threading.Thread(target=video.run, daemon=True).start()
    address = f"http://127.0.0.1:{WEB_PORT}"
    print(f"LIVE VIDEO (no motors)\nOpen in your browser: {address}\nKeep this window open. Close it to stop.")
    if browser:
        webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
