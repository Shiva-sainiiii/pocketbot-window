"""Android wale Momo jaisa floating bot: face, chatter, routines aur Google ki Leda voice."""
import io, os, re, json, time, wave, math, random, base64, hashlib, datetime, urllib.request
import numpy as np
import agent

CREAM, ORANGE, BROWN, CHEEK, KEY = "#fff4e0", "#ff6b1a", "#3e2723", "#f29c6b", "#010203"
LINES = ["Oye! Koi kaam do na", "Main bore ho raha hoon", "Pssst... main yahin hoon", "Aaj momos khilaoge?",
         "Paani piya aapne?", "Chalo kuch masti karein"]
ROUTINES = agent.BASE / "routines.json"


# ---------- cute voice (sirf Google, koi doosri awaaz nahi) ----------
def leda(text):
    """(samples, rate) ya None. Ek baar bani line cache se chalti hai, quota bachta hai."""
    cache = agent.BASE / "voice_cache" / (hashlib.sha1(text.encode()).hexdigest() + ".bin")
    data = cache.read_bytes() if cache.exists() else None
    for model in ("gemini-3.8-flash-lite-tts", "gemini-3.8-flash-tts"):
        if data:
            break
        body = {"contents": [{"role": "user", "parts": [{"text": text, "speechMetadata": {"style": "a playful, cheeky, cute little kid"}}]}],
                "generationConfig": {"responseModalities": ["AUDIO"],
                                     "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": "Leda"}}}}}
        req = urllib.request.Request(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                                     json.dumps(body).encode(), {"Content-Type": "application/json", "x-goog-api-key": agent.API_KEY})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                j = json.load(r)
            data = base64.b64decode(j["candidates"][0]["content"]["parts"][0]["inlineData"]["data"])
            cache.parent.mkdir(exist_ok=True)
            cache.write_bytes(data)
        except Exception as e:
            print("cute voice nahi bani:", str(e)[:80])
    if not data:
        return None
    rate = 24000
    if data[:4] == b"RIFF":
        with wave.open(io.BytesIO(data)) as w:
            rate, data = w.getframerate(), w.readframes(w.getnframes())
    return np.frombuffer(data, "<i2"), rate


# ---------- routines: "routine good night matlab ..." ----------
def _clean(s):
    return s.lower().replace("momo", "").strip(" .,!?।")


def routine(text):
    """(handled, task)"""
    saved = agent._jload(ROUTINES, {})
    m = re.match(r"^(?:routine|रूटीन)\s+(.+?)\s*(?:=|:| matlab | मतलब )\s*(.+)", text.strip(), re.I)
    if m:
        saved[_clean(m.group(1))] = m.group(2)
        ROUTINES.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
        return True, text
    steps = saved.get(_clean(text))
    return False, (f"Ye sab ek-ek karke karo: {steps}" if steps else text)


# ---------- face ----------
def draw(c, cx, cy, mode, level):
    t = time.time()
    pts = []
    for i in range(8):
        r = 46 * (0.91 + 0.06 * math.sin(t * 2.3 + i * 1.9) + 0.03 * math.sin(t * 3.7 + i * 3.1))
        pts += [cx + r * 1.08 * math.cos(i * math.pi / 4), cy + r * 1.08 * math.sin(i * math.pi / 4)]
    c.create_polygon(pts, fill=ORANGE, outline="", smooth=True)
    c.create_polygon(cx, cy - 32, cx + 34, cy + 8, cx + 22, cy + 28, cx - 22, cy + 28, cx - 34, cy + 8, fill=CREAM, outline="", smooth=True)
    for dx in (-7, 0, 7):
        c.create_line(cx + dx, cy - (30 if dx == 0 else 26), cx + dx * 1.5, cy - 37, fill=ORANGE, width=2)
    for s in (-1, 1):
        c.create_rectangle(cx + s * 26 - 5, cy + 6, cx + s * 26 + 5, cy + 11, fill=CHEEK, outline="")
        ex, ey = cx + s * 13, cy - 2
        if mode == "speaking" or (mode == "idle" and t % 11 > 9.8):          # khush aankhen
            c.create_arc(ex - 6, ey - 3, ex + 6, ey + 7, start=0, extent=180, style="arc", width=3, outline=BROWN)
        elif mode == "idle" and t % 3.4 < 0.15:                              # blink
            c.create_line(ex - 5, ey, ex + 5, ey, fill=BROWN, width=3)
        else:
            r = 7 if mode in ("live", "hearing") else 5.5
            look = 3 * math.sin(t * 4) if mode in ("thinking", "acting") else 0
            c.create_oval(ex + look - r, ey - r, ex + look + r, ey + r, fill=BROWN, outline="")
            c.create_oval(ex + look, ey - 3, ex + look + 3, ey, fill=CREAM, outline="")
    if mode == "speaking":
        h = 4 + 9 * level
        c.create_oval(cx - 7, cy + 9, cx + 7, cy + 9 + h, fill=BROWN, outline="")
    else:
        c.create_arc(cx - 9, cy + 1, cx + 9, cy + 19, start=180, extent=180, fill=BROWN, outline="")


def greeting():
    """subah 9 se 10 ke beech din me ek baar"""
    mark, today = agent.BASE / "greeted.txt", datetime.date.today().isoformat()
    if datetime.datetime.now().hour != 9 or (mark.exists() and mark.read_text() == today):
        return None
    mark.write_text(today)
    return "Good morning! Aaj kya karna hai?"
