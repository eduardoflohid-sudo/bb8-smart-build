# BB-8 → AI Helper Robot: Step-by-Step Build Guide

**Robot:** Sphero BB-8 (the app-enabled droid from "How the BB-8 Sphero Toy Works")
**New skill:** **"Find My Stuff + Read It For Me"**: an everyday helper.
**Character:** like the real BB-8, it **never talks**. It understands you, and answers with droid beeps and body language. When words are really needed, they show up on a **translator** page on your Mac or phone, like subtitles in the films.

- Say *"BB-8, find my keys"*. BB-8 beeps, spins in place, and takes 8 photos (one every 45°). The AI checks each photo, then BB-8 turns toward the keys, rolls a little closer and beeps excitedly. The translator shows where they are ("On the couch, next to the blue pillow").
- Say *"BB-8, what does this say?"* or *"BB-8, is this expired?"* while you hold something up (a medicine label, a letter, a food package). It beeps an answer, nods or shakes its head, and the translator shows the words.

Why this skill: losing keys, glasses, the TV remote or your phone, and squinting at small print, happen to almost everyone every day. Both jobs only need what BB-8 can already do (roll and spin) plus eyes, ears and its beeps.

---

## 0. The key design decision (read this first)

> **v2:** see [ENGINEERING_REVIEW.md](ENGINEERING_REVIEW.md) for the full reasoning. In short: weight low in the ball is cheap (it makes BB-8 *more* stable), weight in the head is expensive (only magnets hold it on), and no wires can cross the spinning shell. So **measure how much the head can carry first (section 2½)**, then pick:
> - **Plan A** (this guide): everything in the head, heavy parts at the very bottom. Ball stays sealed.
> - **Plan A+**: Plan A plus stronger magnets inside the head.
> - **Plan B**: battery, speaker and a wireless power transmitter go low in the ball, and power is beamed up through the shell. The head drops to about 8 g. Only if the coin test says you need it.

**Plan A: leave the ball alone. Put the new parts in the head, low and centered.**

| Fact about the Sphero BB-8 | What it means for you |
|---|---|
| The ball's white shell is opaque and it **rolls**. | A camera inside the ball would see only spinning plastic. The camera has to go in the head. |
| The head has **no electronics**. It is a hollow dome held on by magnets through the shell. | There's room in the head, and nothing in there to break. |
| The ball is **sealed** (two halves glued and welded at the seam). | Opening it risks cracking it and ruining the balance. You don't need to open it. |
| The ball is already controllable over **Bluetooth LE**. | A computer can drive it with the free `spherov2` Python library. No rewiring needed. |

So the plan has three parts:

```
 ┌───────────── HEAD (new) ─────────────┐        Wi-Fi        ┌──────── BRAIN (your Mac / Raspberry Pi) ────────┐
 │ XIAO ESP32S3 Sense                   │  ◄──── photos ────  │ 1. Listens for "BB-8 ..." (Whisper, offline)    │
 │  • camera (sees)                     │  ◄──── audio  ────  │ 2. Sends photos + question to Claude (AI)       │
 │  • microphone (hears)                │  ──── beeps ──────► │ 3. Answers in beeps + moves (+ translator page) │
 │  • tiny speaker (sound effects)      │                     │ 4. Drives the ball over Bluetooth (spherov2)    │
 │  • small LiPo battery                │                     └────────────────────────────────────────────────┘
 └──────────────────────────────────────┘                                   │ Bluetooth LE
                                                         ┌───────── BALL (stock, unmodified) ─────────┐
                                                         │ motors · battery · IMU · LEDs · magnet mast │
                                                         └────────────────────────────────────────────┘
```

> A note on "microphone for sound effects": a **microphone hears** and a **speaker plays** sound. This build has both: the mic for voice commands, the speaker for BB-8's beeps (it never talks, just like the real one).

---

## 1. What's inside the Sphero BB-8 (diagnosis)

You'll see all of this through the clear-ish seam and in teardown videos. You don't need to take any of it apart.

**Inside the ball (the "drive cart"):**
1. **Two small DC gear motors with rubber wheels.** They ride on the inside of the shell like a hamster in a ball, and that's what makes it roll.
2. **Main circuit board.** An ARM microcontroller runs the balance and drive, a Bluetooth LE radio talks to your phone, and an IMU (gyroscope + accelerometer) keeps it upright and knows which way it's heading.
3. **Li-ion battery** (single cell, 3.7 V).
4. **Inductive charging coil** at the bottom. That's why it charges sitting on its stand with no plug.
5. **LEDs**: an RGB light and a blue "tail" light used to aim it.
6. **Magnet mast**: a spring-loaded arm on top of the cart with magnets that press up against the shell.

