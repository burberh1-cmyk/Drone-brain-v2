"""Place memory: remembers spots by what they look like, with your own labels.

"Remember this spot" saves the live picture under a name. Later it compares the
live view with every saved picture and says where it thinks it is. Saved in the
places folder, on this laptop only. It knows views, not distances.
"""
import json
import os
import re
import threading
import time

import cv2
import numpy as np

FOLDER = "places"
BOOK = os.path.join(FOLDER, "places.json")
SURE, MAYBE = 14, 9         # matching details needed
MOST_PHOTOS = 12            # per place


def details(gray, finder=None):
    keys, found = (finder or cv2.SIFT_create(900)).detectAndCompute(gray, None)
    return (np.float32([k.pt for k in keys]), found) if found is not None and len(keys) >= 8 else None


def agree(a, b, matcher):
    """How many details line up between two pictures, as one consistent view."""
    return line_up(a, b, matcher)[1]


def line_up(a, b, matcher):
    """Returns (how picture a maps onto b, how many details agree)."""
    pairs = [m[0] for m in matcher.knnMatch(a[1], b[1], k=2)
             if len(m) == 2 and m[0].distance < 0.75 * m[1].distance]
    pairs = list({m.trainIdx: m for m in pairs}.values())       # each detail used once
    if len(pairs) < 6:
        return None, 0
    h, ok = cv2.findHomography(a[0][[m.queryIdx for m in pairs]], b[0][[m.trainIdx for m in pairs]], cv2.RANSAC, 8.0)
    if h is None or ok is None or not 0.05 < abs(np.linalg.det(h[:2, :2])) < 20:
        return None, 0
    return h, int(ok.sum())


