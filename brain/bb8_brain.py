"""
BB-8 AI brain v3: follow me, cute mode, find my stuff, read it to me, and it LEARNS.

Runs on your Mac (or a Raspberry Pi 5). It:
  - listens through BB-8's head mic all the time (Whisper, offline),
  - watches through the head camera, spots people (YOLO) and knows faces (OpenCV), offline,
  - follows you at about 1 m, or idles with a personality and moods,
  - asks Claude about photos for "find my ..." and "what does this say?",
  - drives the stock Sphero BB-8 ball over Bluetooth (spherov2),
  - remembers what happens (memory.py), tunes its own following (tuner.py),
    and makes friends (people.py). Everything it learns is in bb8_memory/.

Voice commands (start with "BB-8, ..."):
  follow me / come with me      -> follow mode (follows the person it recognizes)
  stop / stay / wait            -> stop following, stay put
  be cute / let's play          -> cute mode on (default) + a happy spin
  calm down / be quiet          -> cute mode off (no random moves or chirps)
  go to sleep / wake up         -> sleepy mode on / off
  find my <thing>               -> spin, look, roll toward it, say where (remembers spots)
  this is <name> / my name is <name>  -> learn the face in front of it
  forget <name>                 -> delete that person's face and friendship
  who am i / who is this        -> say who it sees
  how was your day / what do you remember / what have you learned -> memory talk
  how are you                   -> its mood
  goodbye / shut down           -> stop and quit the program
  anything else                 -> it takes a photo and answers your question

Setup:  pip install spherov2 bleak anthropic faster-whisper requests ultralytics opencv-python numpy
Auth:   ant auth login   # or set ANTHROPIC_API_KEY
Run:    python bb8_brain.py
Tune:   python bb8_brain.py --calibrate   (stand 1 m in front of BB-8)

Needs head firmware v2 (always-on mic, /audio endpoint).
"""

import base64
import json
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time

import anthropic
import cv2
import numpy as np
import requests

from memory import Memory
from people import FaceID, Persona
from tuner import FollowTuner

# ---------------- EDIT THESE ----------------
HEAD_IP = "192.168.1.57"        # printed by the head on its Serial Monitor
WHISPER_MODEL = "base.en"       # "small.en" hears better but is slower
LISTEN_SECONDS = 3
CAM_ROTATE_180 = False          # True if photos come out upside down
CAM_HFOV_DEG = 66               # camera's horizontal field of view (OV2640 stock lens)
MEMORY_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bb8_memory")

# Follow-me STARTING settings. BB-8 tunes these itself over time (see tuner.py);
# what it's using now is in bb8_memory/memory.json under "tuning".
FOLLOW_DEFAULTS = {
    "TARGET_BOX_H": 0.55,       # person's box height / photo height at ~1 m (run --calibrate)
    "FOLLOW_MAX_SPEED": 70,     # 0-255. Keep it low indoors.
    "SPEED_GAIN": 180,          # how hard it speeds up when you're far
    "TURN_GAIN": 0.6,           # 0-1: how much of the angle error to fix per frame
}
DEADBAND = 0.08                 # ignore tiny left/right offsets (stops wobbling)
LOST_STOP_S = 1.0               # stop if it can't see you for this long
LOST_SEARCH_S = 3.0             # then start looking around
LOST_GIVEUP_S = 15.0            # then give up and go back to idle
FACE_CHECK_S = 2.0              # while following, check WHO it's following this often

# Cute-mode tuning
IDLE_ANIM_EVERY = (20, 60)      # seconds between little moves (more energy = more often)
GREET_AFTER_S = 30              # greet an unknown person if no one was seen for this long
SLEEPY_AFTER_S = 300            # get sleepy after 5 min alone
SCAN_STEPS = 8
# --------------------------------------------

HEAD = f"http://{HEAD_IP}"
WAKE = re.compile(r"\b(bb[\s-]?8|b\.?\s?b\.?\s?(8|eight)|bee\s?bee(\s?eight)?|baby\s?8)\b[,.!]?\s*", re.I)
MODEL = "claude-opus-5-5"


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def decode(jpeg: bytes):
    img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if img is not None and CAM_ROTATE_180:
        img = cv2.rotate(img, cv2.ROTATE_180)
    return img


