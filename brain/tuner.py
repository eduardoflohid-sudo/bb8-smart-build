"""
Follow-me that learns from its mistakes.

After every follow session (30 s or longer) BB-8 scores itself:
  - losses:  how often it lost you (per minute)
  - zig-zag: how often it turned left, then right, then left again (per minute)
  - too close: how much of the time you looked much bigger than the stop size
Lower score = better.

Then it runs a small experiment: it changes ONE setting by one small step, picked
from what went wrong, and uses that for the next 2 sessions. If those scored at
least 5% better, it keeps the change. If not, it puts the old value back and
won't try that same change again for the next 5 sessions.
Every setting has hard limits, so it can never tune itself into anything unsafe.
"""

import time

BOUNDS = {"TURN_GAIN": (0.30, 0.90), "SPEED_GAIN": (120, 260),
          "TARGET_BOX_H": (0.40, 0.70), "FOLLOW_MAX_SPEED": (40, 100)}   # 100 = hard safety cap
STEP = {"TURN_GAIN": 0.05, "SPEED_GAIN": 15, "TARGET_BOX_H": 0.03, "FOLLOW_MAX_SPEED": 8}
MIN_SESSION_S = 30
TRIAL_SESSIONS = 2
SKIP_FAILED = 5                    # after a failed experiment, don't retry it for 5 sessions
GOOD_ENOUGH = 0.5                  # below this score there's nothing worth fixing


def _clamp(p, v):
    lo, hi = BOUNDS[p]
    return round(max(lo, min(hi, v)), 3)


class FollowTuner:
    def __init__(self, store: dict, defaults: dict, log=lambda *a, **k: None):
        self.s = store                     # memory.data["tuning"], saved with the rest of memory
        self.log = log
        self.s.setdefault("params", dict(defaults))
        for k, v in defaults.items():
            self.s["params"].setdefault(k, v)
        self.s.setdefault("best_score", None)
        self.s.setdefault("trial", None)
        self.s.setdefault("history", [])
        self.s.setdefault("cooldown", {})  # experiments that failed recently: "TURN_GAIN-" -> sessions left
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
            self.lost_side += 1            # slipped out the side: turning too slowly
        else:
            self.lost_far += 1             # got away ahead: rolling too slowly

    # ---------- after the session: score, judge the experiment, maybe start a new one ----------
    def end(self):
        """Returns a short sentence BB-8 can say when it keeps an improvement, else None."""
        if self.t0 is None:
            return None
        dur = time.time() - self.t0
        self.t0 = None
        if dur < MIN_SESSION_S:
            return None
        mins = dur / 60
        m = {"loss_pm": (self.lost_side + self.lost_far) / mins, "zig_pm": self.zig / mins,
             "close_frac": self.close / max(self.frames, 1), "side": self.lost_side, "far": self.lost_far}
        score = round(3 * m["loss_pm"] + m["zig_pm"] + 10 * m["close_frac"], 3)
        self.s["history"].append({"t": round(time.time()), "dur": round(dur), "score": score,
                                  **{k: round(v, 3) for k, v in m.items()}, "params": dict(self.params)})
        del self.s["history"][:-50]
        self.log("follow_score", score=score, minutes=round(mins, 1))

        said = None
        trial = self.s["trial"]
        if trial:
            trial["scores"].append(score)
            if len(trial["scores"]) >= TRIAL_SESSIONS:
                avg = sum(trial["scores"]) / len(trial["scores"])
                base = self.s["best_score"]
                p = trial["param"]
                if base is None or avg < base * 0.95:
                    self.s["best_score"] = avg
                    self.log("tuner_keep", param=p, old=trial["old"], new=trial["new"], score=round(avg, 3), was=base)
                    said = "I think I'm getting better at following you!"
                else:
                    self.params[p] = trial["old"]
                    sign = "+" if trial["new"] > trial["old"] else "-"
                    self.s["cooldown"][p + sign] = SKIP_FAILED   # don't retry this for a while
                    self.log("tuner_revert", param=p, back_to=trial["old"], score=round(avg, 3), best=base)
                self.s["trial"] = None
        else:
            b = self.s["best_score"]
            self.s["best_score"] = score if b is None else round(0.7 * b + 0.3 * score, 3)

        cd = self.s["cooldown"]
        for k in list(cd):
            cd[k] -= 1
            if cd[k] <= 0:
                del cd[k]
        if self.s["trial"] is None and score > GOOD_ENOUGH:
            self._new_trial(m)
        return said

    def _new_trial(self, m):
        parts = {"side": 3 * m["side"], "far": 3 * m["far"], "zig": m["zig_pm"], "close": 10 * m["close_frac"]}
        fixes = {"side": ("TURN_GAIN", +1), "far": ("SPEED_GAIN", +1),
                 "zig": ("TURN_GAIN", -1), "close": ("TARGET_BOX_H", -1)}
        for worst in sorted(parts, key=parts.get, reverse=True):   # biggest problem first
            if parts[worst] <= 0:
                return
            p, direction = fixes[worst]
            if worst == "far" and self.params["SPEED_GAIN"] >= BOUNDS["SPEED_GAIN"][1]:
                p = "FOLLOW_MAX_SPEED"     # already accelerating hard: allow a bit more top speed
            old = self.params[p]
            new = _clamp(p, old + direction * STEP[p])
            if new != old and p + ("+" if direction > 0 else "-") not in self.s["cooldown"]:
                break                      # found an experiment worth trying
        else:
            return
        self.params[p] = new
        self.s["trial"] = {"param": p, "old": old, "new": new, "scores": [], "why": worst}
        self.log("tuner_try", param=p, old=old, new=new, because=worst)

    def summary(self):
        h = self.s["history"]
        if len(h) < 2:
            return "Not enough follow sessions yet to measure progress."
        first = sum(x["score"] for x in h[:3]) / min(3, len(h))
        last = sum(x["score"] for x in h[-3:]) / min(3, len(h))
        trend = "better" if last < first * 0.9 else "worse" if last > first * 1.1 else "about the same"
        return (f"Follow sessions: {len(h)}. Mistake score went from {first:.2f} to {last:.2f} ({trend}). "
                f"Current settings: {self.params}.")