**Inside the head:**
- Magnets that grab the mast's magnets through the shell, plus small felt pads or rollers so it slides smoothly.
- Nothing else. It's a hollow plastic dome with the antenna, lens and detail pieces glued on.

**What this tells us:**
- The head always sits on top and faces the **direction BB-8 drives**. That makes it the perfect place for a forward-looking camera.
- The head is held on only by magnets. **Weight is your enemy**, and so is height: the higher a part sits in the head, the easier the head tips. Your real weight limit comes from the coin test below.

---

## 2. Shopping list (about $35–45)

| Part | Why | Approx. |
|---|---|---|
| **Seeed Studio XIAO ESP32S3 Sense** | Thumb-sized board (21 × 17.5 mm) with a **camera AND a digital microphone built in**, plus Wi-Fi | $14 |
| **MAX98357A I2S amplifier** (mini breakout) | Drives the speaker | $6 |
| **Micro speaker, 8 Ω, 0.5–1 W, 15–20 mm** | BB-8's beeps and chirps | $3 |
| **3.7 V LiPo battery, 150–300 mAh** (with JST 1.25 or bare leads, **with protection circuit**) | Powers the head | $6 |
| **Tiny slide switch** | On/off for the head | $1 |
| 30 AWG silicone wire, Kapton tape, a small piece of double-sided foam tape | Wiring and mounting | $5 |

**Tools:** soldering iron, flush cutters, a hobby knife, a **mini drill or pin vise with a 2–3 mm bit**, plastic pry tools (guitar picks work), a hot-glue gun (low-temp), a USB-C cable, a small kitchen scale.

**Computer side:** a Mac (yours works) or a Raspberry Pi 4/5 with Bluetooth, on the same Wi-Fi as the robot.

---

## 2½. Phase 0: the coin test (do this before buying anything)

1. Take the head off and weigh it on a kitchen scale (0.1 g resolution). Write it down.
2. Open the head (section 3), or tape inside the bottom rim if it won't open yet.
3. Tape coins **inside, low and centered** over the magnets. A US nickel is 5.0 g, a penny 2.5 g.
4. Drive with the Sphero app: full speed straight, hard stop, tight circles, over a rug edge.
5. Add 2.5 g at a time until the head comes off. The last weight that stayed on is your **payload**.

| Payload | Build |
|---|---|
| **22 g or more** | **Plan A** (this guide, about 14 g added) |
| **12–22 g** | **Plan A+**: also glue stronger N52 disc magnets in place of, or on top of, the head magnets, same N/S direction. Re-test. |
| **Under 12 g** | **Plan B**: see ENGINEERING_REVIEW.md. Needs opening the sealed ball. |

---

## 3. Step-by-step: opening the head

1. **Take the head off.** Just pull it off the ball, since it's only magnets. Put the ball on its charger.
2. **Look for the seam.** Most Sphero BB-8 heads have a seam between the dome and the bottom ring that holds the magnets and pads. Shine a flashlight inside through any gaps first.
3. **Warm it up.** A hair dryer on low for 30–60 seconds softens the glue. Don't melt the plastic.
4. **Pry gently.** Work a guitar pick or plastic pry tool around the seam a little at a time. **Don't use a metal screwdriver**, because it gouges the paint.
5. **If there's no seam** (some units are one piece): carefully cut a **trap door** in the flat bottom between the magnets with a hobby knife. Make shallow scoring passes and go slowly. Later you'll close it with tape or hot glue.
6. **Don't touch or move the magnets.** Their positions make the head line up and stay on. If one comes loose, mark its orientation (N/S) with a marker **before** you glue it back.

---

## 4. Step-by-step: fitting the camera and microphone

