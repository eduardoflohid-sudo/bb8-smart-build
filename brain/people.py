"""
People and personality: BB-8 recognizes faces, makes friends and has moods.

FaceID  - recognizes people you introduce ("BB-8, this is Maria"). Runs only on
          your computer with OpenCV's small YuNet + SFace models. Faces are stored
          as number lists (not photos) in bb8_memory/faces.npz. Only enroll people
          who agree; "BB-8, forget Maria" deletes them.
Persona - friendship with each person, plus a mood (happiness, energy) that
          changes with what happens. The mood changes how it moves and chirps.
"""

import os
import random
import time
from datetime import datetime

import numpy as np

MODELS = {
    "face_detection_yunet_2023mar.onnx":
        "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
    "face_recognition_sface_2021dec.onnx":
        "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx",
}
MATCH = 0.40            # cosine similarity needed to call it the same person (OpenCV suggests 0.363)
MIN_FACE_PX = 36        # faces smaller than this are too far away to recognize


class FaceID:
    def __init__(self, folder: str):
        import cv2
        self.cv2 = cv2
        self.path = os.path.join(folder, "faces.npz")
        mdir = os.path.join(folder, "models")
        os.makedirs(mdir, exist_ok=True)
        self.ok = False
        try:
            paths = {n: self._fetch(mdir, n, u) for n, u in MODELS.items()}
            self.det = cv2.FaceDetectorYN.create(paths["face_detection_yunet_2023mar.onnx"], "", (320, 240), 0.8)
            self.rec = cv2.FaceRecognizerSF.create(paths["face_recognition_sface_2021dec.onnx"], "")
            self.ok = True
        except Exception as e:
            print(f"Face recognition is off ({e}). Everything else still works.")
        self.people = {}                   # name -> array of face features
        if os.path.exists(self.path):
            data = np.load(self.path)
            self.people = {k: data[k] for k in data.files}

    @staticmethod
    def _fetch(mdir, name, url):
        path = os.path.join(mdir, name)
        if not os.path.exists(path):
            import requests
            print(f"Downloading {name} (one time)...")
            r = requests.get(url, timeout=60)
            r.raise_for_status()
            with open(path, "wb") as f:
                f.write(r.content)
        if os.path.getsize(path) < 100_000:
            os.unlink(path)
            raise RuntimeError(f"{name} didn't download properly; get it from {url} into {mdir}")
        return path

    def _faces(self, img):
        h, w = img.shape[:2]
        self.det.setInputSize((w, h))
        _, faces = self.det.detect(img)
        return [] if faces is None else list(faces)

    def _feature(self, img, face):
        f = self.rec.feature(self.rec.alignCrop(img, face)).flatten()
        return f / (np.linalg.norm(f) + 1e-9)

    def identify(self, img):
        """Every face in the photo: [{'name': str or None, 'x': -1..1, 'size': px}]"""
        if not self.ok or img is None:
            return []
        W = img.shape[1]
        out = []
        for face in self._faces(img):
            x, y, w, h = face[:4]
            name, best = None, 0.0
            if w >= MIN_FACE_PX and self.people:
                feat = self._feature(img, face)
                for person, feats in self.people.items():
                    s = float(np.max(feats @ feat))
                    if s > best:
                        name, best = person, s
                if best < MATCH:
                    name = None
            out.append({"name": name, "x": (x + w / 2) / W * 2 - 1, "size": float(w), "score": round(best, 2)})
        return out

    def enroll(self, name: str, imgs) -> bool:
        if not self.ok:
            return False
        feats = []
        for img in imgs:
            faces = self._faces(img)
            if len(faces) == 1 and faces[0][2] >= 60:      # exactly one clear, close face
                feats.append(self._feature(img, faces[0]))
        if len(feats) < 2:
            return False
        old = self.people.get(name)
        new = np.stack(feats)
        self.people[name] = new if old is None else np.concatenate([old, new])[-20:]
        self._save()
        return True

    def forget(self, name: str) -> bool:
        if self.people.pop(name, None) is None:
            return False
        self._save()
        return True

    def _save(self):
        tmp = self.path + ".tmp.npz"
        np.savez(tmp, **self.people)
        os.replace(tmp, self.path)


