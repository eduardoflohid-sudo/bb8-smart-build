"""
BB-8 memory: what happened, what it learned, and where things usually are.

Everything lives in one folder on your computer (bb8_memory/ next to the brain):
  events.jsonl  - one line per thing that happened (seen someone, found keys, lost you...)
  memory.json   - lessons, diary, item locations, daily routine, tuning, personality
Delete the folder to make BB-8 forget everything.
"""

import json
import os
import re
import threading
import time
from datetime import datetime

REFLECT_EVERY_S = 20 * 3600       # think about the day at most about once a day
MIN_EVENTS_TO_REFLECT = 10
MAX_LESSONS = 10

REFLECT_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["lessons", "diary"],
    "properties": {
        "lessons": {"type": "array", "items": {"type": "string"}},
        "diary": {"type": "string"},
    },
}


def _item_key(item: str) -> str:
    k = re.sub(r"^(my|the|our|your)\s+", "", item.lower().strip(" .!?"))
    return re.sub(r"s$", "", k)            # "keys" and "key" are the same thing


class Memory:
    def __init__(self, folder: str):
        self.dir = folder
        os.makedirs(folder, exist_ok=True)
        self.events_path = os.path.join(folder, "events.jsonl")
        self.path = os.path.join(folder, "memory.json")
        self.lock = threading.Lock()
        self._last_hour_mark = 0.0
        self.data = {"lessons": [], "diary": [], "items": {}, "hours": [0] * 24,
                     "tuning": {}, "persona": {}, "last_reflect": 0}
        if os.path.exists(self.path):
            try:
                with open(self.path) as f:
                    self.data.update(json.load(f))
            except (OSError, json.JSONDecodeError):
                print("memory.json couldn't be read. Starting fresh; old file kept as memory.json.bad")
                os.replace(self.path, self.path + ".bad")

    # ---------- saving ----------
    def save(self):
        with self.lock:
            tmp = self.path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(self.data, f, indent=1)
            os.replace(tmp, self.path)        # never leaves a half-written file

    # ---------- event log ----------
    def log(self, kind: str, **info):
        line = json.dumps({"t": round(time.time(), 1), "kind": kind, **info})
        with self.lock, open(self.events_path, "a") as f:
            f.write(line + "\n")

    def events_since(self, since: float, limit: int = 400):
        if not os.path.exists(self.events_path):
            return []
        out = []
        with open(self.events_path) as f:
            for line in f:
                try:
                    e = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if e.get("t", 0) > since:
                    out.append(e)
        return out[-limit:]

    @staticmethod
    def describe(events):
        lines = []
        for e in events:
            when = datetime.fromtimestamp(e["t"]).strftime("%a %H:%M")
            rest = ", ".join(f"{k}={v}" for k, v in e.items() if k not in ("t", "kind"))
            lines.append(f"{when} {e['kind']}" + (f" ({rest})" if rest else ""))
        return "\n".join(lines)

    # ---------- where things are ----------
    def remember_item(self, item: str, where: str):
        spots = self.data["items"].setdefault(_item_key(item), [])
        spots.append({"where": where, "t": round(time.time())})
        del spots[:-5]                       # keep the last 5 places
        self.save()

    def item_hints(self, item: str):
        seen, hints = set(), []
        for s in reversed(self.data["items"].get(_item_key(item), [])):
            if s["where"].lower() not in seen:
                seen.add(s["where"].lower())
                hints.append(s["where"])
        return hints[:3]

    # ---------- daily routine ----------
    def saw_someone(self):
        now = time.time()
        if now - self._last_hour_mark > 600:  # count each 10-minute stretch once
            self._last_hour_mark = now
            self.data["hours"][datetime.now().hour] += 1

    def busy_hours(self):
        h = self.data["hours"]
        top = max(h)
        return [i for i, c in enumerate(h) if top >= 5 and c >= top * 0.5]

    # ---------- what goes to Claude ----------
    def context(self, persona_summary: str = "") -> str:
        parts = []
        if self.data["lessons"]:
            parts.append("Things you've learned from experience:\n" + "\n".join(f"- {l}" for l in self.data["lessons"]))
        if persona_summary:
            parts.append(persona_summary)
        busy = self.busy_hours()
        if busy:
            parts.append("People are usually around at these hours: " + ", ".join(f"{h}:00" for h in busy))
        if self.data["diary"]:
            parts.append("Your most recent diary entry: " + self.data["diary"][-1]["text"])
        return "\n\n".join(parts)

    # ---------- nightly reflection ----------
    def maybe_reflect(self, ask_text, persona_summary="") -> bool:
        """ask_text(system, prompt, schema) -> dict or None. Returns True if it reflected."""
        if time.time() - self.data["last_reflect"] < REFLECT_EVERY_S:
            return False
        events = self.events_since(self.data["last_reflect"])
        if len(events) < MIN_EVENTS_TO_REFLECT:
            return False
        print("Reflecting on the day...")
        current = "\n".join(f"- {l}" for l in self.data["lessons"]) or "(none yet)"
        result = ask_text(
            "You are the memory of a small BB-8 home robot. You turn its day into lessons that make "
            "it more helpful and more like a good companion tomorrow.",
            f"Here is what happened since you last reflected:\n{self.describe(events)}\n\n"
            f"Lessons you already have:\n{current}\n\n{persona_summary}\n\n"
            f"Return the full, updated list of at most {MAX_LESSONS} short, specific lessons "
            "(keep good old ones, merge duplicates, drop ones the new events prove wrong). Good lessons "
            "are concrete: where things tend to be, when people are home, what people ask for, where "
            "following goes wrong. Also write a 2-3 sentence diary entry about the day, as BB-8's "
            "beeps would translate: cheerful, brave and loyal.",
            REFLECT_SCHEMA)
        if not result:
            return False
        self.data["lessons"] = [l.strip() for l in result["lessons"] if l.strip()][:MAX_LESSONS]
        self.data["diary"].append({"t": round(time.time()), "text": result["diary"].strip()})
        del self.data["diary"][:-14]
        self.data["last_reflect"] = time.time()
        self.save()
        self.log("reflected", lessons=len(self.data["lessons"]))
        return True