# ================= head (camera / mic / speaker / LED) =================
class Head:
    def photo(self, size="vga") -> bytes:
        r = requests.get(f"{HEAD}/capture", params={"size": size}, timeout=5)
        r.raise_for_status()
        return r.content

    def audio(self, ms: int) -> bytes:
        r = requests.get(f"{HEAD}/audio", params={"ms": ms}, timeout=5)
        r.raise_for_status()
        return r.content

    def beep(self, kind="happy"):
        try:
            requests.get(f"{HEAD}/beep", params={"type": kind}, timeout=2)
        except requests.RequestException:
            pass

    def led(self, r, g, b):
        try:
            requests.get(f"{HEAD}/led", params={"r": r, "g": g, "b": b}, timeout=2)
        except requests.RequestException:
            pass

    def say(self, text: str):
        print(f"BB-8 says: {text}")
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            path = f.name
        try:
            if sys.platform == "darwin":
                subprocess.run(["say", "-o", path, "--data-format=LEI16@16000", text], check=True)
            else:  # Raspberry Pi / Linux: sudo apt install espeak-ng sox
                subprocess.run(["espeak-ng", "-w", path + ".raw.wav", text], check=True)
                subprocess.run(["sox", path + ".raw.wav", "-r", "16000", "-c", "1", "-b", "16", path], check=True)
                os.unlink(path + ".raw.wav")
            for _ in range(20):                      # wait if it's still saying something else
                with open(path, "rb") as audio:
                    r = requests.post(f"{HEAD}/play", files={"file": ("say.wav", audio, "audio/wav")}, timeout=15)
                if r.status_code != 409:
                    break
                time.sleep(0.5)
        except Exception as e:
            print(f"(could not speak: {e})")
        finally:
            os.unlink(path)


# ================= eyes: people detector =================
class Eyes:
    def __init__(self):
        from ultralytics import YOLO
        print("Loading person detector...")
        self.model = YOLO("yolo11n.pt")             # small and fast; downloads once

    def find_people(self, img):
        """Every person in the photo as (x, h): x = -1 (left) .. +1 (right), h = box height / photo height."""
        if img is None:
            return []
        H, W = img.shape[:2]
        res = self.model(img, classes=[0], conf=0.45, verbose=False)[0]
        return [((x1 + x2) / W - 1.0, (y2 - y1) / H) for x1, y1, x2, y2 in res.boxes.xyxy.tolist()]

    def find_person(self, img):
        people = self.find_people(img)
        return max(people, key=lambda p: p[1]) if people else None


# ================= ears: always-on voice commands =================
def voice_loop(head: Head, commands: queue.Queue, stop: threading.Event):
    from faster_whisper import WhisperModel
    print("Loading speech recognizer...")
    whisper = WhisperModel(WHISPER_MODEL, compute_type="int8")

    def hear(ms):
        wav = head.audio(ms)
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            f.write(wav)
            path = f.name
        try:
            segs, _ = whisper.transcribe(path, language="en", vad_filter=True)
            return " ".join(s.text for s in segs).strip()
        finally:
            os.unlink(path)

    while not stop.is_set():
        time.sleep(LISTEN_SECONDS)
        try:
            text = hear(LISTEN_SECONDS * 1000 + 300)   # small overlap so words aren't cut
        except requests.RequestException:
            time.sleep(2)
            continue
        if not text:
            continue
        print(f"Heard: {text}")
        m = WAKE.search(text)
        if not m:
            continue
        command = text[m.end():].strip(" ,.!?")
        if not command:                                # "BB-8!" ... pause ... command
            head.beep("alert")
            time.sleep(LISTEN_SECONDS)
            try:
                command = hear(LISTEN_SECONDS * 1000).strip(" ,.!?")
            except requests.RequestException:
                continue
        commands.put(command or "hello")


# ================= AI (Claude) =================
client = anthropic.Anthropic()

