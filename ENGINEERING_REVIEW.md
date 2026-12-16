# BB-8 smart build: engineering design review (v2)

Goal: a stock-looking Sphero BB-8 (R001) that sees, hears, talks, follows people and finds things, with **nothing added to the outside**.

v1 put everything in the head. This review asks where each part *should* go, based on physics, not convenience.

---

## 1. The physics that decides everything

### 1.1 Mass in the ball is cheap. Mass in the head is expensive.
- BB-8's ball is a **pendulum robot**: the drive cart hangs low inside the shell, and the motors tilt it to roll. Weight added **low on the cart, centered** makes it *more* stable (a longer, heavier pendulum). The only costs are a bit less acceleration and a bit more battery draw.
- The head rides on the shell, held only by **magnets through about 2–3 mm of plastic**. Every gram up there:
  - adds sideways force in turns (F = m·a), which tries to slide it off,
  - raises the head's center of gravity, which tips it in hard stops,
  - pulls on a magnet hold whose strength we **don't know yet**.

### 1.2 There are no wires between head and ball. Ever.
The shell rotates between them. Anything in the head needs its **own power and its own radio**. That's what makes "just move parts to the body" harder than it sounds: splitting parts between head and ball means two boards, two power systems, and a way to send power across a spinning shell.

### 1.3 Some parts *must* be in the head
| Part | Must it be in the head? | Why |
|---|---|---|
| Camera | **Yes** | The shell is opaque and spins. Only the head has a steady view forward. |
| Microphone | **Better in head** | Inside the ball it hears motor whine and the shell rolling on the floor right next to it. |
| Speaker | No | Sound comes out through a 1.5 mm shell, muffled but audible. Has to be tested. |
| Battery | **No**, if power can be sent across the shell | It's the heaviest part (4–6 g). |
| Amplifier | Goes with the speaker | — |

### 1.4 v1 mistakes this review fixes
1. **The battery was high and to the back of the head.** That's the worst spot for tipping. Heavy parts belong lowest and centered over the magnets.
2. **No measured weight limit.** "~15 g" was a guess. A proper design starts with measurements.
3. **No thermal check.** An ESP32 streaming video makes about 0.8 W inside a sealed 45 mm dome. It will get warm. Plan an air path.

---

## 2. Phase 0: measure before building (one afternoon, no damage)

These four numbers decide the design. Don't buy parts until you have them.

| # | Test | How | Pass for Plan A |
|---|---|---|---|
| 1 | **Head payload** | Tape coins *inside* the head, low and centered. A US nickel is 5.0 g, a penny 2.5 g. Drive in the app: full-speed straight, hard stop, tight circles, over a rug edge. Add 2.5 g at a time until the head falls off. | Holds **≥ 22 g** extra (14 g of parts plus 50% margin) |
| 2 | **Stock head mass** | Kitchen scale (0.1 g resolution). | Just record it |
| 3 | **Head interior space** | Open the head (guide, section 3). Measure the free height and diameter with calipers or a ruler. | Fits a 21 × 18 × 15 mm board standing up |
| 4 | **Ball interior space** | Pause the teardown video on the open ball. Estimate the clear space under and around the cart against the 73 mm shell. | Room for a 30 × 20 × 6 mm battery + 20 mm coil |

Write the results down. Everything below branches on them.

---

## 3. Options compared

| | **A. Head-only, low-CG layout** | **A+. Head-only + stronger magnets** | **B. Power from the body** |
|---|---|---|---|
| What changes | Everything in the head, battery at the very bottom, centered | A, plus stronger N52 neodymium magnets inside the head base | Ball gets a battery, a **wireless power transmitter on the mast**, and a small voice board (XIAO ESP32-C3 + amp + speaker). Head keeps only camera + mic board and a receiver coil: **no battery, no speaker** |
| Head mass added | ~14 g | ~14 g (and a higher payload limit) | **~8 g** |
| Open the sealed ball? | No | No | **Yes**: cut the seam, reseal, rebalance |
| Runtime | 1–2 h head, stock ball | same | Shared battery, probably 45–90 min |
| Reversible? | Yes | Yes | Hard |
| Difficulty | Low | Low–medium | **High** |
| Main risk | Head falls off in hard turns | More drag on the shell, so slower and more battery draw | Coil next to magnets loses efficiency and heats up; resealing the ball |