class Places:
    def __init__(self, video=None, folder=None):
        self.video, self.lock = video, threading.RLock()
        self.book = {"places": [], "next": 1}
        self.seen = {}              # photo file -> its details
        self.want, self.fix, self.busy = "", None, 0.0          # for flying to a place
        self.mark, self.mark_time, self.mark_ask = None, 0.0, False     # for full circles
        self.here, self.votes, self.logged = {"name": "", "sure": False, "score": 0}, [], ""
        os.makedirs(FOLDER, exist_ok=True)
        try:
            with open(BOOK, encoding="utf-8") as f:
                book = json.load(f)
            if isinstance(book.get("places"), list):
                self.book = book
        except (OSError, ValueError, AttributeError):
            pass
        for place in self.book["places"]:
            for photo in place["photos"]:
                self.learn_photo(photo)

    def save(self):
        with open(BOOK + ".new", "w", encoding="utf-8") as f:
            json.dump(self.book, f, indent=1, ensure_ascii=False)
        os.replace(BOOK + ".new", BOOK)

    def learn_photo(self, photo):
        gray = cv2.imread(os.path.join(FOLDER, photo), cv2.IMREAD_GRAYSCALE)
        found = details(gray) if gray is not None else None
        if found:
            self.seen[photo] = found
        return bool(found)

    def find(self, key):
        for p in self.book["places"]:
            if p["id"] == key or (isinstance(key, str) and p["name"].lower() == key.strip().lower()):
                return p
        raise ValueError("I don't have a place called that.")

    @staticmethod
    def tidy(name):
        name = re.sub(r"\s+", " ", str(name)).strip()[:40]
        if not name:
            raise ValueError("Give it a name first.")
        return name

    def remember(self, name, jpeg=None):
        """Save this view. The same name again adds another view of that place."""
        name, jpeg = self.tidy(name), jpeg or self.video.jpeg
        if not jpeg or (self.video and self.video.age() > 1.5):
            raise ValueError("No live picture to remember.")
        with self.lock:
            try:
                place = self.find(name)
            except ValueError:
                n = len(self.book["places"])
                place = {"id": self.book["next"], "name": name, "photos": [], "x": 12 + 19 * (n % 5), "y": 15 + 17 * (n // 5 % 5)}
            if len(place["photos"]) >= MOST_PHOTOS:
                raise ValueError("That place already has plenty of views.")
            photo = f"place{place['id']}_{int(time.time() * 1000)}.jpg"
            with open(os.path.join(FOLDER, photo), "wb") as f:
                f.write(jpeg)
            if not self.learn_photo(photo):
                os.remove(os.path.join(FOLDER, photo))
                raise ValueError("That view is too plain or dark to recognize later. Point at something with more detail.")
            if place not in self.book["places"]:
                self.book["places"].append(place)
                self.book["next"] += 1
            place["photos"].append(photo)
            self.save()
            return place

    def change(self, key, name=None, x=None, y=None):
        with self.lock:
            place = self.find(key)
            if name is not None:
                name = self.tidy(name)
                if any(p is not place and p["name"].lower() == name.lower() for p in self.book["places"]):
                    raise ValueError("Another place already has that name.")
                place["name"] = name
            if x is not None and y is not None:
                place["x"], place["y"] = (round(max(0.0, min(100.0, float(v))), 1) for v in (x, y))
            self.save()

    def answer(self, text):
        """Replies to questions about places. None if it isn't one."""
        t = text.lower().strip(" ?.!")
        names = [p["name"] for p in self.book["places"]]
        here = self.here
        if re.search(r"\bwhere (are|am) (you|we|i)\b|\bwhat (room|place) is this\b", t):
            return (f"I think I'm looking at: {here['name']}." if here["name"] else
                    "I don't recognize this view.") if names else "I don't know any places yet."
        if re.search(r"\b(what|which|list)\b.*\bplaces\b", t):
            return "I know: " + ", ".join(names) + "." if names else "I don't know any places yet."
        return None

    def forget(self, key):
        with self.lock:
            place = self.find(key)
            self.book["places"].remove(place)
            self.save()
            for photo in place["photos"]:
                self.seen.pop(photo, None)
                try:
                    os.remove(os.path.join(FOLDER, photo))
                except OSError:
                    pass

    def recognize(self, gray, finder=None, matcher=None):
        """Returns (name, score) of the best match, or ("", score)."""
        now = details(gray, finder)
        if not now:
            return "", 0
        with self.lock:
            photos = [(p["name"], self.seen[f]) for p in self.book["places"] for f in p["photos"] if f in self.seen]
        best = {}
        for name, saved in photos:
            best[name] = max(best.get(name, 0), agree(now, saved, matcher or cv2.BFMatcher()))
        if not best:
            return "", 0
        order = sorted(best.items(), key=lambda t: -t[1])
        clear = len(order) < 2 or order[0][1] >= 1.3 * order[1][1]
        return (order[0][0] if order[0][1] >= MAYBE and clear else ""), order[0][1]

    def set_mark(self):
        self.mark, self.mark_time, self.mark_ask, self.want = None, 0.0, True, ""
        self.busy = time.time() + 3

    def look_for(self, name):
        if name != self.want:
            self.want, self.fix, self.mark, self.mark_ask = name, None, None, False
        self.busy = time.time() + 3

    def mark_seen(self, since):
        self.busy = time.time() + 3
        return self.mark_time > since

    def aim(self, now):
        """Where is the wanted place in this view? Compares with its saved pictures."""
        with self.lock:
            place = next((p for p in self.book["places"] if p["name"] == self.want), None)
            photos = [f for f in place["photos"] if f in self.seen] if place else []
        best, matcher = None, cv2.BFMatcher()
        for i, photo in enumerate(photos):
            h, score = line_up(self.seen[photo], now, matcher)
            if h is None or score < SURE:
                continue
            middle = h @ np.array([320.0, 240.0, 1.0])
            size = float(np.sqrt(abs(np.linalg.det(h[:2, :2]))))
            found = (score, size, float(middle[0] / middle[2] / 640 - 0.5), i == 0)
            if i == 0 and score >= SURE:
                return found                    # the first picture is the goal
            if best is None or score > best[0]:
                best = found
        return best

    def start(self):
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        finder, matcher, count = cv2.SIFT_create(900), cv2.BFMatcher(), 0
        while True:
            time.sleep(0.15 if time.time() < self.busy else 0.6)
            try:
                if time.time() < self.busy:
                    if self.video.count != count:
                        count, taken = self.video.count, time.time()
                        gray = cv2.imdecode(np.frombuffer(self.video.jpeg, np.uint8), cv2.IMREAD_GRAYSCALE)
                        now = details(gray, finder) if gray is not None else None
                        if now and self.mark_ask:
                            self.mark, self.mark_ask = now, False
                        elif now and self.mark is not None and agree(now, self.mark, matcher) >= SURE:
                            self.mark_time = taken
                        if now and self.want:
                            found = self.aim(now)
                            if found:
                                self.fix = (taken,) + found
                                self.video.note("aim", [self.want] + [round(float(v), 3) for v in found])
                    continue
                if self.video.count == count or not self.book["places"]:
                    if self.video.age() > 2:
                        self.here = {"name": "", "sure": False, "score": 0}
                    continue
                count = self.video.count
                gray = cv2.imdecode(np.frombuffer(self.video.jpeg, np.uint8), cv2.IMREAD_GRAYSCALE)
                name, score = self.recognize(gray, finder, matcher) if gray is not None else ("", 0)
                self.votes = (self.votes + [(name, score)])[-4:]
                same = [s for n, s in self.votes if n and n == name]
                self.here = {"name": name if len(same) >= 2 or score >= SURE else "",
                             "sure": len(same) >= 2 and max(same) >= SURE, "score": score}
                if self.here["sure"] and name != self.logged:
                    self.logged = name
                    self.video.note("place", [name, score])
            except (cv2.error, OSError, KeyError) as e:
                self.video.note("place problem", str(e))