FIND_SCHEMA = {"type": "object", "additionalProperties": False,
               "required": ["found", "photo_index", "where_short", "spoken_answer"],
               "properties": {"found": {"type": "boolean"}, "photo_index": {"type": "integer"},
                              "where_short": {"type": "string"}, "spoken_answer": {"type": "string"}}}
LOOK_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["spoken_answer"],
               "properties": {"spoken_answer": {"type": "string"}}}

BASE_SYSTEM = ("You are the brain of a small BB-8 home robot companion. Photos come from a low camera "
               "in its head, near floor level. Answers are spoken aloud, so keep them short, friendly "
               "and plain (one or two sentences), in BB-8's warm, playful voice.")


def ask_claude(images, prompt, schema, system=BASE_SYSTEM, memory_context=""):
    content = []
    for i, img in enumerate(images):
        content.append({"type": "text", "text": f"Photo {i}:"})
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                    "data": base64.standard_b64encode(img).decode()}})
    content.append({"type": "text", "text": prompt})
    if memory_context:
        system = system + "\n\nYour memory:\n" + memory_context
    try:
        resp = client.beta.messages.create(
            model=MODEL,
            max_tokens=4000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
            system=system,
            messages=[{"role": "user", "content": content}],
        )
    except anthropic.APIConnectionError:
        print("No internet connection to the AI.")
        return None
    except anthropic.APIStatusError as e:
        print(f"AI error {e.status_code}: {e.message}")
        return None
    if resp.stop_reason == "refusal":
        return None
    text = next((b.text for b in resp.content if b.type == "text"), "")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def ask_text(system, prompt, schema):
    return ask_claude([], prompt, schema, system=system)


