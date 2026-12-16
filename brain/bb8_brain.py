"""
BB-8 AI brain: "Find My Stuff + Read It To Me"

Runs on your Mac (or a Raspberry Pi). It:
  1. listens through BB-8's head microphone (over Wi-Fi),
  2. understands "BB-8, ..." commands with Whisper (offline),
  3. looks through BB-8's head camera and asks Claude,
  4. drives the stock Sphero BB-8 ball over Bluetooth (spherov2),
  5. answers out loud through BB-8's head speaker.

Setup:  pip install spherov2 bleak anthropic faster-whisper requests
Auth:   ant auth login   # or set ANTHROPIC_API_KEY
Run:    python bb8_brain.py
"""

import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import time

import anthropic
import requests
from faster_whisper import WhisperModel
from spherov2 import scanner
from spherov2.sphero_edu import SpheroEduAPI

# ---------------- EDIT THESE ----------------
HEAD_IP = "192.168.1.57"        # printed by the head on its Serial Monitor
WHISPER_MODEL = "base.en"       # "small.en" hears better but is slower
LISTEN_SECONDS = 3
SCAN_STEPS = 8                  # photos per spin (every 45 degrees)
ROLL_SPEED = 60                 # 0-255; keep it gentle indoors
ROLL_SECONDS = 1.2              # how far it rolls toward a found item
# --------------------------------------------

HEAD = f"http://{HEAD_IP}"
WAKE = re.compile(r"\b(bb[\s-]?8|b\.?\s?b\.?\s?(8|eight)|bee\s?bee(\s?eight)?|baby\s?8)\b[,.!]?\s*", re.I)
MODEL = "claude-opus-5-5"

client = anthropic.Anthropic()
print("Loading speech recognizer...")
whisper = WhisperModel(WHISPER_MODEL, compute_type="int8")


# ---------------- head (camera / mic / speaker) ----------------
def beep(kind="happy"):
    try:
        requests.get(f"{HEAD}/beep", params={"type": kind}, timeout=5)
    except requests.RequestException:
        pass


def photo() -> bytes:
    r = requests.get(f"{HEAD}/capture", timeout=10)
    r.raise_for_status()
    return r.content


def listen() -> str:
    r = requests.get(f"{HEAD}/record", params={"sec": LISTEN_SECONDS}, timeout=LISTEN_SECONDS + 10)
    r.raise_for_status()
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
        f.write(r.content)
        path = f.name
    try:
        segments, _ = whisper.transcribe(path, language="en", vad_filter=True)
        return " ".join(s.text for s in segments).strip()
    finally:
        os.unlink(path)


def say(text: str):
    """Make speech with the Mac's voice and play it through BB-8's speaker."""
    print(f"BB-8 says: {text}")
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
        path = f.name
    try:
        if sys.platform == "darwin":
            subprocess.run(["say", "-o", path, "--data-format=LEI16@16000", text], check=True)
        else:  # Raspberry Pi / Linux: sudo apt install espeak-ng
            subprocess.run(["espeak-ng", "-w", path, text], check=True)
        with open(path, "rb") as audio:
            requests.post(f"{HEAD}/play", files={"file": ("say.wav", audio, "audio/wav")}, timeout=30)
    except Exception as e:
        print(f"(could not speak: {e})")
    finally:
        os.unlink(path)


