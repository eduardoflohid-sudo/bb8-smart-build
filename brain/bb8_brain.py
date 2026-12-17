"""
BB-8 AI brain v4: follow me, cute mode, find my stuff, read it for me, and it LEARNS.

Like the real BB-8, it never talks. It understands you, and answers with droid beeps
(droidspeak.py) and body language: nods, head shakes, wiggles, backing away, spins.
When words are really needed (where your keys are, what a label says), they appear on the
translator page (translator.py), like subtitles in the films.

Runs on your Mac (or a Raspberry Pi 5). It:
  - listens through BB-8's head mic all the time (Whisper, offline),
  - watches through the head camera, spots people (YOLO) and knows faces (OpenCV), offline,
  - follows you at about 1 m, or idles with a personality and moods,
  - asks Claude about photos for "find my ..." and "what does this say?"
    (answers come back as an emotion + gesture + a translation for the translator page),
  - drives the stock Sphero BB-8 ball over Bluetooth (spherov2),
  - remembers what happens (memory.py), tunes its own following (tuner.py),
    and makes friends (people.py). Everything it learns is in bb8_memory/.

Voice commands (start with "BB-8, ..."):
  follow me / come with me      -> follow mode (follows the person it recognizes)
  stop / stay / wait            -> stop following, stay put
  be cute / let's play          -> cute mode on (default) + a happy spin
  calm down / be quiet          -> cute mode off (no random moves or chirps)
  go to sleep / wake up         -> sleepy mode on / off
  find my <thing>               -> spin, look, roll toward it and beep (remembers spots)
  this is <name> / my name is <name>  -> learn the face in front of it
  forget <name>                 -> delete that person's face and friendship
  who am i / who is this        -> happy beeps if it knows you (names on the translator)
  how was your day / what do you remember / what have you learned -> memory (on the translator)
  how are you                   -> its mood, in beeps and moves
  goodbye / shut down           -> stop and quit the program
  anything else                 -> takes a photo; beeps + gestures, words on the translator

Setup:  pip install spherov2 bleak anthropic faster-whisper requests ultralytics opencv-python numpy
Auth:   ant auth login   # or set ANTHROPIC_API_KEY
Run:    python bb8_brain.py          then open http://localhost:8088 (the translator)
Sounds: python droidspeak.py         (hear every emotion on your Mac)
Tune:   python bb8_brain.py --calibrate   (stand 1 m in front of BB-8)

Needs head firmware v2 (always-on mic, /audio endpoint).
"""

import base64
import json
import os
import queue
import random
import re
import sys
import tempfile
import threading
import time

import anthropic
import cv2
import numpy as np
import requests

import droidspeak
from memory import Memory
from people import FaceID, Persona
from translator import Translator
from tuner import FollowTuner

# ---------------- EDIT THESE ----------------
HEAD_IP = "192.168.1.57"        # printed by the head on its Serial Monitor
WHISPER_MODEL = "base.en"       # "small.en" hears better but is slower
LISTEN_SECONDS = 3
CAM_ROTATE_180 = False          # True if photos come out upside down
CAM_HFOV_DEG = 66               # camera's horizontal field of view (OV2640 stock lens)
SUBTITLES = True                # translator page on/off (False = beeps and moves only)
TRANSLATOR_HOST = "127.0.0.1"   # "0.0.0.0" to read it on your phone (anyone on your Wi-Fi can)
TRANSLATOR_PORT = 8088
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

    def droid(self, emotion="happy", syllables=None):
        """Play a fresh droid phrase (made on this computer) through the head speaker."""
        try:
            wav = droidspeak.phrase(emotion, syllables)
            for _ in range(10):                     # wait if it's still beeping something else
                r = requests.post(f"{HEAD}/play", files={"file": ("bb8.wav", wav, "audio/wav")}, timeout=5)
                if r.status_code != 409:
                    return
                time.sleep(0.3)
        except Exception as e:
            print(f"(droid sound failed: {e})")
        self.beep(BEEP_FALLBACK.get(emotion, "happy"))   # the head's built-in beeps still work


