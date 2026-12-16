"""
BB-8 AI brain v2: follow me, cute mode, find my stuff, read it to me.

Runs on your Mac (or a Raspberry Pi 5). It:
  - listens through BB-8's head mic all the time (Whisper, offline),
  - watches through the head camera and spots people (YOLO, offline),
  - follows you at about 1 m, or idles with a little personality,
  - asks Claude about photos for "find my ..." and "what does this say?",
  - drives the stock Sphero BB-8 ball over Bluetooth (spherov2).

Voice commands (start with "BB-8, ..."):
  follow me / come with me      -> follow mode
  stop / stay / wait            -> stop following, stay put
  be cute / let's play          -> cute mode on (default) + a happy spin
  calm down / be quiet          -> cute mode off (no random moves or chirps)
  go to sleep / wake up         -> sleepy mode on / off
  find my <thing>               -> spin, look, roll toward it, say where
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
import random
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

# ---------------- EDIT THESE ----------------
HEAD_IP = "192.168.1.57"        # printed by the head on its Serial Monitor
WHISPER_MODEL = "base.en"       # "small.en" hears better but is slower
LISTEN_SECONDS = 3
CAM_ROTATE_180 = False          # True if photos come out upside down
CAM_HFOV_DEG = 66               # camera's horizontal field of view (OV2640 stock lens)

# Follow-me tuning (run --calibrate to set TARGET_BOX_H)
TARGET_BOX_H = 0.55             # person's box height / photo height at ~1 m
FOLLOW_MAX_SPEED = 70           # 0-255. Keep it low indoors.
SPEED_GAIN = 180                # how hard it speeds up when you're far
TURN_GAIN = 0.6                 # 0-1: how much of the angle error to fix per frame
DEADBAND = 0.08                 # ignore tiny left/right offsets (stops wobbling)
LOST_STOP_S = 1.0               # stop if it can't see you for this long
LOST_SEARCH_S = 3.0             # then start looking around
LOST_GIVEUP_S = 15.0            # then give up and go back to idle

# Cute-mode tuning
IDLE_ANIM_EVERY = (20, 60)      # seconds between random little moves
GREET_AFTER_S = 30              # greet you if it hasn't seen anyone for this long
SLEEPY_AFTER_S = 300            # get sleepy after 5 min alone
SCAN_STEPS = 8
# --------------------------------------------

HEAD = f"http://{HEAD_IP}"
WAKE = re.compile(r"\b(bb[\s-]?8|b\.?\s?b\.?\s?(8|eight)|bee\s?bee(\s?eight)?|baby\s?8)\b[,.!]?\s*", re.I)
MODEL = "claude-opus-5-5"


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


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


# ================= eyes: person detector =================
class Eyes:
    def __init__(self):
        from ultralytics import YOLO
        print("Loading person detector...")
        self.model = YOLO("yolo11n.pt")             # small and fast; downloads once

    def find_person(self, jpeg: bytes):
        """Returns (x, h) for the biggest person: x = -1 (left) .. +1 (right),
        h = box height as a fraction of the photo. None if nobody is seen."""
        img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            return None
        if CAM_ROTATE_180:
            img = cv2.rotate(img, cv2.ROTATE_180)
        H, W = img.shape[:2]
        res = self.model(img, classes=[0], conf=0.45, verbose=False)[0]
        best = None
        for x1, y1, x2, y2 in res.boxes.xyxy.tolist():
            h = (y2 - y1) / H
            if best is None or h > best[1]:
                best = ((x1 + x2) / W - 1.0, h)
        return best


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


# ================= AI (Claude) for find / read =================
client = anthropic.Anthropic()

FIND_SCHEMA = {"type": "object", "additionalProperties": False,
               "required": ["found", "photo_index", "spoken_answer"],
               "properties": {"found": {"type": "boolean"}, "photo_index": {"type": "integer"},
                              "spoken_answer": {"type": "string"}}}
LOOK_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["spoken_answer"],
               "properties": {"spoken_answer": {"type": "string"}}}


def ask_claude(images, prompt, schema):
    content = []
    for i, img in enumerate(images):
        content.append({"type": "text", "text": f"Photo {i}:"})
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                    "data": base64.standard_b64encode(img).decode()}})
    content.append({"type": "text", "text": prompt})
    try:
        resp = client.beta.messages.create(
            model=MODEL,
            max_tokens=4000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
            system=("You are the brain of a small BB-8 home helper robot. Photos come from "
                    "a low camera in its head, near floor level. Answers are spoken aloud, "
                    "so keep them short, friendly and plain (one or two sentences)."),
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


# ================= the robot =================
class BB8:
    def __init__(self, api, head: Head, eyes: Eyes):
        self.api, self.head, self.eyes = api, head, eyes
        self.mode = "idle"                 # idle | follow
        self.cute = True
        self.sleepy = False
        self.heading = 0
        self.started = time.time()
        self.last_person = 0.0             # last time anyone was seen
        self.last_turn = 0.0
        self.next_search = 0.0
        self.searching = False
        self.next_anim = time.time() + random.uniform(*IDLE_ANIM_EVERY)
        self.api.set_heading(0)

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
                   "sleepy": (40, 0, 60), "think": (180, 180, 180), "off": (0, 0, 0)}
        r, g, b = colours[name]
        self.head.led(r, g, b)
        self.ball_led(r, g, b)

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

    def greet(self):
        self.mood("happy")
        self.head.beep("happy")
        self.wiggle()
        if random.random() < 0.3:
            self.head.say(random.choice(["Hi!", "Oh, hello!", "There you are!"]))

    def fall_asleep(self):
        self.halt()
        self.sleepy = True
        self.mood("sleepy")
        self.head.beep("sleepy")

    def wake_up(self):
        self.sleepy = False
        self.mood("happy")
        self.head.beep("curious")
        self.nod()

    # ---------- modes ----------
    def idle_step(self):
        now = time.time()
        if not self.cute:
            time.sleep(0.3)
            return
        try:
            p = self.eyes.find_person(self.head.photo("qvga"))
        except requests.RequestException:
            time.sleep(1)
            return
        if p:
            if self.sleepy or now - self.last_person > GREET_AFTER_S:
                if self.sleepy:
                    self.wake_up()
                self.greet()
            self.last_person = now
            x, _ = p
            if abs(x) > 0.25 and now - self.last_turn > 1.0:     # turn to look at you
                self.turn_to(self.heading + 0.4 * x * CAM_HFOV_DEG / 2)
                self.last_turn = now
        elif not self.sleepy and now - max(self.last_person, self.started) > SLEEPY_AFTER_S:
            self.fall_asleep()

        if not self.sleepy and now > self.next_anim:
            random.choice([self.wiggle, self.look_around, self.nod, self.happy_spin])()
            self.next_anim = now + random.uniform(*IDLE_ANIM_EVERY)
        time.sleep(0.4)

    def start_follow(self):
        self.mode = "follow"
        self.sleepy = False
        self.searching = False
        self.last_person = time.time()
        self.mood("follow")
        self.head.beep("happy")

    def stop_follow(self, sad=False):
        self.mode = "idle"
        self.halt()
        self.mood("happy")
        self.head.beep("sad" if sad else "alert")

    def follow_step(self):
        now = time.time()
        try:
            p = self.eyes.find_person(self.head.photo("qvga"))
        except requests.RequestException:
            self.halt()                     # can't see = don't move
            time.sleep(0.5)
            return

        if p:
            x, h = p
            self.last_person = now
            if self.searching:
                self.searching = False
                self.mood("follow")
                self.head.beep("happy")
            # steer: turn part of the way toward you (rate-limited so it doesn't overshoot)
            if abs(x) > DEADBAND and now - self.last_turn > 0.25:
                self.turn_to(self.heading + TURN_GAIN * x * CAM_HFOV_DEG / 2)
                self.last_turn = now
            # distance: small box = far away = go faster; big box = close = stop
            err = TARGET_BOX_H - h
            v = clamp(SPEED_GAIN * err, 0, FOLLOW_MAX_SPEED) if err > 0.05 else 0
            if abs(x) > 0.5:
                v *= 0.4                    # mostly turn first when you're off to the side
            self.speed(v)
            return

        lost = now - self.last_person
        if lost > LOST_STOP_S:
            self.halt()
        if lost > LOST_GIVEUP_S:
            print("Lost the person, giving up.")
            self.head.say("I lost you.")
            self.stop_follow(sad=True)
        elif lost > LOST_SEARCH_S and now > self.next_search:
            if not self.searching:
                self.searching = True
                self.mood("search")
                self.head.beep("curious")
            self.turn_to(self.heading + 40)  # look around in 40° steps
            self.next_search = now + 1.2

    # ---------- AI skills ----------
    def find_item(self, item):
        self.halt()
        self.mood("think")
        self.head.beep("thinking")
        self.head.say(f"Looking for your {item}.")
        start, step, shots = self.heading, 360 // SCAN_STEPS, []
        for i in range(SCAN_STEPS):
            self.turn_to(start + i * step)
            time.sleep(0.9)
            shots.append(self.head.photo("vga"))
        result = ask_claude(
            shots,
            f"These {SCAN_STEPS} photos were taken while turning in a full circle, {step} degrees apart. "
            f"Which photo shows the user's {item}? If several, choose the clearest. If it isn't visible, "
            "set found=false and photo_index=-1. In spoken_answer, say where it is using nearby things.",
            FIND_SCHEMA)
        if result and result["found"] and 0 <= result["photo_index"] < SCAN_STEPS:
            self.turn_to(start + result["photo_index"] * step)
            time.sleep(0.5)
            self.speed(60)
            time.sleep(1.2)
            self.halt()
            self.mood("happy")
            self.head.beep("happy")
            self.head.say(result["spoken_answer"])
        else:
            self.turn_to(start)
            self.head.beep("sad")
            self.head.say(result["spoken_answer"] if result else "Sorry, my brain isn't answering right now.")
            self.mood("happy")

    def look_and_answer(self, question):
        self.halt()
        self.mood("think")
        self.head.beep("thinking")
        result = ask_claude(
            [self.head.photo("vga")],
            f"The user asked: \"{question}\". They may be holding something up to the camera (a label, "
            "a letter, medicine, food). Answer from what you can see. If text is too small or blurry, "
            "ask them to hold it closer. For medicine, read the label exactly and suggest checking with "
            "a pharmacist if unsure.",
            LOOK_SCHEMA)
        self.head.say(result["spoken_answer"] if result else "Sorry, I couldn't see that clearly.")
        self.mood("happy")

    # ---------- commands ----------
    def handle(self, command):
        cmd = command.lower().strip(" .!?")
        print(f"Command: {cmd}")
        if re.search(r"\b(goodbye|shut down|power off)\b", cmd):
            self.halt()
            self.head.beep("sad")
            self.head.say("Bye bye.")
            raise KeyboardInterrupt
        if re.search(r"\b(follow|come with|come along)\b", cmd):
            self.start_follow()
        elif re.search(r"\b(stop|stay|wait|halt|freeze)\b", cmd):
            self.stop_follow()
        elif re.search(r"\b(go to sleep|sleep|nap)\b", cmd):
            self.mode = "idle"
            self.fall_asleep()
        elif re.search(r"\b(wake up|good morning)\b", cmd):
            self.wake_up()
        elif re.search(r"\b(be cute|let'?s play|play)\b", cmd):
            self.cute = True
            self.happy_spin()
        elif re.search(r"\b(calm down|be quiet|quiet|settle down)\b", cmd):
            self.cute = False
            self.head.beep("sad")
        elif m := re.search(r"\b(?:find|where(?:'s| is| are)|look for)\s+(?:my|the)?\s*(.+)", cmd):
            was = self.mode
            self.mode = "idle"
            self.find_item(m.group(1).strip())
            if was == "follow":
                self.start_follow()
        elif cmd in ("hello", "hi", "hey"):
            self.greet()
        else:
            self.look_and_answer(command)

    def run(self, commands: queue.Queue):
        self.mood("happy")
        self.head.beep("happy")
        print("Ready! Try: 'BB-8, follow me', 'BB-8, stop', 'BB-8, find my keys'.")
        while True:
            try:
                self.handle(commands.get_nowait())
            except queue.Empty:
                pass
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
        p = eyes.find_person(head.photo("qvga"))
        print("no person seen" if not p else f"x offset {p[0]:+.2f}   box height {p[1]:.2f}")
        time.sleep(0.3)


def main():
    from spherov2 import scanner
    from spherov2.sphero_edu import SpheroEduAPI

    head, eyes = Head(), Eyes()
    commands, stop = queue.Queue(), threading.Event()
    threading.Thread(target=voice_loop, args=(head, commands, stop), daemon=True).start()

    print("Searching for BB-8 over Bluetooth (take it off the charger, give it a shake)...")
    toy = scanner.find_BB8()
    with SpheroEduAPI(toy) as api:
        bot = BB8(api, head, eyes)
        try:
            bot.run(commands)
        finally:
            stop.set()
            api.set_speed(0)


if __name__ == "__main__":
    try:
        calibrate() if "--calibrate" in sys.argv else main()
    except KeyboardInterrupt:
        print("Bye!")
