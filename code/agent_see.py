"""The agent's sight. Runs as its own program so it never slows down the flying.

depth.onnx  Depth Anything V2 small: how far away everything is, from one picture.
people.onnx YOLO11: people, dogs and furniture, all the time.
things.onnx YOLO-World: a few odder things, only when the agent is looking for one.
Pictures come in on stdin, answers go out on stdout. No internet needed.
"""
import base64
import json
import os
import struct
import sys

import cv2
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
W, H = 252, 182
THINGS = ["person", "dog", "chair", "couch", "bed", "table", "television", "toilet", "sink", "stairs", "window", "lamp",
          "trash can", "laundry basket", "backpack", "refrigerator"]
COMMON = {0: "person", 15: "cat", 16: "dog", 24: "backpack", 56: "chair", 57: "couch", 59: "bed", 60: "table", 61: "toilet", 62: "television", 71: "sink", 72: "refrigerator"}
MEAN, SPREAD = np.array([.485, .456, .406], np.float32), np.array([.229, .224, .225], np.float32)
DOOR_FEET, FOCAL = 2.5, 1080.0          # a normal inside door, and the camera's zoom in pixels


def brighten(picture):
    lab = cv2.cvtColor(picture, cv2.COLOR_BGR2LAB)
    lab[..., 0] = cv2.createCLAHE(3.0, (8, 8)).apply(lab[..., 0])
    return cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)


def find_gaps(near):
    """Open doorways in a nearness picture (bigger = closer). A doorway is a tall far part with a
    sudden closer edge beside it. Returns the best first: left, right (0 to 1), how sure, which edges show."""
    n = cv2.resize(near.astype(np.float32), (160, 120), interpolation=cv2.INTER_AREA)
    n = np.maximum(n - min(0.0, float(n.min())), 0)
    n = n / (float(np.percentile(n, 97)) + 1e-6)
    band = n[18:92]                                       # between the floor and the door top
    line = cv2.medianBlur(np.median(band, axis=0)[None].astype(np.float32), 5)[0]
    # Edges: where nearness jumps within a few columns, compared with how near things are there.
    jump = np.zeros(160, np.float32)
    jump[3:157] = [line[c + 3] - line[c - 3] for c in range(3, 157)]
    def edges(sign):                                      # falling edges start a gap, rising edges end one
        v, out = jump * sign, []
        for c in range(3, 157):
            a, b = (line[c - 3], line[c + 3]) if sign < 0 else (line[c + 3], line[c - 3])      # near side, far side
            if v[c] > 0.09 and a > 1.35 * b + 0.02 and v[c] == v[max(0, c - 5):c + 6].max():
                out.append((c, float(a)))
        return out
    starts, ends, out = edges(-1), edges(1), []
    for a, near_a in [(0, None), *starts]:
        for b, near_b in [*ends, (160, None)]:
            if b - a < 14 or (near_a is None and near_b is None):
                continue
            part = line[a + 3 if a else 0:b - 3 if b < 160 else 160]
            edge = min(e for e in (near_a, near_b) if e is not None)
            if part.max() > 0.86 * edge or any(a < c < b for c, _ in (starts if near_a else ()) if c > a + 8 and near_a and line[c - 3] > 0.6 * edge):
                continue                                  # something nearer stands in the middle
            inside = float(np.median(part))
            tall = float((band[:, a + 3 if a else 0:b - 3 if b < 160 else 160] < (inside + edge) / 2).mean())
            depth = 1 - inside / (edge + 1e-6)            # 0 is flat, 1 is endlessly deep
            if tall < 0.7 or depth < 0.33:
                continue
            both = near_a is not None and near_b is not None
            out.append({"left": a / 160, "right": b / 160, "sure": round(min(1.0, depth * 1.25) * tall * (1.0 if both else 0.7), 2),
                        "edges": [near_a is not None, near_b is not None]})
    out.sort(key=lambda g: -g["sure"] * (0.6 + min(0.4, g["right"] - g["left"])))
    keep = []
    for g in out:
        if all(min(g["right"], k["right"]) - max(g["left"], k["left"]) < 0.3 * (g["right"] - g["left"]) for k in keep):
            wide = g["right"] - g["left"]
            g["feet"] = round(DOOR_FEET / (wide * 640 / FOCAL), 1) if all(g["edges"]) else None
            keep.append(g)
    return keep[:3]