BEEP_FALLBACK = {"excited": "happy", "proud": "happy", "love": "happy", "yes": "happy", "scared": "alert",
                 "no": "sad", "sad": "sad", "sleepy": "sleepy", "curious": "curious", "thinking": "thinking",
                 "alert": "alert", "happy": "happy"}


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

EMOTION_NAMES = ["happy", "excited", "curious", "sad", "scared", "proud", "love", "thinking"]
GESTURES = ["none", "yes", "no", "shrug"]
FIND_SCHEMA = {"type": "object", "additionalProperties": False,
               "required": ["found", "photo_index", "where_short", "translation"],
               "properties": {"found": {"type": "boolean"}, "photo_index": {"type": "integer"},
                              "where_short": {"type": "string"}, "translation": {"type": "string"}}}
LOOK_SCHEMA = {"type": "object", "additionalProperties": False,
               "required": ["emotion", "gesture", "translation"],
               "properties": {"emotion": {"type": "string", "enum": EMOTION_NAMES},
                              "gesture": {"type": "string", "enum": GESTURES},
                              "translation": {"type": "string"}}}

BASE_SYSTEM = ("You are the brain of a small BB-8 home robot companion. Photos come from a low camera "
               "in its head, near floor level. Like BB-8 in the films, it never speaks words: it "
               "understands English but answers only with droid beeps and body language. You choose "
               "the feeling its beeps carry and, if any, a gesture (yes = nod, no = head shake, shrug "
               "= not sure). 'translation' is the subtitle on its owner's translator screen: what the "
               "beeps mean, short and plain (one or two sentences), in BB-8's brave, loyal, playful "
               "character. When asked to read something, put the exact text in the translation.")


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
    def __init__(self, api, head: Head, eyes: Eyes, mem: Memory, faces: FaceID, translator=None):
        self.api, self.head, self.eyes, self.mem, self.faces = api, head, eyes, mem, faces
        self.translator = translator or Translator(enabled=False)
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

    # ---------- BB-8's "voice": beeps + body language + translator ----------
    def react(self, emotion, text=None, gesture=None, move=True):
        """Beep with this feeling, show what it means on the translator, and act it out."""
        syl = droidspeak.syllables_for(text, emotion)
        self.translator.show(emotion, text, syl)
        self.head.droid(emotion, syl)
        if not move:
            return
        acts = {"yes": self.nod, "no": self.shake_no, "shrug": self.shrug}
        if gesture and gesture != "none":
            acts.get(gesture, lambda: None)()
        else:
            {"happy": self.wiggle, "excited": self.bounce, "curious": self.tilt, "sad": self.droop,
             "scared": self.back_away, "proud": self.happy_spin, "love": self.wiggle,
             "yes": self.nod, "no": self.shake_no}.get(emotion, lambda: None)()

    def back(self, v, t):
        """Roll backwards a little (BB-8 keeps facing you)."""
        try:
            self.api.set_speed(-int(v))
        except Exception:
            return
        time.sleep(t)
        self.halt()

    def shake_no(self):
        base = self.heading
        for d in (-22, 22, -16, 16, 0):
            self.turn_to(base + d)
            time.sleep(0.12)

    def shrug(self):
        base = self.heading
        for d, t in ((-12, 0.3), (12, 0.35), (0, 0.2)):
            self.turn_to(base + d)
            time.sleep(t)

    def tilt(self):
        """The curious head tilt: a small slow turn and a tiny lean forward."""
        self.turn_to(self.heading + random.choice((-15, 15)))
        self.speed(25)
        time.sleep(0.3)
        self.halt()
        time.sleep(0.6)

    def bounce(self):
        """Excited: quick little rocks back and forth, so the head bobs."""
        for _ in range(2):
            self.speed(45)
            time.sleep(0.15)
            self.back(45, 0.15)

    def droop(self):
        """Sad: roll back slowly, as if hanging its head."""
        self.back(25, 0.6)
        time.sleep(0.4)

    def back_away(self):
        """Scared or startled: a quick roll backwards."""
        self.back(70, 0.4)

    # ---------- cute moves ----------
    def wiggle(self):
        base = self.heading
        for d in (18, -18, 14, -14, 0):
            self.turn_to(base + d)
            time.sleep(0.15)

    def look_around(self):
        base = self.heading
        self.head.droid("curious")
        for d, t in ((-35, 0.7), (35, 0.9), (0, 0.5)):
            self.turn_to(base + d)
            time.sleep(t)

    def nod(self):
        self.speed(35)                      # a tiny push forward, then stop:
        time.sleep(0.25)                    # the ball rocks and the head nods
        self.halt()
        time.sleep(0.4)

    def happy_spin(self):
        self.head.droid("excited")
        base = self.heading
        for k in range(1, 5):
            self.turn_to(base + 90 * k)
            time.sleep(0.25)

    def greet(self, name=None):
        chirp, words, big = self.persona.greeting(name)
        self.mood("happy")
        self.react("excited" if big else chirp, words, move=False)
        self.happy_spin() if big else self.wiggle()
        self.persona.interact(name, 2)
        self.mem.log("greeted", name=name or "someone")

    def fall_asleep(self):
        self.halt()
        self.sleepy = True
        self.mood("sleepy")
        self.react("sleepy", move=False)
        self.mem.log("fell_asleep")

    def wake_up(self):
        self.sleepy = False
        self.resting_mood()
        self.react("curious", gesture="yes")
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
        self.react("happy", f"Following you, {self.target_name}!" if self.target_name else "Following you!",
                   gesture="yes")
        if self.target_name:
            self.persona.interact(self.target_name, 5)
        self.mem.log("follow_start", name=self.target_name or "someone")

    def stop_follow(self, sad=False):
        said = None
        was_following = self.mode == "follow"
        if was_following:
            said = self.tuner.end()
            self.mem.log("follow_stop", name=self.target_name or "someone", gave_up=sad)
            self.mem.save()
        self.mode = "idle"
        self.halt()
        self.resting_mood()
        if was_following and not sad:
            self.react("yes", move=False)              # "okay!" (a sad stop already beeped)
        if said:
            self.react("proud", said)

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
                self.react("excited", "There you are!", move=False)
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
            self.react("sad", "I lost you.")
            self.persona.cheer(-0.05)
            self.stop_follow(sad=True)
        elif lost > LOST_SEARCH_S and now > self.next_search:
            if not self.searching:
                self.searching = True
                self.mood("search")
                self.react("curious", "Where did you go?", move=False)
            self.turn_to(self.heading + 40)  # look around in 40° steps
            self.next_search = now + 1.2

    # ---------- AI skills (with memory) ----------
    def memory_context(self):
        return self.mem.context(self.persona.summary())

    def find_item(self, item):
        self.halt()
        self.mood("think")
        hints = self.mem.item_hints(item)
        if hints:
            self.react("curious", f"Last time your {item} were {hints[0]}. Let me look." if item.endswith("s")
                       else f"Last time your {item} was {hints[0]}. Let me look.", gesture="yes")
        else:
            self.react("curious", f"Looking for your {item}.", gesture="yes")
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
            "'on the couch' or 'under the desk' (empty if not found). In translation, say where it is "
            "using nearby things (or that you couldn't spot it).",
            FIND_SCHEMA, memory_context=self.memory_context())
        found = bool(result and result["found"] and 0 <= result["photo_index"] < SCAN_STEPS)
        self.mem.log("find", item=item, found=found, where=result["where_short"] if found else "")
        if found:
            if result["where_short"].strip():
                self.mem.remember_item(item, result["where_short"].strip())
            self.turn_to(start + result["photo_index"] * step)   # face it, roll toward it: "there!"
            time.sleep(0.5)
            self.speed(60)
            time.sleep(1.2)
            self.halt()
            self.mood("happy")
            self.react("excited", result["translation"], move=False)
            self.bounce()
            self.persona.cheer(0.05)
        else:
            self.turn_to(start)
            if result:
                self.react("sad", result["translation"], gesture="no")
            else:
                self.react("sad", "My brain isn't answering right now.", gesture="shrug")
            self.resting_mood()

    def look_and_answer(self, question):
        self.halt()
        self.mood("think")
        self.react("thinking", move=False)
        result = ask_claude(
            [self.head.photo("vga")],
            f"The user asked: \"{question}\". They may be holding something up to the camera (a label, "
            "a letter, medicine, food). Answer from what you can see and what you remember. If text is "
            "too small or blurry, ask them to hold it closer. For medicine, read the label exactly and "
            "suggest checking with a pharmacist if unsure.",
            LOOK_SCHEMA, memory_context=self.memory_context())
        self.mem.log("question", text=question[:80])
        self.answer(result, "I couldn't see that clearly.")
        self.resting_mood()

    def memory_talk(self, question):
        self.halt()
        self.mood("think")
        today = self.mem.describe(self.mem.events_since(time.time() - 18 * 3600, limit=150))
        result = ask_text(
            BASE_SYSTEM + "\n\nYour memory:\n" + self.memory_context(),
            f"The user asked: \"{question}\".\nWhat happened today:\n{today or '(nothing logged yet)'}\n\n"
            f"How your following is improving: {self.tuner.summary()}\n\n"
            "Answer from your memory, like a friendly little droid beeping about its day.",
            LOOK_SCHEMA)
        self.answer(result, "My memory is a bit fuzzy right now.")
        self.resting_mood()

    def answer(self, result, fallback):
        if result:
            self.react(result["emotion"], result["translation"], gesture=result["gesture"])
        else:
            self.react("sad", fallback, gesture="shrug")

    def enroll(self, name):
        self.halt()
        self.react("curious", f"Nice to meet you, {name}! Look at my eye for a moment.")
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
            self.react("excited", f"Got it. I'll remember you, {name}.")
        else:
            self.react("sad", "I couldn't see one face clearly. Come a little closer and try again.",
                       gesture="no")

    def forget(self, name):
        gone = self.faces.forget(name)
        self.persona.forget(name)
        self.mem.log("forgot", name=name)
        self.mem.save()
        if gone:
            self.react("sad", f"Okay, I forgot {name}.", gesture="yes")
        else:
            self.react("curious", f"I don't know anyone called {name}.", gesture="no")

    def who(self):
        faces, _ = self.who_is_here()
        names = [f["name"] for f in faces if f["name"]]
        if names:
            best = max(self.persona.bond(n) for n in names)
            self.react("love" if best >= 70 else "happy",
                       " and ".join(f"{n}, my {self.persona.level(n)}" for n in names) + "!")
        elif faces:
            self.react("curious", "I don't know you yet. Say: BB-8, this is, and then your name.", gesture="no")
        else:
            self.react("curious", "I can't see anyone's face right now.", gesture="shrug")

    # ---------- commands ----------
    def handle(self, command):
        cmd = command.lower().strip(" .!?")
        print(f"Command: {cmd}")
        self.persona.interact(self.persona.recent_person(), 1)   # talking to it makes it happier
        self.mem.log("command", text=cmd[:60])
        if re.search(r"\b(goodbye|shut down|power off)\b", cmd):
            self.stop_follow()
            self.react("sleepy", "Bye bye.", move=False)
            time.sleep(1.5)                              # let the beeps finish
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
            self.react(self.persona.emotion(), self.persona.feeling())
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
            self.react("sad", "Okay. I'll be calm.", move=False)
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
        self.react("excited", "Hi! I'm awake.", move=False)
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
    translator = Translator(TRANSLATOR_HOST, TRANSLATOR_PORT, enabled=SUBTITLES)
    commands, stop = queue.Queue(), threading.Event()
    threading.Thread(target=voice_loop, args=(head, commands, stop), daemon=True).start()

    print("Searching for BB-8 over Bluetooth (take it off the charger, give it a shake)...")
    toy = scanner.find_BB8()
    with SpheroEduAPI(toy) as api:
        bot = BB8(api, head, eyes, mem, faces, translator)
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