1. **Pick the camera spot.** The best place is BB-8's big black "eye" lens on the front of the dome. Many units have a removable or snap-in lens piece. If yours does, pop it out. If not, **drill a 3 mm hole** dead-center in the big eye (start with 1 mm, then step up).
2. **Test-fit the XIAO.** The camera module plugs into the Sense expansion board on a small ribbon. You can unclip the camera and route it on its ribbon so only the lens sits behind the hole.
3. **Microphone hole.** The XIAO Sense mic is on the expansion board. Drill a **1 mm hole** in a hidden spot right over it (under the dome's rim or next to a detail piece). Sound has to get in.
4. **Mount it.** Use double-sided foam tape (not hot glue directly on the board). Make sure the lens is centered and level. Run step 9's test photo before you close anything.

---

## 5. Step-by-step: wiring the speaker and battery

Wiring (XIAO pin → part):

| XIAO ESP32S3 | MAX98357A |
|---|---|
| **3V3** | VIN |
| **GND** | GND |
| **D1 (GPIO2)** | BCLK |
| **D2 (GPIO3)** | LRC |
| **D3 (GPIO4)** | DIN |
| — | GAIN: leave unconnected (9 dB) |
| — | SD: leave unconnected (on) |

- Speaker **+ / −** → amplifier **+ / −** output terminals.
- **Battery:** solder the LiPo **+** through the slide switch to the XIAO's **BAT+ pad** (underneath the board), and **−** to **BAT−**. The XIAO charges the battery whenever USB-C is plugged in. **Double-check polarity. Reversed LiPo = dead board.**
- **Battery position (important):** lay it **flat on the floor of the head, centered right over the magnets**. It's the heaviest part, and low and centered is what keeps the head from tipping. Stand the XIAO board up in front of it, behind the eye. Put the amplifier against a side wall, low.
- **Speaker position:** facing down or sideways at a small slot or gap in the head. Drill a few 1.5 mm holes in a grid behind it if it's muffled.
- Cover any bare joints with Kapton tape. Keep wires short.

**Weight and balance check:**
- Weigh the head again. Added weight must stay **at least 30% under your coin-test payload**. If not, use a smaller battery (150 mAh) or go to Plan A+.
- Balance the head on a pencil tip at the magnet center. It should sit level. If it leans, move the battery toward the high side.
- **Heat:** after 20 minutes of camera use, the head should only feel warm. If it's hot, enlarge the mic and speaker holes under the rim (they double as vents).

---

## 6. Software on the head (the firmware)

File: [head_firmware/head_firmware.ino](head_firmware/head_firmware.ino)

1. Install **Arduino IDE 2**.
2. *Settings → Additional boards URL*: `https://espressif.github.io/arduino-esp32/package_esp32_index.json`, then in the Boards Manager install **esp32 by Espressif (version 3.x)**.
3. Board: **XIAO_ESP32S3**. Tools → **PSRAM: "OPI PSRAM"** (required for the camera).
4. Open the sketch and type your Wi-Fi name and password at the top.
5. Upload. Open Serial Monitor (115200). It prints the head's IP address, e.g. `192.168.1.57`.

What the head can do now (open these in a browser to test). The mic and speaker run in the background, so the camera keeps answering while BB-8 listens or beeps:
- `http://<ip>/capture` → a photo from BB-8's eye (`?size=qvga` for the small, fast photos follow-me uses)
- `http://<ip>/beep?type=happy` → a BB-8 chirp: `happy`, `sad`, `alert`, `thinking`, `curious`, `sleepy`
- `http://<ip>/audio?ms=3000` → the last 3 seconds the mic heard (the mic is always on)
- `http://<ip>/led?r=0&g=80&b=255` → mood LED colour (optional WS2812 behind the small eye on pin D0; set `MOOD_LED_PIN` to `-1` if you skip it)
- `http://<ip>/status` → health check
- `/play` (POST a WAV file) → plays a sound through the speaker (the brain sends fresh droid beeps here)

---

## 7. Software on your computer (the "brain")

File: [brain/bb8_brain.py](brain/bb8_brain.py)

```bash
python3 -m venv bb8env
```
```bash
source bb8env/bin/activate
```
```bash
pip install spherov2 bleak anthropic faster-whisper requests ultralytics opencv-python numpy
```

**AI access (Claude):** sign in with `ant auth login` (a Claude Console account, separate from claude.ai), or set `ANTHROPIC_API_KEY`. Each "find my keys" costs about 1–2 cents.

Edit the top of `bb8_brain.py` with the head's IP, then:

```bash
python bb8_brain.py
```

Then open **http://localhost:8088** on the Mac: that's the **translator** (see "BB-8 never talks" below). To hear BB-8's beeps on the Mac before the head is built, run `python droidspeak.py`.

Wake BB-8 by taking it off the charger and shaking it gently. The script finds it over Bluetooth, chirps, and starts listening. **Close the Star Wars / Sphero app first**, because only one device can connect to BB-8 at a time.

The first run downloads the speech model and the person detector (a few hundred MB including PyTorch).

**Calibrate follow-me (once):** stand about 1 m in front of BB-8's eye and run

```bash
python bb8_brain.py --calibrate
```

It prints your "box height" (for example `0.52`). Put that number in `TARGET_BOX_H` (inside `FOLLOW_DEFAULTS`) at the top of `bb8_brain.py`. Bigger means BB-8 stays closer to you. This is only the starting value: BB-8 fine-tunes it over time (section 8½). If you change a starting value after BB-8 has already learned, delete the `"tuning"` part of `bb8_memory/memory.json` so it starts again from your new numbers.

**Introduce yourself (once per person):** stand about 1 m away, face the eye and say "BB-8, this is *your name*". It takes 5 photos of your face and remembers you. Only introduce people who agree.

**Voice commands** (start with "BB-8, …"):

| Say | BB-8 does |
|---|---|
| "follow me" / "come with me" | Follows you at about 1 m |
| "stop" / "stay" / "wait" | Stops and stays put |
| "find my keys" | Spins, looks, rolls toward them and beeps excitedly (where: on the translator) |
| "what does this say?" (or any question) | Looks, then beeps, nods or shakes its head (words: on the translator) |
| "be cute" / "let's play" | Cute mode on (it's on by default) + a happy spin |
| "calm down" / "be quiet" | Cute mode off: no random moves or chirps |
| "go to sleep" / "wake up" | Sleepy mode on / off |
| "this is Maria" / "my name is Maria" | Learns that face (person must be facing it, alone, about 1 m away) |
| "who am I?" / "who is this?" | Happy or loving beeps if it knows you (names on the translator) |
| "forget Maria" | Deletes Maria's face and friendship |
| "how are you?" | Shows its mood: happy wiggle, excited bounce, sad droop or sleepy |
| "how was your day?" / "what have you learned?" | Beeps about its day (the story is on the translator) |
| "goodbye" | Sleepy beeps, then closes the program |

### BB-8 never talks (like the real one)

BB-8 understands English but answers only in **droid beeps** and **body language**.

**The beeps** ([`droidspeak.py`](brain/droidspeak.py)) are made fresh on your computer every time, so it never sounds exactly the same twice. A phrase is a few chirps, warbles, blips, trills and whistles. Each feeling has its own sound:

| Feeling | Sound | Body |
|---|---|---|
| happy | quick bright chirps, ends going up | wiggle |
| excited | fast high blips and trills | bounces back and forth (head bobs) |
| curious | medium chirps, ends with a rising "hm?" | the head-tilt: small turn and lean in |
| sad | slow low falling whistles | rolls back slowly, as if hanging its head |
| scared | fast high flutter | quick roll backwards |
| proud | wobbly warbles going up | happy spin |
| sleepy | very slow, quiet, low | stops, dim purple light |
| yes / no | two rising chirps / two falling "bwoo"s | nod (rocks forward) / head shake |

Longer meanings make a longer phrase, up to about 3 seconds. Claude never writes words for BB-8 to say: for every answer it picks a **feeling**, a **gesture** (yes, no, shrug) and a short **translation**.

**The translator** ([`translator.py`](brain/translator.py)) is a small web page the brain serves at http://localhost:8088. It shows each beep written down ("bee-doo-weep!") and what it means, like subtitles. You need it for "where are my keys?" and "what does this label say?"; everything else works on beeps alone.
- To read it on your **phone**, set `TRANSLATOR_HOST = "0.0.0.0"` in `bb8_brain.py` and open `http://<your Mac's IP>:8088` on the same Wi-Fi. Then anyone on your Wi-Fi can read it, including labels it read for you.
- For beeps and moves only, set `SUBTITLES = False`.

---

## 8. How it works (so you can change it)

1. The brain asks the head for 3-second audio clips, in a loop.
2. **Whisper** turns each clip into text on your computer.
3. If the text starts with "BB-8" (or "bee bee eight", "b b 8"), it's a command:
   - **"find my ___"** → BB-8 nods with a curious beep, spins 45° at a time, and takes 8 photos. All 8 go to **Claude** with "which photo shows the ___?". BB-8 turns to that heading, rolls forward about half a meter, and bounces with excited beeps. The translator shows where it is (e.g. *"Your keys are on the couch, next to the blue pillow."*). If they aren't found, it beeps sadly and shakes its head.
   - **anything else** → takes 1 photo and asks Claude your question about it. Claude answers with a feeling, a gesture and a translation; BB-8 beeps and moves, and the words go to the translator.
4. Beeps are made on your computer (16 kHz WAV) and played through BB-8's speaker. If that fails, it uses the head's built-in chirps.

**Follow me** (about 5–8 times a second):
1. The brain grabs a small photo (`/capture?size=qvga`) and runs a person detector (YOLO) on your computer.
2. **Steering:** if you're left or right of the middle of the photo, BB-8 turns part of the way toward you (`TURN_GAIN`). Tiny offsets are ignored (`DEADBAND`) so it doesn't wobble.
3. **Distance:** how tall you look tells it how far away you are. Small → roll faster (up to `FOLLOW_MAX_SPEED`), about `TARGET_BOX_H` → stop. It never backs up, because that would turn the camera away from you.
4. **Lost you:** after 1 s it stops, after 3 s it turns 40° at a time with a curious "where did you go?" beep and an orange light, and after 15 s it gives a sad whistle, droops, and goes back to idle.
5. **Safety:** if the camera can't be reached, it stops right away. Speed is capped low for indoors.

**Cute mode** (on by default when it isn't following):
- Looks about twice a second. When it sees someone after a while, it says hi with happy beeps, a wiggle and a blue light.
- Turns a little to keep looking at you.
- Every 20–60 s it does something small on its own: a wiggle, a look around, a nod, or a happy spin.
- After 5 minutes alone it gets sleepy (slow chirp, dim purple light) and wakes up when it sees you again.

Every number above is a setting at the top of `bb8_brain.py`.

---

## 8½. How it learns and gets more like a real companion

BB-8 doesn't retrain an AI model. It does what real robots do: **remembers**, **measures its own mistakes and adjusts**, and **builds a personality from experience**. Everything it learns is in one folder, `brain/bb8_memory/`, on your computer. Delete that folder to make it forget everything. It is in `.gitignore`, so it never goes to GitHub.

**1. Memory** ([`memory.py`](brain/memory.py))
- Every event goes into `events.jsonl`: who it saw, what it found and where, when it lost you, what you asked.
- **Where things usually are:** every time it finds something it saves the spot ("on the couch"). Next time it nods with a knowing beep (translator: "Last time your keys were on the couch, let me look") and tells Claude to check there first.
- **Routines:** it counts which hours people are around, so it knows when you usually come home.
- **Nightly reflection:** once a day (while idle, if at least 10 things happened), Claude reads the day's log and rewrites a short list of at most 10 **lessons** ("Keys are usually on the couch in the morning", "I lose people in the dark hallway") and a **diary** entry. Those lessons are added to every later question it asks Claude, so its answers keep improving. This costs a few cents a day.

**2. Follow-me that learns from its mistakes** ([`tuner.py`](brain/tuner.py))
- During every follow session of 30 s or more, it counts its own mistakes: **zig-zagging** (left-right-left within a second), **losing you out the side**, **losing you straight ahead** (falling behind), and being **too close**.
- After the session it nudges the setting each mistake points to, one small step, like a thermostat: zig-zagging → turn more gently; lost you out the side without zig-zagging → turn harder; too close → speed up more gently; fell behind → speed up sooner. Over about 10 sessions it settles where those mistakes balance out.
- **Why a thermostat and not "try a change and compare scores"?** I tested both in simulation. One session's score depends far more on how you happened to walk than on a small setting change, so comparing scores mostly measured luck. The mistakes themselves point straight at the setting to fix. From a twitchy first guess, the thermostat cut mistakes by about 45% within 10 sessions in every test run; the compare-scores version barely improved after 20.
- **Safety:** every setting has hard limits (for example top speed never goes over 100 of 255). It also remembers the settings with the best 5-session average and goes back to them if the last 5 sessions are clearly worse. When it has clearly improved it beeps proudly and does a spin (translator: "I think I'm getting better at following you!"). The settings it uses now and its history are in `memory.json` under `"tuning"`.
- The 3D page has a demo of this: it teaches BB-8 over 12 sessions, then lets you watch it follow before and after.

**3. Faces, friends and moods** ([`people.py`](brain/people.py))
- **Faces:** recognition runs only on your computer, with OpenCV's small YuNet and SFace models (downloaded once, about 40 MB). It saves number lists that describe each face, not photos, in `bb8_memory/faces.npz`. While following, it checks the face every 2 s so it follows **you**, not whoever walks past.
- **Friendship:** each person has a score from 10 to 100. It goes up when you play with it, talk to it, or let it follow you, and fades slowly if you ignore it. New friend → a happy chirp and a wiggle. Friend → the same, a bit longer. Best friend (70+) → excited beeps and a happy spin (translator: "Maria! You're back!").
- **Mood:** happiness and energy. Playing and finding things make it happier; being alone makes it a little lonely (purple light). Following uses energy; sleeping restores it; at night it's always a bit sleepy. More energy means more little moves, happy means more spins and wiggles, and lonely means more looking around.

**Privacy:** face data and memory stay on your computer. Only the nightly summary text and the photos for "find" and "read" go to Claude. "BB-8, forget *name*" deletes a person; deleting `bb8_memory/` deletes everything.

---

## 9. Testing order (do it in this order)

1. **Head on USB only, open on the bench**: `/capture` photo looks right? `/beep` audible? Run `python droidspeak.py` on the Mac to hear what BB-8 should sound like. Then fix focus, angle and speaker holes **before** closing.
2. **Close the head**, run on battery: still connects to Wi-Fi?
3. **Ball only**: run `python -c "from spherov2 import scanner; print(scanner.find_BB8())"` to confirm Bluetooth works.
4. **Full system on the floor**: "BB-8, what do you see?" first, then "BB-8, find my keys".
5. **Follow-me in a clear room**: run `--calibrate` first. Then "BB-8, follow me" and walk slowly. If it's very bad at first (wild zig-zag, or barely moves), fix the starting value by hand (lower `TURN_GAIN` / raise `SPEED_GAIN`). Small problems it fixes itself over about 10–20 sessions. Keep it on one floor, away from stairs.
6. **Balance test**: repeat the coin-test drives (hard turns, stops, rug edge) with the finished head. Also try "BB-8, how are you?" a few times: the bounce, droop and back-away moves rock the ball harder than driving does. If it falls off, it's too heavy or off-center: re-center the battery, go lighter, or move to Plan A+.
7. **Learning**: introduce yourself, then check `brain/bb8_memory/memory.json` after a day of use: you should see item locations, `"tuning"` history and, after the first reflection, `"lessons"`.

---

## 10. Troubleshooting

| Problem | Fix |
|---|---|
| Camera init failed | PSRAM must be "OPI PSRAM"; reseat the camera ribbon |
| Photos dark or blurry | Clean the lens hole; better room light; the camera needs to be flush against the hole |
| BB-8 not found | Close the Sphero app on your phone; take BB-8 off the charger; move closer; on Mac allow Bluetooth for Terminal in System Settings → Privacy |
| Wake word misses | Speak louder/closer, or make the mic hole bigger (1.5 mm); try `WHISPER_MODEL = "small"` |
| Head falls off | Re-run the coin test math: smaller battery, battery lower and centered, shorter wires, or Plan A+ magnets |
| Face recognition is off | The model download failed. Download the two `.onnx` files named in [`people.py`](brain/people.py) into `brain/bb8_memory/models/` |
| Doesn't recognize me | Re-introduce yourself in better light, facing the eye ("BB-8, this is …" adds more photos) |
| Beeps are quiet or crackly | Make the speaker holes bigger; in `droidspeak.py` lower `hi` for an emotion, or the `* 0.5` volume at the end of `phrase()` |
| Translator page won't open | Check the brain's first lines for "Translator: http://..."; another program may use port 8088 (change `TRANSLATOR_PORT`) |
| BB-8 doesn't roll backwards (no droop or back-away) | Some spherov2 versions don't accept negative speed. It still beeps; the other moves still work |
| It learned something wrong | Edit or delete the line in `bb8_memory/memory.json` (lessons, items), or delete the whole folder |
| Head dies quickly | The camera and Wi-Fi draw ~150–250 mA, so expect 1–2 h from 300 mAh. Recharge over USB-C |

## 11. Safety

- **LiPo batteries**: never puncture, short or over-bend them. Charge only while you're around. If one swells, stop using it.
- Unplug the battery before soldering.
- The camera sends photos to the AI service only when you give a command. It doesn't stream all the time. Still, tell people in your home it has a camera.
- Face recognition: only introduce people who agree, and say "forget *name*" if someone asks. Don't share your `bb8_memory/` folder.

## 12. Ideas for later

- **Morning check**: "BB-8, did I forget anything?" (a photo of the doorway table with your usual items).
- **Pet watch**: snap a photo every 10 minutes and beep at you if the dog bowl is empty.
- **Medication reminder**: at 8 am it chirps, rolls toward you and nudges you until you show the pill bottle.
