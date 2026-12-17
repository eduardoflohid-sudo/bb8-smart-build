# BB-8 smart build

An interactive 3D model of a Sphero BB-8 (model R001) turned into a smart, AI-powered robot. Everything new goes **inside**, and the outside stays stock.

**[Open the 3D model](https://eduardoflohid-sudo.github.io/bb8-smart-build/)**

- Spin it, look through the shell, or explode it, and click any part to see what it does.
- Switch between **Plan A** (all new parts in the head, heavy parts low) and **Plan B** (battery and speaker in the ball, power sent up through the shell to the head).
- Play the planned behaviors: follow me, be cute, find my stuff, read it for me. Like the real BB-8 it never talks: it answers in droid beeps (you can hear them on the page) and body language, and a translator shows what the beeps mean.

New parts: XIAO ESP32S3 Sense (camera + microphone + Wi-Fi), MAX98357A amplifier, micro speaker and a small LiPo. A computer runs the "brain": speech recognition, Claude for vision, and Bluetooth control of the stock ball.

## What's in this repo

| File | What it is |
|---|---|
| [`index.html`](index.html) | The interactive 3D model ([live page](https://eduardoflohid-sudo.github.io/bb8-smart-build/)) |
| [`BB8_AI_BUILD_GUIDE.md`](BB8_AI_BUILD_GUIDE.md) | Step-by-step build guide: what's inside, coin test, opening the head, wiring, software, testing |
| [`ENGINEERING_REVIEW.md`](ENGINEERING_REVIEW.md) | Why parts go where they go: mass, power, heat, Plan A / A+ / B, and risks |
| [`head_firmware/head_firmware.ino`](head_firmware/head_firmware.ino) | Arduino code for the XIAO ESP32S3 Sense in the head: camera, always-on mic, speaker, chirps, mood LED |
| [`brain/bb8_brain.py`](brain/bb8_brain.py) | Python "brain" for your computer: understands spoken commands, follow me, cute mode, Claude vision, Bluetooth driving, beeps and body language |
| [`brain/droidspeak.py`](brain/droidspeak.py) | BB-8's voice: fresh droid beeps for each feeling (happy, curious, sad, scared, yes, no ...), never words |
| [`brain/translator.py`](brain/translator.py) | Translator page (http://localhost:8088) that shows what the beeps mean, like film subtitles |
| [`brain/memory.py`](brain/memory.py) | Memory: event log, where things usually are, daily routine, nightly lessons and diary |
| [`brain/tuner.py`](brain/tuner.py) | Follow-me that learns from its mistakes: counts zig-zags, losses and closeness each session and nudges the setting each mistake points to, with hard limits and a go-back-to-best safety net |
| [`brain/people.py`](brain/people.py) | Face recognition (on your computer only), friendships and moods |

**Start with the build guide.** Do the coin test (section 2½) before ordering parts.

> Don't commit your real Wi-Fi password. `head_firmware.ino` ships with placeholders: keep your edited copy out of git, or run `git update-index --skip-worktree head_firmware/head_firmware.ino` after filling it in.

## Status

The 3D model is done. The firmware (v2) and brain (v4) cover voice commands, beep-only answers with body language and a translator page, find my stuff, read it for me, follow me, cute mode, and learning: memory, nightly lessons, self-tuning follow-me, face recognition, friendships and moods. The logic has been checked in a simulation, but none of it has been tested on real hardware yet.

BB-8's memory and saved faces live in `brain/bb8_memory/`, which is in `.gitignore` so it is never pushed.

Built with [three.js](https://threejs.org). The page is a single `index.html` with no build step.