# ---------------- AI (Claude) ----------------
def ask_claude(images: list[bytes], prompt: str, schema: dict) -> dict | None:
    content = []
    for i, img in enumerate(images):
        content.append({"type": "text", "text": f"Photo {i}:"})
        content.append({"type": "image", "source": {
            "type": "base64", "media_type": "image/jpeg",
            "data": base64.standard_b64encode(img).decode()}})
    content.append({"type": "text", "text": prompt})

    try:
        resp = client.beta.messages.create(
            model=MODEL,
            max_tokens=4000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",                       # retry on another model if declined
            output_config={"effort": "low",            # quick answers for a talking robot
                           "format": {"type": "json_schema", "schema": schema}},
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


FIND_SCHEMA = {
    "type": "object",
    "properties": {
        "found": {"type": "boolean"},
        "photo_index": {"type": "integer"},
        "spoken_answer": {"type": "string"},
    },
    "required": ["found", "photo_index", "spoken_answer"],
    "additionalProperties": False,
}

LOOK_SCHEMA = {
    "type": "object",
    "properties": {"spoken_answer": {"type": "string"}},
    "required": ["spoken_answer"],
    "additionalProperties": False,
}


# ---------------- skills ----------------
def find_item(api: SpheroEduAPI, item: str):
    beep("thinking")
    say(f"Looking for your {item}.")
    start = api.get_heading() or 0
    step = 360 // SCAN_STEPS
    shots = []
    for i in range(SCAN_STEPS):
        api.set_heading((start + i * step) % 360)   # turn in place; the head turns with it
        time.sleep(0.9)                             # let the wobble settle for a sharp photo
        shots.append(photo())

    result = ask_claude(
        shots,
        f"These {SCAN_STEPS} photos were taken while turning in a full circle, "
        f"{step} degrees apart. Which photo shows the user's {item}? "
        "If it's in several, choose the clearest. If it isn't visible, set found=false "
        "and photo_index=-1. In spoken_answer, say where it is using nearby things "
        "(e.g. 'on the couch next to the blue pillow').",
        FIND_SCHEMA,
    )
    if not result:
        beep("sad")
        say("Sorry, my brain isn't answering right now.")
        return

    if result["found"] and 0 <= result["photo_index"] < SCAN_STEPS:
        heading = (start + result["photo_index"] * step) % 360
        api.set_heading(heading)
        time.sleep(0.5)
        api.roll(heading, ROLL_SPEED, ROLL_SECONDS)  # roll a little toward it
        beep("happy")
    else:
        api.set_heading(start)
        beep("sad")
    say(result["spoken_answer"])


def look_and_answer(question: str):
    beep("thinking")
    result = ask_claude(
        [photo()],
        f"The user asked: \"{question}\". They may be holding something up to the camera "
        "(a label, a letter, medicine, food). Answer from what you can see. If text is too "
        "small or blurry, ask them to hold it closer. For medicine, read the label exactly "
        "and suggest checking with a pharmacist if unsure.",
        LOOK_SCHEMA,
    )
    say(result["spoken_answer"] if result else "Sorry, I couldn't see that clearly.")


def handle(command: str, api: SpheroEduAPI):
    cmd = command.lower().strip(" .!?")
    m = re.search(r"\b(?:find|where(?:'s| is| are)|look for)\s+(?:my|the)?\s*(.+)", cmd)
    if m:
        find_item(api, m.group(1).strip())
    elif cmd in ("stop", "go to sleep", "goodbye"):
        api.stop_roll()
        beep("sad")
        say("Going to sleep.")
        raise KeyboardInterrupt
    elif cmd:
        look_and_answer(command)
    else:
        beep("happy")   # just "BB-8!" → say hi


# ---------------- main loop ----------------
def main():
    print("Searching for BB-8 over Bluetooth (take it off the charger, give it a shake)...")
    toy = scanner.find_BB8()
    with SpheroEduAPI(toy) as api:
        print("Connected to BB-8! Say 'BB-8, find my keys' or 'BB-8, what does this say?'")
        beep("happy")
        while True:
            try:
                heard = listen()
            except requests.RequestException:
                print("Can't reach the head. Is it on, and is HEAD_IP right?")
                time.sleep(3)
                continue
            if not heard:
                continue
            print(f"Heard: {heard}")
            wake = WAKE.search(heard)
            if not wake:
                continue
            command = heard[wake.end():]
            if not command.strip():               # "BB-8!" then a pause: listen once more
                beep("alert")
                command = listen()
                print(f"Command: {command}")
            handle(command, api)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Bye!")