# ================= the robot =================
class BB8:
    def __init__(self, api, head: Head, eyes: Eyes, mem: Memory, faces: FaceID):
        self.api, self.head, self.eyes, self.mem, self.faces = api, head, eyes, mem, faces
        self.persona = Persona(mem.data["persona"], log=mem.log)
        self.tuner = FollowTuner(mem.data["tuning"], FOLLOW_DEFAULTS, log=mem.log)
        self.mode = "idle"                 # idle | follow
        self.cute = True
        self.sleepy = False
        self.heading = 0
        self.started = time.time()
        self.last_person = 0.0             # last time anyone was seen
        self.last_turn = 0.0
        self.next_search = 0.0
        self.searching = False
        self.last_face_check = 0.0
        self.target_name = None            # who it's following, if known
        self.track = None                  # (x, h) of the person it's following, last frame
        self.lost_reported = False
        self.next_anim = time.time() + self.persona.anim_interval(*IDLE_ANIM_EVERY)
        self.next_housekeeping = time.time() + 60
        self.api.set_heading(0)

    @property
    def P(self):
        return self.tuner.params           # live follow settings (self-tuned)

    # ---------- motion primitives (all Bluetooth calls happen in this thread) ----------
    def turn_to(self, h):
        self.heading = int(h) % 360
        self.api.set_heading(self.heading)

    def speed(self, v):
        self.api.set_speed(int(clamp(v, 0, 255)))

    def halt(self):
        self.api.set_speed(0)

    def ball_led(self, r, g, b):
        try:
            from spherov2.types import Color
            self.api.set_main_led(Color(r, g, b))
        except Exception:
            pass                            # some BB-8 firmware ignores LED colour

    def mood(self, name):
        colours = {"happy": (0, 120, 255), "follow": (0, 200, 80), "search": (255, 160, 0),
                   "sleepy": (40, 0, 60), "think": (180, 180, 180), "lonely": (90, 40, 160), "off": (0, 0, 0)}
        r, g, b = colours[name]
        self.head.led(r, g, b)
        self.ball_led(r, g, b)

    def resting_mood(self):
        self.mood("happy" if self.persona.s["happiness"] >= 0.4 else "lonely")

    # ---------- cute moves ----------
    def wiggle(self):
        base = self.heading
        for d in (18, -18, 14, -14, 0):
            self.turn_to(base + d)
            time.sleep(0.15)

    def look_around(self):
        base = self.heading
        self.head.beep("curious")
        for d, t in ((-35, 0.7), (35, 0.9), (0, 0.5)):
            self.turn_to(base + d)
            time.sleep(t)

    def nod(self):
        self.speed(35)                      # a tiny push forward, then stop:
        time.sleep(0.25)                    # the ball rocks and the head nods
        self.halt()
        time.sleep(0.4)

    def happy_spin(self):
        self.head.beep("happy")
        base = self.heading
        for k in range(1, 5):
            self.turn_to(base + 90 * k)
            time.sleep(0.25)

    def greet(self, name=None):
        chirp, words, big = self.persona.greeting(name)
        self.mood("happy")
        self.head.beep(chirp)
        self.happy_spin() if big else self.wiggle()
        if words:
            self.head.say(words)
        self.persona.interact(name, 2)
        self.mem.log("greeted", name=name or "someone")

    def fall_asleep(self):
        self.halt()
        self.sleepy = True
        self.mood("sleepy")
        self.head.beep("sleepy")
        self.mem.log("fell_asleep")

    def wake_up(self):
        self.sleepy = False
        self.resting_mood()
        self.head.beep("curious")
        self.nod()
        self.mem.log("woke_up")

    # ---------- who's there ----------
    def who_is_here(self, img=None):
        """Names (or None) of the faces in a fresh full-size photo."""
        if img is None:
            try:
                img = decode(self.head.photo("vga"))
            except requests.RequestException:
                return [], None
        return self.faces.identify(img), img

    # ---------- modes ----------
    def idle_step(self):
        now = time.time()
        if not self.cute:
            time.sleep(0.3)
            return
        try:
            img = decode(self.head.photo("qvga"))
        except requests.RequestException:
            time.sleep(1)
            return
        p = self.eyes.find_person(img)
        if p:
            self.mem.saw_someone()
            if now - self.last_face_check > 4:          # who is it? (needs the bigger photo)
                self.last_face_check = now
                faces, _ = self.who_is_here()
                named = [f["name"] for f in faces if f["name"]]
                for name in named:
                    if self.persona.arrived(name):
                        if self.sleepy:
                            self.wake_up()
                        self.mem.log("seen", name=name)
                        self.greet(name)
                if not named and (self.sleepy or now - self.last_person > GREET_AFTER_S):
                    if self.sleepy:
                        self.wake_up()
                    self.greet(None)
            self.last_person = now
            x, _ = p
            if abs(x) > 0.25 and now - self.last_turn > 1.0:     # turn to look at you
                self.turn_to(self.heading + 0.4 * x * CAM_HFOV_DEG / 2)
                self.last_turn = now
        elif not self.sleepy and now - max(self.last_person, self.started) > SLEEPY_AFTER_S:
            self.persona.cheer(-0.05)                    # a little lonely
            self.fall_asleep()

        if not self.sleepy and now > self.next_anim:
            self.persona.pick_anim({"wiggle": self.wiggle, "look_around": self.look_around,
                                    "nod": self.nod, "happy_spin": self.happy_spin})()
            self.next_anim = now + self.persona.anim_interval(*IDLE_ANIM_EVERY)
        time.sleep(0.4)

    def start_follow(self):
        self.mode = "follow"
        self.sleepy = False
        self.searching = False
        self.lost_reported = False
        self.last_person = time.time()
        faces, _ = self.who_is_here()
        known = [f for f in faces if f["name"]]
        self.target_name = max(known, key=lambda f: f["size"])["name"] if known else None
        self.track = None
        self.last_face_check = time.time()
        self.tuner.start()
        self.mood("follow")
        self.head.beep("happy")
        if self.target_name:
            self.head.say(f"Following you, {self.target_name}!")
            self.persona.interact(self.target_name, 5)
        self.mem.log("follow_start", name=self.target_name or "someone")

    def stop_follow(self, sad=False):
        if self.mode == "follow":
            said = self.tuner.end()
            self.mem.log("follow_stop", name=self.target_name or "someone", gave_up=sad)
            self.mem.save()
            if said:
                self.head.say(said)
        self.mode = "idle"
        self.halt()
        self.resting_mood()
        self.head.beep("sad" if sad else "alert")

    def pick_target(self, people, img):
        """Which person box is the one we're following?"""
        if not people:
            return None
        # every few seconds, use faces to re-find the right person
        if img is not None and self.target_name:
            for f in self.faces.identify(img):
                if f["name"] == self.target_name:
                    return min(people, key=lambda p: abs(p[0] - f["x"]))
        if self.track:                      # otherwise: whoever is closest to where they just were
            tx, th = self.track
            return min(people, key=lambda p: abs(p[0] - tx) + 2 * abs(p[1] - th))
        return max(people, key=lambda p: p[1])

    def follow_step(self):
        now = time.time()
        face_frame = self.target_name and now - self.last_face_check > FACE_CHECK_S
        try:
            img = decode(self.head.photo("vga" if face_frame else "qvga"))
        except requests.RequestException:
            self.halt()                     # can't see = don't move
            time.sleep(0.5)
            return
        if face_frame:
            self.last_face_check = now
        p = self.pick_target(self.eyes.find_people(img), img if face_frame else None)
        P = self.P

        if p:
            x, h = p
            self.track = p
            self.last_person = now
            self.lost_reported = False
            self.tuner.frame(h)
            if self.searching:
                self.searching = False
                self.mood("follow")
                self.head.beep("happy")
            # steer: turn part of the way toward you (rate-limited so it doesn't overshoot)
            if abs(x) > DEADBAND and now - self.last_turn > 0.25:
                self.turn_to(self.heading + P["TURN_GAIN"] * x * CAM_HFOV_DEG / 2)
                self.tuner.turned(1 if x > 0 else -1)
                self.last_turn = now
            # distance: small box = far away = go faster; big box = close = stop
            err = P["TARGET_BOX_H"] - h
            v = clamp(P["SPEED_GAIN"] * err, 0, P["FOLLOW_MAX_SPEED"]) if err > 0.05 else 0
            if abs(x) > 0.5:
                v *= 0.4                    # mostly turn first when you're off to the side
            self.speed(v)
            return

        lost = now - self.last_person
        if lost > LOST_STOP_S:
            self.halt()
            if not self.lost_reported:
                self.lost_reported = True
                if self.track:
                    self.tuner.lost(*self.track)
                self.mem.log("lost_person", name=self.target_name or "someone",
                             last_x=round(self.track[0], 2) if self.track else None)
        if lost > LOST_GIVEUP_S:
            print("Lost the person, giving up.")
            self.head.say("I lost you.")
            self.persona.cheer(-0.05)
            self.stop_follow(sad=True)
        elif lost > LOST_SEARCH_S and now > self.next_search:
            if not self.searching:
                self.searching = True
                self.mood("search")
                self.head.beep("curious")
            self.turn_to(self.heading + 40)  # look around in 40° steps
            self.next_search = now + 1.2

    # ---------- AI skills (with memory) ----------
    def memory_context(self):
        return self.mem.context(self.persona.summary())

    def find_item(self, item):
        self.halt()
        self.mood("think")
        self.head.beep("thinking")
        hints = self.mem.item_hints(item)
        if hints:
            self.head.say(f"Last time your {item} were {hints[0]}. Let me look." if item.endswith("s")
                          else f"Last time your {item} was {hints[0]}. Let me look.")
        else:
            self.head.say(f"Looking for your {item}.")
        start, step, shots = self.heading, 360 // SCAN_STEPS, []
        for i in range(SCAN_STEPS):
            self.turn_to(start + i * step)
            time.sleep(0.9)
            shots.append(self.head.photo("vga"))
        hint_text = (" Places it has been found before, most recent first: " + "; ".join(hints) + ". "
                     "Check those spots carefully first.") if hints else ""
        result = ask_claude(
            shots,
            f"These {SCAN_STEPS} photos were taken while turning in a full circle, {step} degrees apart. "
            f"Which photo shows the user's {item}?{hint_text} If several, choose the clearest. If it isn't "
            "visible, set found=false and photo_index=-1. where_short: 2-6 words naming the spot, like "
            "'on the couch' or 'under the desk' (empty if not found). In spoken_answer, say where it is "
            "using nearby things.",
            FIND_SCHEMA, memory_context=self.memory_context())
        found = bool(result and result["found"] and 0 <= result["photo_index"] < SCAN_STEPS)
        self.mem.log("find", item=item, found=found, where=result["where_short"] if found else "")
        if found:
            if result["where_short"].strip():
                self.mem.remember_item(item, result["where_short"].strip())
            self.turn_to(start + result["photo_index"] * step)
            time.sleep(0.5)
            self.speed(60)
            time.sleep(1.2)
            self.halt()
            self.mood("happy")
            self.head.beep("happy")
            self.head.say(result["spoken_answer"])
            self.persona.cheer(0.05)
        else:
            self.turn_to(start)
            self.head.beep("sad")
            self.head.say(result["spoken_answer"] if result else "Sorry, my brain isn't answering right now.")
            self.resting_mood()

    def look_and_answer(self, question):
        self.halt()
        self.mood("think")
        self.head.beep("thinking")
        result = ask_claude(
            [self.head.photo("vga")],
            f"The user asked: \"{question}\". They may be holding something up to the camera (a label, "
            "a letter, medicine, food). Answer from what you can see and what you remember. If text is "
            "too small or blurry, ask them to hold it closer. For medicine, read the label exactly and "
            "suggest checking with a pharmacist if unsure.",
            LOOK_SCHEMA, memory_context=self.memory_context())
        self.mem.log("question", text=question[:80])
        self.head.say(result["spoken_answer"] if result else "Sorry, I couldn't see that clearly.")
        self.resting_mood()

    def memory_talk(self, question):
        self.halt()
        self.mood("think")
        today = self.mem.describe(self.mem.events_since(time.time() - 18 * 3600, limit=150))
        result = ask_text(
            BASE_SYSTEM + "\n\nYour memory:\n" + self.memory_context(),
            f"The user asked: \"{question}\".\nWhat happened today:\n{today or '(nothing logged yet)'}\n\n"
            f"How your following is improving: {self.tuner.summary()}\n\n"
            "Answer from your memory, like a friendly little robot telling about its day.",
            LOOK_SCHEMA)
        self.head.say(result["spoken_answer"] if result else "Hmm, my memory is a bit fuzzy right now.")
        self.resting_mood()

    def enroll(self, name):
        self.halt()
        self.head.beep("curious")
        self.head.say(f"Nice to meet you, {name}! Look at my eye for a moment.")
        imgs = []
        for _ in range(5):
            time.sleep(0.6)
            try:
                imgs.append(decode(self.head.photo("vga")))
            except requests.RequestException:
                pass
        if self.faces.enroll(name, [i for i in imgs if i is not None]):
            self.persona.interact(name, 10)
            self.persona.arrived(name)
            self.mem.log("met", name=name)
            self.mem.save()
            self.head.beep("happy")
            self.head.say(f"Got it. I'll remember you, {name}.")
        else:
            self.head.beep("sad")
            self.head.say("I couldn't see one face clearly. Come a little closer and try again.")

    def forget(self, name):
        gone = self.faces.forget(name)
        self.persona.forget(name)
        self.mem.log("forgot", name=name)
        self.mem.save()
        self.head.say(f"Okay, I forgot {name}." if gone else f"I don't know anyone called {name}.")

    def who(self):
        faces, _ = self.who_is_here()
        names = [f["name"] for f in faces if f["name"]]
        if names:
            self.head.say(" and ".join(f"{n}, my {self.persona.level(n)}" for n in names) + "!")
        elif faces:
            self.head.say("I don't know you yet. Say: BB-8, this is, and then your name.")
        else:
            self.head.say("I can't see anyone's face right now.")

    # ---------- commands ----------
    def handle(self, command):
        cmd = command.lower().strip(" .!?")
        print(f"Command: {cmd}")
        self.persona.interact(self.persona.recent_person(), 1)   # talking to it makes it happier
        self.mem.log("command", text=cmd[:60])
        if re.search(r"\b(goodbye|shut down|power off)\b", cmd):
            self.stop_follow()
            self.head.beep("sad")
            self.head.say("Bye bye.")
            raise KeyboardInterrupt
        if m := re.search(r"\b(?:this is|my name is|remember me as)\s+([a-z][a-z'-]{1,20})", cmd):
            self.enroll(m.group(1).capitalize())
        elif m := re.search(r"\bforget\s+(?:about\s+)?([a-z][a-z'-]{1,20})", cmd):
            self.forget(m.group(1).capitalize())
        elif re.search(r"\b(who am i|who is this|who'?s this|do you know me)\b", cmd):
            self.who()
        elif re.search(r"\b(how was your day|what do you remember|what have you learned|do you remember)\b", cmd):
            self.memory_talk(command)
        elif re.search(r"\bhow are you\b", cmd):
            self.head.say(self.persona.feeling())
        elif re.search(r"\b(follow|come with|come along)\b", cmd):
            self.start_follow()
        elif re.search(r"\b(stop|stay|wait|halt|freeze)\b", cmd):
            self.stop_follow()
        elif re.search(r"\b(go to sleep|sleep|nap)\b", cmd):
            self.stop_follow()
            self.fall_asleep()
        elif re.search(r"\b(wake up|good morning)\b", cmd):
            self.wake_up()
        elif re.search(r"\b(be cute|let'?s play|play)\b", cmd):
            self.cute = True
            self.persona.cheer(0.1)
            self.happy_spin()
        elif re.search(r"\b(calm down|be quiet|quiet|settle down)\b", cmd):
            self.cute = False
            self.head.beep("sad")
        elif m := re.search(r"\b(?:find|where(?:'s| is| are)|look for)\s+(?:my|the)?\s*(.+)", cmd):
            was = self.mode
            if was == "follow":
                self.stop_follow()
            self.find_item(m.group(1).strip())
            if was == "follow":
                self.start_follow()
        elif cmd in ("hello", "hi", "hey"):
            self.greet(self.persona.recent_person())
        else:
            self.look_and_answer(command)

    def housekeeping(self):
        """Every minute: update moods, save memory, and reflect once a day while idle."""
        self.persona.tick(active=self.mode == "follow", sleeping=self.sleepy)
        self.mem.save()
        if self.mode == "idle" and self.mem.maybe_reflect(ask_text, self.persona.summary()):
            print("New lessons:", *self.mem.data["lessons"], sep="\n  - ")
        self.next_housekeeping = time.time() + 60

    def run(self, commands: queue.Queue):
        self.resting_mood()
        self.head.beep("happy")
        print("Ready! Try: 'BB-8, this is <your name>', 'BB-8, follow me', 'BB-8, find my keys'.")
        while True:
            try:
                self.handle(commands.get_nowait())
            except queue.Empty:
                pass
            if time.time() > self.next_housekeeping:
                self.housekeeping()
            if self.mode == "follow":
                self.follow_step()
            else:
                self.idle_step()


