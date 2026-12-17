"""
Follow-me that learns from its mistakes.

During every follow session (30 s or longer) BB-8 counts its own mistakes:
  - zig-zag:   turned left, then right, then left again within a second (turning too hard)
  - lost out the side: you slipped out the edge of the picture (turning too gently)
  - too close: you looked much bigger than the stop size (speeding up too hard)
  - fell behind: you got away straight ahead (speeding up too gently)

After the session it nudges the setting each mistake points to, one small step,
like a thermostat: too much zig-zag -> turn a bit more gently; lost you out the
side without zig-zagging -> turn a bit harder. Over about 10 sessions it settles
where those mistakes balance out for your home and the way you walk.

Why not "try a change and compare scores"? Tested in the simulation, a session's
score swings a lot depending on how you happened to walk, far more than one small
change improves it, so comparing scores mostly measured luck. The mistakes above
point straight at the setting to fix, so they work with much less data.

Safety: every setting has hard limits. It also remembers the settings with the
best average so far, and goes back to them if the last 5 sessions are clearly worse.
"""

import time

BOUNDS = {"TURN_GAIN": (0.30, 0.90), "SPEED_GAIN": (120, 260),
          "TARGET_BOX_H": (0.40, 0.70), "FOLLOW_MAX_SPEED": (40, 100)}   # 100 = hard safety cap
STEP = {"TURN_GAIN": 0.05, "SPEED_GAIN": 15}
MIN_SESSION_S = 30
ZIG_HIGH = 3.0        # zig-zags per minute above this = turning too hard
ZIG_LOW = 2.2         # below this, losing you out the side = turning too gently
CLOSE_HIGH = 0.15     # more than 15% of the time too close = speeding up too hard
CLOSE_LOW = 0.05
WINDOW = 5            # sessions averaged for the safety net
WORSE = 1.3           # 30% worse (and at least 1 point) than the best average -> go back to the best settings


def _clamp(p, v):
    lo, hi = BOUNDS[p]
    return round(max(lo, min(hi, v)), 3)


def _mean(xs):
    return sum(xs) / len(xs)


class FollowTuner:
    def __init__(self, store: dict, defaults: dict, log=lambda *a, **k: None):
        self.s = store                     # memory.data["tuning"], saved with the rest of memory
        self.log = log
        self.s.setdefault("params", dict(defaults))
        for k, v in defaults.items():
            self.s["params"].setdefault(k, v)
        self.s.setdefault("history", [])
        self.s.setdefault("best", None)    # {"params": ..., "avg": ...}
        self.s.setdefault("said_at", None)
        self.t0 = None

    @property
    def params(self):
        return self.s["params"]

    # ---------- called by the brain during a follow session ----------
    def start(self):
        self.t0 = time.time()
        self.frames = self.close = self.zig = 0
        self.lost_side = self.lost_far = 0
        self.last_sign, self.last_turn_t = 0, 0.0

    def frame(self, h):
        """One frame where the person was seen, with their box height."""
        if self.t0 is None:
            return
        self.frames += 1
        if h > self.params["TARGET_BOX_H"] + 0.15:
            self.close += 1

    def turned(self, direction):
        """direction: +1 right, -1 left."""
        if self.t0 is None:
            return
        now = time.time()
        if self.last_sign and direction != self.last_sign and now - self.last_turn_t < 1.0:
            self.zig += 1
        self.last_sign, self.last_turn_t = direction, now

    def lost(self, last_x, last_h):
        """Lost the person for more than a second. Where were they last?"""
        if self.t0 is None:
            return
        if abs(last_x) > 0.6:
            self.lost_side += 1            # slipped out the side
        else:
            self.lost_far += 1             # got away ahead

    # ---------- after the session ----------
    def end(self):
        """Returns a short sentence for the translator (with proud beeps) when it has clearly improved, else None."""
        if self.t0 is None:
            return None
        dur = time.time() - self.t0
        self.t0 = None
        if dur < MIN_SESSION_S:
            return None
        mins = dur / 60
        zig_pm = self.zig / mins
        close = self.close / max(self.frames, 1)
        score = round(3 * (self.lost_side + self.lost_far) / mins + zig_pm + 10 * close, 3)
        h = self.s["history"]
        h.append({"t": round(time.time()), "dur": round(dur), "score": score, "zig_pm": round(zig_pm, 2),
                  "close": round(close, 3), "side": self.lost_side, "far": self.lost_far,
                  "params": dict(self.params)})
        del h[:-60]
        self.log("follow_score", score=score, minutes=round(mins, 1))

        # safety net: remember the best settings, go back if things got clearly worse
        if len(h) >= WINDOW and not any(x.get("reset") for x in h[-WINDOW:]):   # 5 fresh sessions after a reset
            recent = _mean([x["score"] for x in h[-WINDOW:]])
            best = self.s["best"]
            if best is None or recent < best["avg"]:
                self.s["best"] = {"params": dict(self.params), "avg": round(recent, 3)}
            elif recent > best["avg"] * WORSE + 1.0 and self.params != best["params"]:
                self.log("tuner_reset", back_to=best["params"], recent=round(recent, 2), best=best["avg"])
                self.s["params"].update(best["params"])
                for x in h[-WINDOW:]:
                    x["reset"] = True          # don't let these sessions trigger it again
                return None

        # thermostat: nudge what the mistakes point to
        if zig_pm > ZIG_HIGH:
            self._nudge("TURN_GAIN", -1, "zig-zag")
        elif self.lost_side and zig_pm < ZIG_LOW:
            self._nudge("TURN_GAIN", +1, "lost you out the side")
        if close > CLOSE_HIGH:
            self._nudge("SPEED_GAIN", -1, "got too close")
        elif self.lost_far and close < CLOSE_LOW:
            self._nudge("SPEED_GAIN", +1, "fell behind")

        # say so once it's clearly better than when it started (or than the last time it said so)
        if len(h) >= 6:
            ref = self.s["said_at"] or _mean([x["score"] for x in h[:3]])
            now_avg = _mean([x["score"] for x in h[-3:]])
            if now_avg < ref * 0.8:
                self.s["said_at"] = now_avg
                return "I think I'm getting better at following you!"
        return None

    def _nudge(self, p, direction, why):
        old = self.params[p]
        new = _clamp(p, old + direction * STEP[p])
        if new != old:
            self.params[p] = new
            self.log("tuner_nudge", param=p, old=old, new=new, because=why)

    def summary(self):
        h = self.s["history"]
        if len(h) < 2:
            return "Not enough follow sessions yet to measure progress."
        first = _mean([x["score"] for x in h[:3]])
        last = _mean([x["score"] for x in h[-3:]])
        trend = "better" if last < first * 0.9 else "worse" if last > first * 1.1 else "about the same"
        return (f"Follow sessions: {len(h)}. Mistake score went from {first:.2f} to {last:.2f} ({trend}). "
                f"Current settings: {self.params}.")