**How power crosses the shell (Plan B):** the mast's magnet cap always sits right under the head, because that's what holds the head on. Mount a small wireless-power transmitter coil (5 V, ~600 mA class, 20–25 mm) around the mast cap. Mount the receiver coil in the head base, around the magnets. The gap is shell (~2 mm) plus slide pads (~1 mm), and these modules work at 2–8 mm. Alignment comes free, since the magnets already center the head over the mast. Expect 40–60% efficiency, so about 1.5 W from the ball to deliver 0.8 W to the head.

---

## 4. Recommendation

**Start with Plan A, decided by test #1.**

- **Payload ≥ 22 g:** build Plan A. It's the simplest, fully reversible, and the ball stays sealed and balanced from the factory.
- **12–22 g:** build **A+**. Stronger magnets are an inside-only change. Re-run the payload test after.
- **Under 12 g:** go to **Plan B**. Moving the battery to the body is then worth opening the ball.

Why not start with B: it saves about 6 g but means cutting open a sealed, factory-balanced ball, adding a second power system, and handling heat and efficiency losses at the coil. A robotics engineer only pays that cost after a measurement proves it's needed.

---

## 5. Plan A layout (corrected)

Head, viewed from the side. Front is the eye.

```
            ┌──────── dome ────────┐
           /   XIAO board standing  \      ← top: lightest parts only
          |    up behind the eye     |
          |  [camera]→ big eye lens  |
          |   amp (flat on wall)     |
          |  ─────────────────────── |
          |  LiPo, FLAT, CENTERED    |     ← heaviest part lowest,
          |  speaker ↓  magnets  sw  |       directly over the magnets
           \______ slide pads _______/
                 ▲ ▲ mast magnets (in ball)
```

Rules:
1. **CG low and centered.** Battery flat on the floor of the head, centered between the magnets. Board vertical, near the center line.
2. **Weigh as you build.** Stay under the payload limit from test #1, minus 30%.
3. **Heat.** Put the mic port and speaker grille under the rim. They double as vents. Turn the camera off when it's not needed (firmware: camera sleeps between commands and only streams in follow mode).
4. **Balance.** Put the head on a pencil tip at its magnet center. It should sit level. If not, shift the battery.

## 6. Power budget (Plan A, 200 mAh head battery)

| Mode | Head draw (est.) | Head runtime |
|---|---|---|
| Idle, listening (Wi-Fi on, camera off) | ~100 mA | ~2 h |
| Find / read (short camera bursts) | ~150 mA avg | ~1.3 h |
| Follow me (camera streaming 5–8 fps) | ~230 mA | ~50 min |

The ball's runtime is unchanged in Plan A. Both charge at the same time: ball on its stand, head on USB-C.

## 7. Follow-me control (applies to every plan)

- **Sense:** the head streams JPEG at 5–8 fps to the brain. A small person detector (YOLO-nano class or MediaPipe) runs on your Mac in ~20 ms per frame.
- **Control (10 Hz, over Bluetooth):**
  - heading += k₁ × (person's x-offset from image center)
  - speed = k₂ × (target box height − current box height), clamped to 0–80 of 255 indoors, which keeps about 1 m of distance
- **Safety:** stop if the person is lost for more than 1 s, at a cliff or stair edge (keep it on one floor), or on a "BB-8, stop" command. Max speed stays low indoors.
- **Latency budget:** about 150 ms camera→Wi-Fi + 20 ms detect + 30 ms BLE. That's fine at walking pace.

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| Head falls off in turns | Medium | Phase 0 test; A+ magnets; cap acceleration in the brain |
| Head too hot | Medium | Camera duty-cycling, rim vents; measure with a thermometer after 20 min of follow mode |
| Wi-Fi drops inside the dome | Low | ESP32-S3 antenna near the dome top, away from the magnets |
| Mic hears motor noise | Medium | Mic in head, far from the drive; brain ignores audio while rolling |
| Follow mode bumps people or pets | Low | Low speed cap, stop on lost target |