class Persona:
    def __init__(self, store: dict, log=lambda *a, **k: None):
        self.s = store                     # memory.data["persona"]
        self.log = log
        self.s.setdefault("bonds", {})
        self.s.setdefault("happiness", 0.6)
        self.s.setdefault("energy", 0.7)
        self.s.setdefault("last_tick", time.time())
        self.s.setdefault("last_decay", time.time())
        self.last_seen = {}                # name -> time, this run only

    # ---------- mood over time ----------
    def tick(self, active: bool, sleeping: bool):
        now = time.time()
        hours = min(now - self.s["last_tick"], 120) / 3600
        self.s["last_tick"] = now
        e = self.s["energy"] + (0.5 if sleeping else -0.15 if active else 0.05) * hours
        if datetime.now().hour >= 23 or datetime.now().hour < 7:
            e = min(e, 0.4)                # night time: always a bit sleepy
        self.s["energy"] = max(0.05, min(1.0, e))
        h = self.s["happiness"]
        self.s["happiness"] = h + (0.5 - h) * min(1, 0.2 * hours)   # drifts back to neutral
        if now - self.s["last_decay"] > 86400:                       # friendships fade slowly if ignored
            self.s["last_decay"] = now
            for n in self.s["bonds"]:
                self.s["bonds"][n] = max(10, self.s["bonds"][n] - 1)

    def cheer(self, amount):
        self.s["happiness"] = max(0.0, min(1.0, self.s["happiness"] + amount))

    # ---------- friendships ----------
    def bond(self, name):
        return self.s["bonds"].get(name, 10)

    def level(self, name):
        b = self.bond(name)
        return "best friend" if b >= 70 else "friend" if b >= 35 else "new friend"

    def interact(self, name, points):
        if name:
            self.s["bonds"][name] = min(100, self.bond(name) + points)
        self.cheer(points * 0.01)

    def forget(self, name):
        self.s["bonds"].pop(name, None)

    # ---------- how mood shows ----------
    def anim_interval(self, lo, hi):
        e = self.s["energy"]
        return random.uniform(lo, hi) / (0.5 + e)      # more energy = more little moves

    def pick_anim(self, moves):
        """moves: dict name -> function. Happy picks spins and wiggles, lonely looks around."""
        h = self.s["happiness"]
        weights = {"happy_spin": 0.5 + 2 * h, "wiggle": 1 + h, "nod": 1.0, "look_around": 0.5 + 2 * (1 - h)}
        names = list(moves)
        return moves[random.choices(names, [weights.get(n, 1) for n in names])[0]]

    def greeting(self, name):
        """(chirp, words or None, big) for someone who just arrived."""
        if not name:
            return "curious", None, False
        b = self.bond(name)
        if b >= 70:
            return "happy", random.choice([f"{name}! You're back!", f"Yay, {name}!", f"I missed you, {name}!"]), True
        if b >= 35:
            return "happy", random.choice([f"Hi {name}!", f"Hello, {name}!"]), False
        return "happy", f"Hi {name}." if random.random() < 0.5 else None, False

    def arrived(self, name, away_s=1200):
        """True if this person was away for a while (worth a greeting)."""
        now = time.time()
        first = now - self.last_seen.get(name, 0) > away_s
        self.last_seen[name] = now
        return first

    def recent_person(self, within=30):
        now = time.time()
        cands = [(t, n) for n, t in self.last_seen.items() if n and now - t < within]
        return max(cands)[1] if cands else None

    def feeling(self):
        h, e = self.s["happiness"], self.s["energy"]
        mood = "really happy" if h > 0.75 else "happy" if h > 0.55 else "okay" if h > 0.4 else "a little lonely"
        en = "full of energy" if e > 0.7 else "a bit tired" if e < 0.35 else "ready to play"
        return f"I'm feeling {mood} and {en}."

    def emotion(self):
        """The feeling its beeps carry right now."""
        h, e = self.s["happiness"], self.s["energy"]
        if e < 0.35:
            return "sleepy"
        return "excited" if h > 0.75 else "happy" if h > 0.55 else "curious" if h > 0.4 else "sad"

    def summary(self):
        bonds = sorted(self.s["bonds"].items(), key=lambda kv: -kv[1])
        people = ", ".join(f"{n} ({self.level(n)})" for n, _ in bonds[:8]) or "no one yet"
        return f"People you know: {people}. Right now: {self.feeling()}"
