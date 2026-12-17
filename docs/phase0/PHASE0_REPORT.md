# Phase Zero: discovery and feasibility report

Date: 2026-12-16 · Status: **draft, waiting on owner photos and measurements** · Author: Claude (principal engineer role)

Every statement below is tagged:
**[FACT]** confirmed (source given) · **[RESEARCH]** from public sources, still to be checked on your unit · **[ASSUMPTION]** a working guess · **[SIM]** simulation result only · **[VERIFIED]** measured on the real robot (none yet).

---

## 1. Project vision, as I understand it

A BB-8 that is a **companion, not a remote-control toy**: it notices you, remembers you, has a stable personality, expresses itself with sound, light and motion, and does a few genuinely useful things (find lost items, read small print, check on things). It should feel like the films, but every capability must be physically real, safe, affordable and backed by test evidence. Safety and honesty about what works outrank autonomy.

## 2. The hardest technical challenges (ranked)

1. **Size.** [FACT, from the charger label "R001WC" you read us] Your robot is a **Sphero BB-8 (R001)**. [RESEARCH] Its ball is about **73 mm** across and the head dome about **45 mm**. A Raspberry Pi Zero 2 W board is 65 × 30 mm before battery, cooling and camera. **No general-purpose Linux computer fits.** What fits in the head is a thumb-sized microcontroller (XIAO ESP32-S3 Sense, 21 × 18 mm). That decides most of the architecture.
2. **No onboard language model is possible at this size.** An ESP32-S3 (240 MHz, 8 MB PSRAM) can run wake-word detection and tiny classifiers, but not speech-to-text of real sentences or any useful LLM. "Natural conversation" therefore needs either the cloud or a **home hub** (a Raspberry Pi 5 that sits on a shelf). I will not claim otherwise without a benchmark.
3. **The motors are behind Sphero's closed firmware.** [RESEARCH] We can only send it Bluetooth LE commands (roll, heading, LED, sleep), the way the open-source `spherov2` library does. We can't add our own low-level motor watchdog *inside* the ball without opening it.
4. **A physical emergency stop.** [RESEARCH] The stock ball has no power switch; it sleeps on command or on the charger. A true hardware motor cutoff means opening the factory-sealed ball (Strategy B). Until then the "stop" is software only, so autonomy must stay at low speed and Level ≤ 2.
5. **Head payload.** [FACT, our earlier review] The head is held by magnets through ~2–3 mm of plastic, and its payload limit is **unmeasured**. Every gram added has to be tested with the coin test.
6. **Obstacle sensing on a rolling sphere.** Nothing can be mounted on the ball. Forward sensors can only go in the head (which faces roughly the direction of travel), plus Sphero's own IMU collision events [RESEARCH: documented in the Sphero API; to verify on BB-8].
7. **Heat and battery** in a sealed 45 mm dome (Wi-Fi + camera ≈ 0.8 W [ESTIMATE]).

## 3. What I need from you to confirm the robot (minimum set)

We already know the model from the charger. To confirm it and get the numbers that are still missing:

| # | What | How | Why |
|---|---|---|---|
| 1 | Photo of the whole robot, front and back | phone, good light | confirm R001 vs. Special Edition (battle-worn) |
| 2 | Photo of the **underside of the head** | pull the head off (it's only magnets) | magnet layout, pads, any seam to open |
| 3 | Photo of the charger underside label | you already read it: R001WC, 5 V 500 mA | done unless the photo shows more |
| 4 | Does it **turn on, charge, roll** today? | put it on the charger 30 min, shake it | dead battery changes the plan |
| 5 | **Weigh** the head and the ball separately | kitchen scale, 0.1 g if possible | payload and balance math |
| 6 | **Measure** ball diameter, head width and height | ruler or calipers | confirms the 73 / 45 mm figures |
| 7 | Can a phone app still connect to it? | Sphero "Star Wars Droids App" or "BB-8 App" if your phone still has it (they may be gone from stores) | proves the BLE link works before we write code |

No cutting, drilling, soldering or opening is needed for any of this.

## 4. Three retrofit strategies, compared

- **A. Preserve.** Ball untouched. The head gets an ESP32-S3 (camera, mic, speaker). **The head's ESP32 talks to the ball over Bluetooth itself**, so no laptop is needed for driving. Language goes to the cloud or to a home hub.
- **B. Hybrid.** A, plus opening the ball once to add: a **hardware motor-cutoff switch** (e.g. a reed switch, so a magnet wand kills the motor power), a battery-voltage tap, and maybe a downward cliff sensor.
- **C. Full rebuild.** New cart, motors and controller inside the 73 mm shell. Only worth it if the stock electronics are dead.

Weighted decision matrix (scores 1–5, **preliminary, [ASSUMPTION]-based until Phase 0 measurements**):

| Criterion (weight) | Why this weight | A | B | C |
|---|---|---|---|---|
| Safety (20) | non-negotiable #17 | 2: software stop only | 4: hardware cutoff | 4 |
| Physical feasibility (15) | it must fit | 4 | 3: reseal risk | 1: no room for new drive + computer |
| Autonomy (15) | mission | 3 | 4 | 4 |
| Risk to the original robot (10) | #4, reuse | 4 | 2 | 1 |
| Cost (10) | | 5 | 4 | 2 |
| Development time (10) | | 4 | 3 | 1 |
| Reliability (10) | | 3: closed firmware | 3 | 2: our own drive |
| Upgrade potential (5) | | 2 | 3 | 4 |
| Ease of repair (5) | | 4 | 3 | 2 |
| **Weighted total (of 100)** | | **67** | **67** | **49** |

**A and B tie.** A wins on risk, cost and speed; B wins on safety. **Recommendation: staged.** Do A first, since it's reversible and proves the Bluetooth link, head payload and audio. **Require B's hardware cutoff before any autonomous movement beyond Level 2** (following at walking pace). C is rejected unless the robot turns out to be dead.

Not chosen, and why: a **bigger BB-8** (Spin Master or a DIY 3D-printed one) could carry a Raspberry Pi and real sensors. It would be a different robot, and it breaks "reuse my BB-8". It's worth keeping as Tier 3 if you ever want a Pi actually inside the droid.

## 5. Conceptual hardware architecture (Strategy A, then B)

```
 HEAD (new, ~14 g target)                      BALL (stock Sphero R001)
 XIAO ESP32-S3 Sense                            Sphero main board (closed firmware)
  ├ camera (OV2640/OV3660)                       ├ 2 drive motors, cart, IMU
  ├ PDM microphone                    BLE        ├ battery + inductive charging
  ├ MAX98357A amp + 15-20 mm speaker ─────────►  └ LEDs
  ├ 150-300 mAh LiPo + switch                    [B adds: reed-switch motor cutoff,
  ├ mood LED                                       battery tap, optional cliff sensor]
  └ optional VL53L1X ToF distance sensor
        │ Wi-Fi (home network only)
        ▼
 HOME HUB (optional, Tier 2): Raspberry Pi 5 on a shelf  ── or ──  CLOUD API (Claude etc.)
  local Whisper, Piper voice, YOLO, faces, memory DB, dashboard
```

**Two-layer safety, adapted to a closed ball:**
- **Layer 1, the head ESP32 (deterministic C++).** Only accepts validated actions: `roll(speed ≤ cap, ≤ 2 s)`, `turn`, `stop`, `gesture`. Every roll has a deadline; no heartbeat from the hub for 500 ms means it sends stop. Hub crashes can't move the robot.
- **Layer 0, the Sphero firmware.** Unknown: does it stop on its own when Bluetooth drops? **Test T-001 decides this.** If it doesn't stop on its own, B's hardware cutoff moves up the priority list.

## 6. Conceptual software architecture

A **modular monolith** on the hub (one Python process, clear modules), plus **firmware** on the ESP32. No microservices, no ROS 2: a 73 mm robot with one camera and no wheel encoders gains nothing from ROS 2 but overhead.

```
 voice ─► intelligence (provider-independent LLM, cost caps) ─► action proposal (enum only)
   ▲            ▲ memory (SQLite + FTS)   ▲ personality (config file)        │
 sensors/vision ┘                                                            ▼
                                     SAFETY SUPERVISOR (deterministic allowlist, limits)
                                                │ validated commands
                               hardware abstraction layer: SimRobot | SpheroBLE | ESP32
```

Already in this repo and reusable: memory, nightly lessons, face IDs and moods (`brain/memory.py`, `people.py`); the self-tuning follow controller (`tuner.py`); the droid sound engine (`droidspeak.py`); the translator page; and the fact that **Claude's output is already restricted to enums** (emotion, gesture), so the LLM can never send a motor command. Not yet present: the safety supervisor, HAL, SQLite memory, a provider-independent LLM layer, cost tracking, and an authenticated dashboard.

## 7. Preliminary feasibility (Sphero R001, Strategy A/B)

| Requirement | Verdict | Note |
|---|---|---|
| 1 Onboard compute | **Partial** | ESP32-S3 onboard; real AI needs hub or cloud |
| 2 Works without your laptop | **Yes** | ESP32 drives the ball directly over BLE; hub or cloud does the thinking |
| 5 Natural spoken conversation | **Yes, with hub or cloud** | wake word onboard; speech-to-text and the LLM off-board |
| 6 Persistent memory | **Yes** | partly built already |
| 8 Perception | **Partial** | camera + optional ToF; no lidar, no encoders |
| 9 Controlled autonomous movement | **Yes, Level 0–2** | Levels 3–5 need a better sense of position than BB-8 can give |
| 10 Physical e-stop | **Only with B** | until then: lift it up / put it on the charger |
| 16 Useful offline functions | **Partial** | stop, wake word, beeps, simple commands offline; conversation not |
| Head expressions | **Partial** | no head servo possible; the head moves only via ball motion (lean, turn, rock) |
| Navigation L4–5, auto-docking | **Not realistic** at this size | research only |

## 8. Preliminary budget (prices are **[ESTIMATE]** from memory, verify before buying)

| Tier | Adds | Rough total |
|---|---|---|
| 1 Prototype (A) | XIAO ESP32-S3 Sense, MAX98357A, speaker, LiPo, switch, wire, tape | **$40–70** |
| 2 Companion (A + hub + B) | Tier 1 + Raspberry Pi 5 (8 GB) with power, case, SD; VL53L1X ToF; reed switch | **$180–260** |
| 3 Research | Tier 2 + AI accelerator HAT for the hub, or a larger BB-8 shell that can carry a Pi | **$350–700** |

Cloud API costs at current usage are cents per "find" or "read" (see the build guide). A monthly cap will be enforced in code. Nothing will be bought without your approval.

## 9. Prioritized research plan

1. Sphero BLE protocol for BB-8: the `spherov2` packet format, which commands exist, **behavior on disconnect**, collision-detection support, battery-voltage reading.
2. ESP32-S3 as BLE **central** to the Sphero while also running Wi-Fi + camera + audio (radio coexistence, memory).
3. Wake word on ESP32-S3 (microWakeWord / ESP-SR) vs. on the hub (openWakeWord): footprint and false-trigger rate.
4. Hub benchmarks on a Pi 5: faster-whisper / whisper.cpp latency, Piper, small LLMs (e.g. 1–3 B parameters), all measured, not quoted.
5. Head teardown evidence for R001 (seams, magnet strength), plus FCC filing photos for the ball.
6. Reed-switch cutoff design for B: where it can go electrically without touching the charging circuit.

## 10. Software work that can start now (no hardware needed)

1. **Hardware abstraction layer + simulated robot** (motors, battery, IMU, ToF, e-stop, link loss).
2. **Safety supervisor** with tests: speed and duration caps, command deadlines, stop on link loss, low battery or e-stop, and rejection of anything not on the allowlist.
3. Move memory to **SQLite (+ FTS)** with source, confidence, confirmed-vs-inferred, expiry, export and delete.
4. **Provider-independent LLM layer** with timeouts, fallbacks, per-day cost cap and a usage log.
5. **Personality config file** (curiosity, humor, talkativeness...) driving the existing mood and sound code.
6. **Machine-readable project status** (`project_status.json`, started) and decision records (started).
7. A test plan document with acceptance criteria for each gate.

## 11. Roadmap with gates

| Phase | Gate to pass (evidence required) |
|---|---|
| 0 Discovery | Photos + weights + "it powers on and rolls" + strategy approved by you |
| 1 Foundation | Repo layout, HAL, simulator, safety supervisor, CI tests green **[SIM]** |
| 2 Voice | Wake word → reply in < 3 s at the hub, measured; quiet/mute modes |
| 3 Memory | Survives restart; correction and deletion work; nothing sensitive saved without a rule |
| 4 Hardware | Coin test passed; ESP32 drives the ball over BLE; **T-001 disconnect test** recorded |
| 5 Safe motion | Every stop condition tested on the real robot; speed caps enforced on the ESP32 |
| 6 Vision | Person detection + opt-in owner recognition, measured accuracy |
| 7 Expression | Sounds, lights and moves per state, tested on the real robot |
| 8 Autonomy L2 | Following in a cleared room; **B's hardware cutoff required beyond this** |
| 9 Dashboard | LAN only, with login, e-stop button, mute, memory view |
| 10–11 | Reliability, then research (mapping, docking) only if earlier gates hold |

## 12. Major safety considerations

- The language model **never** produces motor values, only names from a fixed list. The supervisor and the ESP32 apply hard limits independently.
- Until B is built: **no unattended movement**, low speed cap, cleared floor, no stairs or pets nearby.
- Batteries: never reuse a swollen or unknown cell; don't touch the Sphero charging circuit without its specs.
- Camera and mic: processing indicator light, mute control, no continuous cloud upload, faces only with consent.
- Network: dashboard and translator stay on the home network with a login; API keys never in the repo.

## 13. Recommended next steps

1. **You:** the photo and measurement list in section 3 (10 minutes, nothing destructive).
2. **You decide:** voice modes. You asked earlier for **no talking, like the real BB-8**; this brief lists human-speech and hybrid modes. My recommendation: **droid beeps as the default**, with speech as an off-by-default mode added later only if you want it. The beep-only version is already built.
3. **Me, now, with your OK:** Phase 1 foundation (HAL, simulator, safety supervisor, tests). This reorganizes the repo into the brief's folder layout, which is a large change to your public repo, so I'll confirm before doing it.

## Confirmed facts so far

- [FACT] Charger label: Sphero model R001WC, 5 V DC 500 mA (read by owner) → robot is a Sphero BB-8 R001.
- [FACT] `spherov2` has a BB-8 scanner (`scanner.find_BB8`), used in `brain/bb8_brain.py`.
- [SIM] Follow-me tuner, memory, moods and the beep engine pass 42 simulated tests. **Nothing has been tested on the physical robot.**