def middle(near):
    """How the straight-ahead part compares with the rest: 1 is far and clear, 0 is right in your face."""
    n = near - min(0.0, float(near.min()))
    h, w = n.shape
    return round(float(1 - np.median(n[h // 4:3 * h // 4, 3 * w // 8:5 * w // 8]) / (np.percentile(n, 98) + 1e-6)), 2)


class Sight:
    def __init__(self):
        self.depth = cv2.dnn.readNet(os.path.join(HERE, "agent_depth.onnx"))
        self.people, self.things, self.turn = cv2.dnn.readNet(os.path.join(HERE, "agent_people.onnx")), None, 0

    def look(self, jpeg, want=""):
        picture = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if picture is None:
            return {}
        clear = brighten(picture)
        x = (cv2.resize(cv2.cvtColor(clear, cv2.COLOR_BGR2RGB), (W, H)).astype(np.float32) / 255 - MEAN) / SPREAD
        self.depth.setInput(x.transpose(2, 0, 1)[None])
        near = self.depth.forward().squeeze()
        low, high = float(near.min()), float(near.max())
        small = cv2.resize(((near - low) / (high - low + 1e-6) * 255).astype(np.uint8), (128, 96))
        out = {"doors": find_gaps(near), "clear": middle(near),
               "map": base64.b64encode(cv2.imencode(".jpg", cv2.applyColorMap(small, cv2.COLORMAP_INFERNO))[1].tobytes()).decode()}
        out["things"] = [] if want == "door" else self.find(clear, self.people, 416, COMMON, 0.35)
        if want in THINGS and want not in COMMON.values() or want == "anything":
            if self.things is None:
                self.things = cv2.dnn.readNet(os.path.join(HERE, "agent_things.onnx"))
            out["things"] += [g for g in self.find(clear, self.things, 480, dict(enumerate(THINGS)), 0.2) if g["name"] not in COMMON.values()]
        return out

    @staticmethod
    def find(picture, net, side, names, least):
        h, w = picture.shape[:2]
        size = max(h, w)
        square = np.full((size, size, 3), 114, np.uint8)
        square[:h, :w] = picture
        net.setInput(cv2.dnn.blobFromImage(square, 1 / 255, (side, side), swapRB=True))
        rows = net.forward().squeeze().T
        best, kind, scale = rows[:, 4:].max(axis=1), rows[:, 4:].argmax(axis=1), size / side
        ok = (best > least) & np.isin(kind, list(names))
        rows, best, kind = rows[ok], best[ok], kind[ok]
        boxes = [[float((r[0] - r[2] / 2) * scale), float((r[1] - r[3] / 2) * scale), float(r[2] * scale), float(r[3] * scale)] for r in rows]
        found = []
        for i in np.array(cv2.dnn.NMSBoxes(boxes, best.tolist(), least, 0.5)).flatten()[:12]:
            x, y, bw, bh = boxes[i]
            found.append({"name": names[int(kind[i])], "left": max(0.0, x / w), "right": min(1.0, (x + bw) / w),
                          "top": max(0.0, y / h), "bottom": min(1.0, (y + bh) / h), "sure": round(float(best[i]), 2)})
        return found


def main():
    cv2.setNumThreads(max(1, (os.cpu_count() or 2) - 1))
    if os.name == "nt":
        import msvcrt
        msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
    sight, read = Sight(), sys.stdin.buffer
    while True:
        head = read.read(24)
        if len(head) < 24:
            return
        size, want = struct.unpack("<I20s", head)
        want = want.rstrip(b"\0").decode()
        jpeg = read.read(size)
        try:
            answer = sight.look(jpeg, want)
        except cv2.error as e:
            answer = {"trouble": str(e)[:200]}
        sys.stdout.write(json.dumps(answer) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