# ================= calibration =================
def calibrate():
    """Stand about 1 m in front of BB-8. The number it prints is your TARGET_BOX_H."""
    head, eyes = Head(), Eyes()
    print("Stand about 1 m in front of BB-8's eye. Ctrl+C to stop.")
    while True:
        p = eyes.find_person(decode(head.photo("qvga")))
        print("no person seen" if not p else f"x offset {p[0]:+.2f}   box height {p[1]:.2f}")
        time.sleep(0.3)


def main():
    from spherov2 import scanner
    from spherov2.sphero_edu import SpheroEduAPI

    mem = Memory(MEMORY_DIR)
    head, eyes, faces = Head(), Eyes(), FaceID(MEMORY_DIR)
    commands, stop = queue.Queue(), threading.Event()
    threading.Thread(target=voice_loop, args=(head, commands, stop), daemon=True).start()

    print("Searching for BB-8 over Bluetooth (take it off the charger, give it a shake)...")
    toy = scanner.find_BB8()
    with SpheroEduAPI(toy) as api:
        bot = BB8(api, head, eyes, mem, faces)
        mem.log("started")
        try:
            bot.run(commands)
        finally:
            stop.set()
            api.set_speed(0)
            if bot.mode == "follow":
                bot.tuner.end()
            mem.log("stopped")
            mem.save()


if __name__ == "__main__":
    try:
        calibrate() if "--calibrate" in sys.argv else main()
    except KeyboardInterrupt:
        print("Bye!")
