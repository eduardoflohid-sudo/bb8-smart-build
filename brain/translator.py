"""
The droid translator: BB-8 only beeps, and this little web page shows what the beeps mean,
like subtitles in the films. It's how "find my stuff" and "read it for me" give you words
without BB-8 ever talking.

Open http://localhost:8088 on the Mac running the brain. To read it on your phone, set
TRANSLATOR_HOST = "0.0.0.0" in bb8_brain.py and open http://<your Mac's IP>:8088 on the
same Wi-Fi. (Then anyone on your Wi-Fi can read it, including labels it read for you.)
"""

import json
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ICONS = {"happy": "😊", "excited": "🤩", "curious": "🤔", "sad": "😢", "scared": "😨", "alert": "❗",
         "thinking": "💭", "sleepy": "😴", "proud": "😎", "love": "🧡", "yes": "👍", "no": "👎"}

PAGE = """<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>BB-8 translator</title>
<style>
body{margin:0;font:17px/1.45 system-ui,sans-serif;background:#14161a;color:#eee}
header{padding:14px 18px;background:#f26a1b;color:#111;font-weight:700}
#now{padding:22px 18px;font-size:24px;min-height:70px;border-bottom:1px solid #333}
#now .b{display:block;font-size:15px;color:#f9a66c;font-style:italic;margin-bottom:6px}
ol{list-style:none;margin:0;padding:8px 18px}li{padding:8px 0;border-bottom:1px solid #26292f;color:#bbb}
li small{color:#777;margin-right:8px}
</style></head><body><header>BB-8 translator</header><div id="now">Waiting for BB-8 to beep...</div><ol id="log"></ol>
<script>
let after=0;const now=document.getElementById('now'),log=document.getElementById('log');
function line(x,big){const el=document.createElement(big?'div':'li');
 if(!big){const s=document.createElement('small');s.textContent=x.time;el.appendChild(s);}
 const b=document.createElement('span');b.className='b';b.textContent=x.icon+' '+x.beeps+(big?'':' ');el.appendChild(b);
 el.appendChild(document.createTextNode(x.text||''));return el;}
async function poll(){try{const r=await fetch('/lines?after='+after);const xs=await r.json();
 for(const x of xs){after=x.id;now.replaceChildren(...line(x,true).childNodes);log.prepend(line(x,false));
  while(log.children.length>40)log.lastChild.remove();}}catch(e){}setTimeout(poll,800);}
poll();
</script></body></html>"""


def beep_text(emotion, syllables):
    """What the beeps look like written down: 'bee-doo-weep!'"""
    sounds = {"sad": ["bwoo", "doo", "oooh"], "sleepy": ["mmm", "bwooo", "zzz"],
              "no": ["bwoo", "bwaa"], "curious": ["bee", "doo", "wip"], "scared": ["bip", "eek", "brrt"],
              "thinking": ["bip", "boop", "dit"]}.get(emotion, ["bee", "doo", "weep", "bip", "dwee"])
    words = [sounds[i % len(sounds)] for i in range(max(1, syllables))]
    end = {"curious": "?", "sad": "...", "sleepy": "...", "excited": "!!"}.get(emotion, "!")
    return "-".join(words[:6]) + end


class Translator:
    def __init__(self, host="127.0.0.1", port=8088, enabled=True):
        self.lines = deque(maxlen=60)
        self.next_id = 1
        self.lock = threading.Lock()
        self.enabled = enabled
        if enabled:
            try:
                self.server = ThreadingHTTPServer((host, port), self._handler())
                threading.Thread(target=self.server.serve_forever, daemon=True).start()
                print(f"Translator: http://{'localhost' if host == '127.0.0.1' else host}:{port}")
            except OSError as e:
                print(f"(translator page off: {e})")

    def show(self, emotion, text=None, syllables=3):
        """Record what BB-8 just 'said' in beeps, and what it means."""
        x = {"emotion": emotion, "icon": ICONS.get(emotion, "🔊"), "beeps": beep_text(emotion, syllables),
             "text": text or "", "time": time.strftime("%H:%M")}
        print(f"BB-8: {x['beeps']}" + (f"   ({text})" if text else ""))
        with self.lock:
            x["id"] = self.next_id
            self.next_id += 1
            self.lines.append(x)
        return x

    def since(self, after):
        with self.lock:
            return [x for x in self.lines if x["id"] > after]

    def _handler(self):
        tr = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.path.startswith("/lines"):
                    try:
                        after = int(self.path.partition("after=")[2] or 0)
                    except ValueError:
                        after = 0
                    body, kind = json.dumps(tr.since(after)).encode(), "application/json"
                elif self.path in ("/", "/index.html"):
                    body, kind = PAGE.encode(), "text/html; charset=utf-8"
                else:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        return H
