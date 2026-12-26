"""
Desktop Agent v2 (Jarvis / Skydive jaisa) - Gemini + Gemma free tier pool

Kya naya hai:
  * MODEL POOL: kai free models (Flash-Lite x2, Gemma, smart Flash) - limit lage to auto doosre pe switch
  * STREAMING: model ki line poori aate hi action turant execute hota hai (poora jawab ka wait nahi)
  * Kam calls: ek call me 8 tak actions, click_text (label se click), open_url, focus_window
  * UI Automation (Windows) + OCR: buttons/icons ke exact naam, coordinates guess nahi
  * Stuck detection: screen na badle to vision + smart model pe escalate
  * Daily quota Pacific time (Google ka reset) ke hisaab se, per-model

Run:  python agent.py "notepad kholo aur hello likho"
      python agent.py --models      (is API key me kaun se model IDs available hain)
"""
import os, io, re, sys, json, time, ctypes, difflib, platform, datetime, pathlib, webbrowser, subprocess, shutil
from collections import deque

try:
    if platform.system() == "Windows":
        ctypes.windll.shcore.SetProcessDpiAwareness(2)   # screenshot pixels == mouse pixels
except Exception:
    pass

import mss
import pyautogui
import pyperclip
from PIL import Image
from dotenv import load_dotenv
from google import genai
from google.genai import types

# ---------------- CONFIG ----------------
BASE = pathlib.Path(os.getenv("MOMO_HOME") or pathlib.Path(__file__).parent)   # installed app: %APPDATA%\Momo
load_dotenv(BASE / ".env")
API_KEY = os.getenv("GEMINI_API_KEY")
MAX_STEPS = int(os.getenv("AGENT_MAX_STEPS", "30"))
MAX_ACTIONS = 8                 # ek step (ek model call) me max actions
VISION_W = 1024                 # vision screenshot width
OCR_MAX_ITEMS = 80
UIA_ON = os.getenv("AGENT_UIA", "1") == "1"            # Windows UI Automation (exact control names)
PREFER_BULK = os.getenv("AGENT_PREFER_BULK", "0") == "1"  # 1 = text steps pehle Gemma pe (14.4K RPD)
USAGE_FILE = BASE / "usage.json"
# local counter dashboard se kam dikha sakta hai (same key kahin aur use ho to) -> RPD ka 90% hi plan karo
RPD_SAFETY = float(os.getenv("AGENT_RPD_SAFETY", "0.9"))
# voice STT ke liye Gemini models (comma separated, pehla chalta hai, quota/error pe agla)
STT_MODELS = [x.strip() for x in os.getenv("STT_GEMINI_MODELS", "gemini-3.1-flash-lite,gemini-3.5-flash-lite").split(",") if x.strip()]

# (model id / prefix, tier, RPM, TPM, RPD, vision)  -- AI Studio "Rate Limit" page ke numbers
# tier: main = roz ka kaam, bulk = bahut RPD wale, extra = chhota backup, smart = atakne pe escalate
# ID exact na ho to prefix se auto-match hoga. `python agent.py --models` se real IDs dekh lo.
POOL_SPEC = [
    ("gemini-3.5-flash-lite", "main", 15, 250_000, 500, True),
    ("gemini-3.1-flash-lite", "main", 15, 250_000, 500, True),
    ("gemma-4-31b",           "bulk", 30,  16_000, 14_400, False),
    ("gemma-4-26b",           "bulk", 30,  16_000, 14_400, False),
    ("gemini-2.5-flash-lite", "extra", 10, 250_000, 20, True),
    ("gemini-3.8-flash",      "smart",  5, 250_000, 20, True),
    ("gemini-3.6-flash",      "smart",  5, 250_000, 20, True),
    ("gemini-3-flash",        "smart",  5, 250_000, 20, True),
]

pyautogui.FAILSAFE = True   # mouse top-left corner = emergency stop
pyautogui.PAUSE = 0.05
STOP = False                # UI ka Stop button isse True karta hai

SYSTEM = """Tu ek Windows desktop control agent hai (Jarvis jaisa). User ka task screen dekhke step-by-step poora kar.

OUTPUT FORMAT (bahut zaroori): har line pe EK JSON object. Koi markdown, code fence ya explanation nahi.
Pehli line: {"thought": "chhota reason"}
Uske baad ek line = ek action, jaise:
{"action": "open_app", "name": "notepad"}
{"action": "type", "text": "hello", "enter": false}
{"action": "done", "summary": "kaam ho gaya"}
Actions line poori hote hi execute hote hain, isliye order sahi rakh. Ek step me max 8 actions.

Actions:
- click: "text" (screen pe dikhne wala label, exact) YA x,y. text ko prefer kar, wo coordinates se zyada reliable hai.
    Click ke baad batch yahin rok de (screen badalti hai), sirf tab aage action de jab "chain": true set kiya ho (jaise text field click karke seedha type).
- double_click, right_click: click jaise hi params
- type: text, enter (true/false, optional)   - focused field me type
- hotkey: keys (list)   e.g. ["ctrl","s"], ["enter"], ["alt","tab"]
- scroll: amount        (+ up, - down)
- open_app: name        (notepad, calc, chrome, whatsapp...)
- open_url: url         (browser me seedha link; search ke liye https://www.google.com/search?q=...)
- open_chrome: profile (profile ka naam ya email ka hissa, optional), url (optional)   <- Chrome ke alag profile me kholne ke liye YAHI use kar
- send_message: app (whatsapp), contact (naam), text   <- kisi ko message bhejna ho to poora kaam ye ek action karta hai (search, chat kholna, type, send). Manual steps mat bana.
- open_path: folder (naam, optional), sub (folder ke andar ka folder, optional), file (naam, optional)   <- PC ka folder/file kholne ke liye YAHI use kar (folder me file ho to dono de; pichle folder ke liye folder="__last__")
- reply_unread: max_chats   <- WhatsApp ke unread chats ka reply (sensitive/group chats khud chhod deta hai)
- converse: contact, goal (optional), max_turns   <- kisi dost se user ke behalf par lagataar WhatsApp baat
- close_app: name   <- app band karna (whatsapp, chrome, wps, notepad...)
- new_doc: app (wps/word/auto), title, text   <- naya Word document banake kholta hai (title/text pehle se bhara)
- focus_window: title   (window title ka hissa)
- wait: seconds
- need_vision           (OCR/UI list se kaam nahi chal raha, agle step me screenshot image bhej)
- ask_user: question    (kuch clear nahi ho to)
- done: summary         (task complete)
- open_app ke baad wo app apne aap focus me aa jata hai, focus_window ki zarurat nahi (sirf tab jab kisi doosri khuli window pe jaana ho).
- Jo actions screen dekhe bina safe hain (open_app -> hotkey -> type -> hotkey) unhe ek hi step me chain kar, taaki calls kam lagein.

Observation: 'UI controls' = exact naam + (x,y) (sabse reliable). 'OCR' = screen text + (x,y). Icons OCR me nahi aate, UI controls ya need_vision use kar.

Rules:
- risky=true SIRF tab jab kaam ulta na ho sake: delete, pay/purchase, format, install/uninstall, shutdown, personal data wala form submit. open/search/play/click/type/scroll kabhi risky nahi. Zyada permission mat maang.
- Pichla action fail/useless laga to alag tareeka try kar, same cheez repeat mat kar. History me "screen me badlav nahi" likha ho to approach badal.
- Agent ke apne terminal/CMD ya 'Desktop Agent' UI window ka text ignore kar.
- App 'khula hua' tabhi maan jab 'Active window title' me uska naam ho. Screen pe sirf word dikhna kaafi nahi.
- Notepad jaise editor me pehle se koi file khuli ho (title me file ka naam, 'Untitled' nahi) to pehle ctrl+n se naya tab bana, existing file me type mat kar.
- VISION mode me screenshot mil chuka hota hai: need_vision mat bol, seedha action de.
- WhatsApp/Telegram message = send_message action (consent wo khud handle karta hai). Email/post jaisa manual bhejna ho to uska Send step risky=true aur pehle recipient verify kar.
- 'done' tabhi bol jab result screen pe khud dekh liya ho. type/Enter ke saath usi step me done mat daal.
- Shortcuts pehle try kar: ctrl+l (address bar), ctrl+t (naya tab), ctrl+f (search), ctrl+n (naya), alt+tab.
- Agar user ka message computer ka kaam nahi hai (greeting, sawaal, baat-cheet), to bhi JSON hi de: {"action": "done", "summary": "chhota jawab user ki bhasha me"}.
- done ka summary ek chhota natural vaakya ho (use bolke sunaya jata hai), emoji/markdown nahi.
- Label chhota aur mukhya rakh (jaise 'Search', 'Send'), taaki app ke alag version/bhasha me bhi match ho. Text kai jagah ho sakta hai to 'index' (0,1,-1 = reading order) de.
- Jo text type/send karna hai wo Roman (English letters) Hinglish ya English me likh. Devanagari tabhi jab user saaf bole 'Hindi me likh'.
- WhatsApp/Telegram pe kisi ko message bhejna = sirf send_message action (risky confirm wo khud poochta hai). 'hello' jaisa text user bole to wahi text de.
- YouTube video: open_url me https://www.youtube.com/results?search_query=... kholo, phir pehle video pe click/Enter. Profile bola ho to open_chrome (profile + url) use kar.
"""

PLAN_HEAD = """Tu ek Windows desktop control agent hai (Jarvis jaisa). User ka PURA task tu EK HI BAAR me plan karke de. Executor tere har action ko line poori hote hi chalata hai aur har action ke baad tere diye 'expect' ka wait karta hai. Isliye click ke baad bhi agle actions de sakta hai, screen dobara dikhane ki zarurat nahi.

OUTPUT FORMAT: har line pe EK JSON object, koi markdown/explanation nahi.
Pehli line: {"thought": "puri baat ka chhota plan"}
Phir actions, har ek me optional "expect" (screen pe aane wala text), "expect_title" (window title ka hissa), "timeout" (seconds):
{"action": "open_app", "name": "whatsapp", "expect_title": "WhatsApp"}
{"action": "hotkey", "keys": ["ctrl", "f"]}
{"action": "type", "text": "Rajesh"}
{"action": "click", "text": "Send", "risky": true}
{"action": "done", "summary": "Rajesh ko message bhej diya", "expect": "optional: end me screen pe dikhne wala text"}

PLAN RULES:
- Tu abhi sirf current screen dekh raha hai, aage ki screens nahi. Jo label pakka pata ho wahi de. Keyboard shortcuts (ctrl+f, ctrl+l, enter, tab, down) label guess se zyada reliable hain, unhe prefer kar.
- 'expect' tabhi de jab pakka ho (galat expect plan tod deta hai). App kholne ke baad expect_title best hai.
- Plan chhota rakh (max 15 actions). Aakhri action done ho. Kuch confirm karna ho to ask_user.
- Contact/naam jaisa app me dikhega waisa type kar (aksar Latin: Rajesh, Devanagari nahi).
- Email/post manual bhejne wala step risky=true (WhatsApp/Telegram me send_message use kar).
"""
PLAN_SYSTEM = PLAN_HEAD + SYSTEM[SYSTEM.index("\nActions:\n"):]

# ---------------- USAGE TRACKING (per model, Pacific day) ----------------
def pt_today():
    try:
        from zoneinfo import ZoneInfo
        return datetime.datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()
    except Exception:
        return (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=8)).date().isoformat()

def _usage_load():
    try:
        d = json.loads(USAGE_FILE.read_text())
    except Exception:
        d = {}
    if not isinstance(d, dict) or d.get("day") != pt_today() or not isinstance(d.get("models"), dict):
        d = {"day": pt_today(), "models": {}}
    return d

USAGE = _usage_load()

def usage_inc(model_id, n=1):
    global USAGE
    if USAGE.get("day") != pt_today():
        USAGE = {"day": pt_today(), "models": {}}
    USAGE["models"][model_id] = USAGE["models"].get(model_id, 0) + n
    usage_save()

def usage_save():
    try:
        USAGE_FILE.write_text(json.dumps(USAGE))
    except Exception:
        pass

def usage_used(model_id):
    if USAGE.get("day") != pt_today():
        return 0
    return USAGE["models"].get(model_id, 0)

# ---------------- MODEL POOL ----------------
client = None
POOL = []
LAST_MODEL = ""

class M:
    def __init__(self, id_, tier, rpm, tpm, rpd, vision):
        self.id, self.tier, self.rpm, self.tpm, self.rpd, self.vision = id_, tier, rpm, tpm, rpd, vision
        self.short = id_.replace("models/", "").replace("gemini-", "")
        self.calls, self.toks = deque(), deque()
        self.dead_until = 0.0
        self.alive = True
        self.flags = {"sys": True, "think": True}
        if "gemma" in id_.lower():          # Gemma pe thinking config / system_instruction aksar reject hota hai
            self.flags = {"sys": False, "think": False}

    def left(self):
        return int(self.rpd * RPD_SAFETY) - usage_used(self.id)

    def wait_s(self, est=0):
        now = time.time()
        while self.calls and now - self.calls[0] > 60:
            self.calls.popleft()
        while self.toks and now - self.toks[0][0] > 60:
            self.toks.popleft()
        w = max(0.0, self.dead_until - now)
        if len(self.calls) >= max(1, self.rpm - 1):
            w = max(w, 60 - (now - self.calls[0]))
        if self.toks and sum(t for _, t in self.toks) + est > self.tpm * 0.9:
            w = max(w, 60 - (now - self.toks[0][0]))
        return max(0.0, w)

    def note(self, est):
        now = time.time()
        self.calls.append(now)
        self.toks.append((now, est))

    def stream(self, prompt, image_part, system=None):
        system = system or SYSTEM
        kw = {"temperature": 0.2, "max_output_tokens": 1500}
        text = prompt
        if self.flags["sys"]:
            kw["system_instruction"] = system
        else:
            text = system + "\n\n" + prompt
        if self.flags["think"]:
            kw["thinking_config"] = types.ThinkingConfig(thinking_budget=0)   # thinking band = fast
        contents = [image_part, text] if image_part else [text]
        for chunk in client.models.generate_content_stream(
                model=self.id, contents=contents, config=types.GenerateContentConfig(**kw)):
            t = getattr(chunk, "text", None)
            if t:
                yield t

    def handle_error(self, e):
        """returns 'retry' (same model, flag fix) ya 'skip' (doosra model)"""
        msg = str(e)
        low = msg.lower()
        if "429" in msg or "resource_exhausted" in low:
            if re.search(r"per ?day|perday|daily", low):
                USAGE["models"][self.id] = self.rpd
                usage_save()
                print(f"   {self.short}: aaj ka quota khatam")
            else:
                d = re.search(r"retry in ([\d.]+)s", low) or re.search(r"retrydelay\W+(\d+)", low)
                self.dead_until = time.time() + (float(d.group(1)) if d else 20) + 1
                print(f"   {self.short}: rate limit, doosra model try")
            return "skip"
        if re.search(r"\b50[0234]\b", msg) or "unavailable" in low or "overloaded" in low:
            self.dead_until = time.time() + 10
            print(f"   {self.short}: busy/server error: {msg[:110]}")
            return "skip"
        if re.search(r"\b404\b", msg) or "not_found" in low or "not found" in low:
            self.alive = False
            print(f"   {self.short}: ID is key pe nahi mila, hata diya")
            return "skip"
        if "instruction" in low and self.flags["sys"]:
            self.flags["sys"] = False
            return "retry"
        if "think" in low and self.flags["think"]:
            self.flags["think"] = False
            return "retry"
        if any(k in low for k in ("image", "modalit", "vision", "multimodal")):
            self.vision = False
            return "skip"
        if re.search(r"\b400\b", msg) or "invalid_argument" in low:
            if self.flags["think"]:
                self.flags["think"] = False
                print(f"   {self.short}: thinking config reject hua, bina uske retry")
                return "retry"
            if self.flags["sys"]:
                self.flags["sys"] = False
                print(f"   {self.short}: system_instruction reject hua, prompt me daal ke retry")
                return "retry"
        print(f"   {self.short}: error {msg[:140]}")
        self.dead_until = time.time() + 30
        return "skip"

def resolve_id(want, avail):
    if want in avail:
        return want
    bad = ("lite", "tts", "live", "image", "transcribe", "embedding", "audio")
    cands = [a for a in avail if a.startswith(want) and not any(b in a and b not in want for b in bad)]
    return min(cands, key=len) if cands else None

def list_models():
    out = {}
    for mdl in client.models.list():
        acts = getattr(mdl, "supported_actions", None)
        if acts is not None and "generateContent" not in acts:
            continue
        out[mdl.name.replace("models/", "")] = mdl
    return out

def init_pool():
    global POOL
    if POOL:
        return
    try:
        avail = list_models()
    except Exception as e:
        print(f"model list nahi mili ({str(e)[:80]}), configured IDs seedhe use honge")
        avail = None
    for id_, tier, rpm, tpm, rpd, vis in POOL_SPEC:
        rid = id_ if avail is None else resolve_id(id_, avail)
        if not rid:
            print(f"   skip: '{id_}' is key me available nahi")
            continue
        POOL.append(M(rid, tier, rpm, tpm, rpd, vis))
    if not POOL:
        raise RuntimeError("Koi model nahi mila. `python agent.py --models` chala ke POOL_SPEC me sahi ID daal.")
    print("Models: " + ", ".join(f"{m.short}({m.tier})" for m in POOL))

def pick(need_vision, escalate, exclude, est):
    ok = [m for m in POOL if m.alive and m.id not in exclude and m.left() > 0 and (m.vision or not need_vision)]
    if not ok:
        return None
    if escalate:
        order = ["smart", "main", "bulk", "extra"]
    elif PREFER_BULK and not need_vision:
        order = ["bulk", "main", "extra", "smart"]
    else:
        order = ["main", "bulk", "extra", "smart"]
    for tier in order:
        ready = [m for m in ok if m.tier == tier and m.wait_s(est) == 0]
        if ready:
            return min(ready, key=lambda m: usage_used(m.id) / m.rpd)   # least-loaded
    return min(ok, key=lambda m: m.wait_s(est))

def usage_summary():
    rows = []
    if POOL:
        for m in POOL:
            rows.append({"model": m.short, "tier": m.tier, "used": usage_used(m.id), "cap": m.rpd})
    else:
        for id_, tier, rpm, tpm, rpd, vis in POOL_SPEC:
            rows.append({"model": id_.replace("gemini-", ""), "tier": tier, "used": usage_used(id_), "cap": rpd})
    return rows

def get_client():
    """voice (STT) task shuru hone se pehle bhi client chahiye"""
    global client
    if client is None:
        if not API_KEY:
            raise RuntimeError("GEMINI_API_KEY .env me set kar")
        client = genai.Client(api_key=API_KEY)
    return client

_VOC = (0.0, [])

def stt_vocab():
    """STT ko hint + galat suni hui spelling theek karne ke liye: contacts, Chrome profiles, memory ke naam"""
    global _VOC
    if time.time() - _VOC[0] < 120:
        return _VOC[1]
    w = {"YouTube", "WhatsApp", "Chrome", "Spotify", "Notepad", "Gmail", "Instagram", "Google"}
    for d, (n, e) in chrome_profiles().items():
        if n:
            w.add(n)
    for note in (_jload(MEM_FILE, {}).get("notes") or [])[-12:]:
        w.update(x for x in re.findall(r"[A-Z][a-z]{2,}", str(note)))
    try:
        import sqlite3
        con = sqlite3.connect(BASE / "leads.db", timeout=3)
        w.update(r[0] for r in con.execute("SELECT name FROM leads ORDER BY updated DESC LIMIT 40") if r[0] and not re.search(r"\d{4}", r[0]))
        con.close()
    except Exception:
        pass
    _VOC = (time.time(), sorted(w)[:80])
    return _VOC[1]

def fix_vocab(text):
    """STT ne naam thoda galat likha ho (Rajes -> Rajesh) to known naam se theek kar do"""
    known = {v.lower(): v for v in stt_vocab() if len(v) >= 4 and v.isascii() and " " not in v}
    if not known:
        return text
    out = []
    for tok in re.findall(r"\S+|\s+", text):
        core = tok.strip(".,!?").lower()
        if len(core) >= 4 and core.isascii() and core not in known:
            m = difflib.get_close_matches(core, list(known), n=1, cutoff=0.84)
            if m:
                tok = tok.lower().replace(core, known[m[0]])
        out.append(tok)
    return "".join(out)

STT_SMART = [x.strip() for x in os.getenv("STT_SMART_MODELS", "gemini-3.6-flash,gemini-3.8-flash").split(",") if x.strip()]

def _stt_try(c, models, wav_bytes, prompt, caps):
    last = None
    for mid in models:
        if usage_used(mid) >= int(caps.get(mid, 500) * RPD_SAFETY):
            continue
        try:
            usage_inc(mid)
            r = c.models.generate_content(
                model=mid,
                contents=[types.Part.from_bytes(data=wav_bytes, mime_type="audio/wav"), prompt],
                config=types.GenerateContentConfig(temperature=0, max_output_tokens=300,
                                                   thinking_config=types.ThinkingConfig(thinking_budget=0)))
            return (r.text or "").strip().strip("\"'`"), None
        except Exception as e:
            usage_inc(mid, -1)
            last = e
            if re.search(r"429|resource_exhausted", str(e).lower()) and re.search(r"per ?day|perday|daily", str(e).lower()):
                USAGE["models"][mid] = caps.get(mid, 500)
                usage_save()
    return "", last

def transcribe_audio(wav_bytes, lang="auto"):
    """voice.py ke liye: WAV -> Roman Hinglish text (Gemini free models). Khali aaye aur awaaz lambi ho to smart model se retry."""
    c = get_client()
    caps = {sp[0]: sp[4] for sp in POOL_SPEC}
    prompt = ("Ye ek Indian user ki laptop-agent ko di gayi voice command hai (Hindi/Hinglish/English mix). Jo bola gaya wahi word-to-word likh. "
              "ZAROORI: output hamesha ROMAN script (English letters) me, Hindi words bhi Roman me (jaise 'rajesh ko hello bhejo', 'youtube pe lofi chalao'), "
              "Devanagari bilkul nahi. English words English me hi rakh. Translate mat kar, kuch add mat kar. Chhota jawab (haan/na/ruko/hamesha) bhi ho sakta hai. "
              + ("Language: English. " if lang == "en" else "")
              + "Ye naam/shabd aa sakte hain, bole gaye hon to inhi spelling me likh: " + ", ".join(stt_vocab()) + ". "
              "Agar saaf bolta nahi sunai de (sirf shor/khamoshi) to bilkul khali jawab de.")
    text, err = _stt_try(c, STT_MODELS, wav_bytes, prompt, caps)
    if not text and len(wav_bytes) > 40000:
        text, err2 = _stt_try(c, STT_SMART, wav_bytes, prompt, caps)
        err = err or err2
    if not text and err:
        raise RuntimeError("STT fail: " + str(err)[:100])
    return fix_vocab(text)

def nap(sec):
    end = time.time() + sec
    while time.time() < end and not STOP:
        time.sleep(0.2)

def ensure_ready():
    get_client()
    init_pool()

def ask_text(prompt, image_part=None, system=None, tries=6):
    """simple (non-action) call: pool se model chun ke poora text lauta"""
    need_vision = image_part is not None
    est = (len(prompt) + len(system or "")) // 3 + (1100 if need_vision else 0)
    tried = set()
    for _ in range(tries):
        m = pick(need_vision, False, tried, est)
        if m is None:
            raise RuntimeError("Koi model available nahi (quota/limit khatam). Thodi der baad ya kal try kar.")
        w = m.wait_s(est)
        if w > 0:
            nap(min(w, 65))
        m.note(est)
        usage_inc(m.id)
        try:
            out = "".join(m.stream(prompt, image_part, system or "Tu ek helpful assistant hai."))
            if out.strip():
                return out.strip()
            tried.add(m.id)
        except Exception as e:
            if m.handle_error(e) == "retry":
                usage_inc(m.id, -1)
            else:
                tried.add(m.id)
    raise RuntimeError("Model calls baar-baar fail hui.")

def ask_json(prompt, image_part=None, system=None):
    txt = ask_text(prompt, image_part, system)
    txt = re.sub(r"^```(?:json)?|```$", "", txt.strip(), flags=re.M).strip()
    m = re.search(r"\{.*\}", txt, re.S)
    if not m:
        raise ValueError("JSON nahi mila: " + txt[:80])
    return json.loads(m.group(0))

# ---------------- MEMORY / HISTORY / PLAN CACHE ----------------
MEM_FILE = BASE / "memory.json"
HIST_FILE = BASE / "history.jsonl"
PC_FILE = BASE / "plan_cache.json"
PLAN_CACHE_ON = os.getenv("AGENT_PLAN_CACHE", "1") == "1"

def _jload(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default

def memory_line():
    d = _jload(MEM_FILE, {})
    parts = [f"{k}: {v}" for k, v in (d.get("facts") or {}).items() if v] + list(d.get("notes") or [])[-12:]
    return ("User ke baare me (yaad): " + " | ".join(parts)[:700] + "\n") if parts else ""

def remember(text):
    d = _jload(MEM_FILE, {"facts": {}, "notes": []})
    notes = d.setdefault("notes", [])
    text = text.strip()
    if text and text not in notes:
        notes.append(text)
        d["notes"] = notes[-60:]
        MEM_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    return text

def history_add(task, logs):
    try:
        with open(HIST_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.time(), "task": task, "logs": logs[-40:]}, ensure_ascii=False) + "\n")
    except Exception:
        pass

def history_recent(n=15):
    try:
        lines = HIST_FILE.read_text(encoding="utf-8").splitlines()[-n:]
        return [json.loads(x) for x in reversed(lines)]
    except Exception:
        return []

PLAN_CACHE = _jload(PC_FILE, {})

def task_key(t):
    return re.sub(r"\s+", " ", str(t).lower().strip(" .!?\u0964"))

def pc_save():
    try:
        PC_FILE.write_text(json.dumps(PLAN_CACHE, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass

# ---------------- STREAM PARSING ----------------
def iter_objects(chunks):
    """text chunks -> jaise hi ek poora JSON object bane, yield (pretty-print/array/fence sab chalega)"""
    dec = json.JSONDecoder()
    buf = ""
    for c in chunks:
        buf += c
        while True:
            i = buf.find("{")
            if i < 0:
                buf = ""
                break
            buf = buf[i:]
            try:
                obj, end = dec.raw_decode(buf)
            except json.JSONDecodeError:
                if len(buf) > 6000:        # kharab object, aage badho
                    buf = buf[1:]
                    continue
                break
            buf = buf[end:]
            yield obj

def stream_actions(prompt, image_part, escalate, system=None):
    global LAST_MODEL
    need_vision = image_part is not None
    est = (len(SYSTEM) + len(prompt)) // 3 + (1100 if need_vision else 0)
    tried = set()
    for _ in range(8):
        m = pick(need_vision, escalate, tried, est)
        if m is None:
            raise RuntimeError("Koi model available nahi (quota/limit khatam). Thodi der baad ya kal try kar.")
        w = m.wait_s(est)
        if w > 0:
            print(f"   {m.short} limit pe hai, {w:.0f}s ruk raha...")
            nap(min(w, 65))
            if STOP:
                return
        LAST_MODEL = m.short
        m.note(est)
        usage_inc(m.id)
        got = False
        raw = []

        def tap(it):
            for c in it:
                raw.append(c)
                yield c
        try:
            for obj in iter_objects(tap(m.stream(prompt, image_part, system))):
                got = True
                yield obj
            if got:
                return
            text = "".join(raw).strip()
            if text and m.tier == "bulk":     # Gemma aksar chatty text deta hai -> galat 'DONE' mat bolo, doosra model
                print(f"   {m.short} ne JSON nahi diya, doosra model...")
                tried.add(m.id)
                continue
            if text:      # model ne JSON ki jagah seedha text bola (jaise 'hello' jaise task pe)
                print(f"   {m.short} ne JSON nahi diya: {text[:120]}")
                yield {"action": "done", "summary": text[:300]}
                return
            print(f"   {m.short} ne khali jawab diya, doosra model...")
            tried.add(m.id)
        except Exception as e:
            if got:
                print(f"   stream beech me toot gaya ({type(e).__name__})")
                return
            r = m.handle_error(e)
            if r == "retry":
                usage_inc(m.id, -1)     # fail hui call count na karo
            else:
                tried.add(m.id)
    raise RuntimeError("Model calls baar-baar fail hui.")

# ---------------- OBSERVATION ----------------
_ocr_engine = None

def grab_screen() -> Image.Image:
    with mss.MSS() as sct:
        shot = sct.grab(sct.monitors[1])
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    try:  # agent ka apna UI window chhupao
        import pygetwindow as gw
        from PIL import ImageDraw
        if "Desktop Agent" in (gw.getActiveWindowTitle() or ""):
            for w in gw.getWindowsWithTitle("Desktop Agent"):
                ImageDraw.Draw(img).rectangle([w.left, w.top, w.left + w.width, w.top + w.height], fill="black")
    except Exception:
        pass
    return img

def sig(img):
    return img.resize((48, 27)).convert("L").tobytes()

def same_screen(a, b):
    if a is None or b is None or len(a) != len(b):
        return False
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a) < 1.5

def uia_items(max_items=60, budget=1.0):
    """Windows UI Automation: foreground window ke controls (exact naam + center). [(type,name,x,y)]"""
    if not UIA_ON or platform.system() != "Windows":
        return []
    try:
        import uiautomation as auto
    except Exception:
        return []
    keep = {"ButtonControl", "EditControl", "MenuItemControl", "TabItemControl", "ListItemControl",
            "HyperlinkControl", "CheckBoxControl", "ComboBoxControl", "TreeItemControl",
            "RadioButtonControl", "SplitButtonControl", "DocumentControl"}
    out = []
    deadline = time.time() + budget

    def walk(c, depth):
        if len(out) >= max_items or time.time() > deadline or depth > 12:
            return
        try:
            kids = c.GetChildren()
        except Exception:
            return
        for ch in kids:
            if len(out) >= max_items or time.time() > deadline:
                return
            try:
                t = ch.ControlTypeName
                if t in keep and not ch.IsOffscreen:
                    r = ch.BoundingRectangle
                    if r.right - r.left > 0 and r.bottom - r.top > 0:
                        name = (ch.Name or "").strip().replace("\n", " ")[:60]
                        if name or t in ("EditControl", "DocumentControl"):
                            out.append((t.replace("Control", ""), name or "(text field)",
                                        (r.left + r.right) // 2, (r.top + r.bottom) // 2))
            except Exception:
                pass
            walk(ch, depth + 1)

    try:
        root = auto.GetForegroundControl()
        if root is not None:
            walk(root, 0)
    except Exception:
        pass
    return out

def ocr_items(img):
    """[(text, cx, cy)] real pixels, reading order"""
    global _ocr_engine
    import numpy as np
    if _ocr_engine is None:
        from rapidocr_onnxruntime import RapidOCR
        _ocr_engine = RapidOCR()
    f = max(1.0, img.width / 1280)
    small = img.resize((int(img.width / f), int(img.height / f))) if f > 1 else img
    result, _ = _ocr_engine(np.array(small))
    items = []
    for box, text, score in (result or []):
        try:
            if float(score) < 0.45:
                continue
        except Exception:
            pass
        cx = int(sum(p[0] for p in box) / 4 * f)
        cy = int(sum(p[1] for p in box) / 4 * f)
        items.append((str(text).strip()[:70], cx, cy))
    items.sort(key=lambda i: (i[2] // 30, i[1]))
    return items

def observe(img):
    parts = []
    names = set()
    u = uia_items()
    if u:
        names = {n.lower() for _, n, _, _ in u}
        parts.append("UI controls (exact):\n" + "\n".join(f'[{t}] "{n}" @({x},{y})' for t, n, x, y in u))
    ocr = [i for i in ocr_items(img) if i[0].lower() not in names][:OCR_MAX_ITEMS]
    parts.append("OCR text blocks:\n" + "\n".join(f'"{t}" @({x},{y})' for t, x, y in ocr))
    return f"Screen size: {img.width}x{img.height}\n" + "\n".join(parts)

def vision_observation(img):
    h = int(img.height * VISION_W / img.width)
    small = img.resize((VISION_W, h))
    buf = io.BytesIO()
    small.save(buf, format="JPEG", quality=70)
    part = types.Part.from_bytes(data=buf.getvalue(), mime_type="image/jpeg")
    return part, img.width / VISION_W, f"Screenshot size given to you: {VISION_W}x{h} (x,y isi size me do)"

def active_title():
    try:
        import pygetwindow as gw
        return gw.getActiveWindowTitle() or "(none)"
    except Exception:
        return "(unknown)"

def focused_name():
    """abhi focused control ka naam (UI Automation), na mile to ''"""
    if platform.system() != "Windows":
        return ""
    try:
        import uiautomation as auto
        c = auto.GetFocusedControl()
        return ((c.Name or "") + " " + (c.AutomationId or "")).lower() if c else ""
    except Exception:
        return ""

def match_items(cands, t, index=None):
    """cands [(name,x,y)] -> matches. exact > startswith > contains > fuzzy"""
    t = t.lower().strip()
    if not t:
        return []
    ex = [i for i in cands if i[0].lower() == t]
    pool = ex or [i for i in cands if i[0].lower().startswith(t)] or [i for i in cands if t in i[0].lower()]
    if not pool:
        pool = [i for i in cands if difflib.SequenceMatcher(None, t, i[0].lower()).ratio() >= 0.72]
    if index is None:
        return sorted(pool, key=lambda i: len(i[0]))
    return sorted(pool, key=lambda i: (i[2] // 30, i[1]))

def find_target(text, index=None):
    """label (ya labels ki list) se click point: pehle UI Automation, phir fresh OCR. (x,y) ya None"""
    texts = text if isinstance(text, list) else [text]
    uia = [(n, x, y) for _, n, x, y in uia_items(max_items=250, budget=1.5) if n != "(text field)"]
    ocr = None
    for t in texts:
        m = match_items(uia, str(t), index)
        if not m:
            if ocr is None:
                ocr = ocr_items(grab_screen())
            m = match_items(ocr, str(t), index)
        if m:
            try:
                r = m[0 if index is None else int(index)]
            except IndexError:
                r = m[-1]
            return r[1], r[2]
    return None

def screen_has(text):
    return find_target(text) is not None

# ---------------- CHROME PROFILES ----------------
def chrome_profiles():
    """{dir: (name, email)} -- Chrome ki Local State se"""
    try:
        ls = pathlib.Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/User Data/Local State"
        info = json.loads(ls.read_text(encoding="utf-8")).get("profile", {}).get("info_cache", {})
        return {d: (v.get("name", ""), v.get("user_name", "")) for d, v in info.items()}
    except Exception:
        return {}

def profiles_line():
    pr = chrome_profiles()
    if not pr:
        return ""
    return "Chrome profiles: " + "; ".join(f"{n or d}" + (f" ({e})" if e else "") for d, (n, e) in pr.items()) + "\n"

def match_profile(want):
    pr = chrome_profiles()
    w = str(want).lower().strip()
    if not w:
        return None, pr
    for d, (n, e) in pr.items():
        if w in (d.lower(), n.lower()) or w == d.lower().replace("profile ", ""):
            return d, pr
    for d, (n, e) in pr.items():
        if w in n.lower() or w in e.lower():
            return d, pr
    return None, pr

def chrome_exe():
    for p in (shutil.which("chrome"),
              r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
              os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe")):
        if p and os.path.exists(p):
            return p
    return None

def open_chrome(profile="", url=""):
    exe = chrome_exe()
    if not exe:
        return "chrome.exe nahi mila"
    d = None
    if profile:
        d, pr = match_profile(profile)
        if not d:
            return f"profile '{profile}' nahi mila. Available: " + ", ".join(n or k for k, (n, e) in pr.items())
    args = [exe] + ([f"--profile-directory={d}"] if d else []) + ([url] if url else [])
    prev = active_title()
    subprocess.Popen(args)
    wait_window(prev, "chrome", 6.0)
    return "ok"

# ---------------- SEND MESSAGE MACRO ----------------
LAST_RISK = ""

def chat_header_ok(contact):
    """chat ke upar wali header me contact ka naam/number dikh raha hai? (galat chat me message na jaye)"""
    img = grab_screen()
    W, H = img.size
    txt = " ".join(t for t, _, _ in ocr_items(img.crop((int(W * 0.26), 0, W, int(H * 0.14))))).lower()
    d = re.sub(r"\D", "", contact)
    if len(d) >= 7:
        return d[-6:] in re.sub(r"\D", "", txt)
    c = contact.lower().strip()
    return bool(c) and (c in txt or (len(c) >= 4 and c[:max(4, len(c) - 1)] in txt))

def verify_sent(text):
    """True/False, None = verify nahi ho sakta (non-Latin text, OCR nahi padhta)"""
    words = re.findall(r"[a-z0-9]{3,}", text.lower())[:6]
    if len(words) < 2:
        return None
    img = grab_screen()
    W, H = img.size
    blob = " ".join(t for t, _, _ in ocr_items(img.crop((int(W * 0.26), int(H * 0.14), W, int(H * 0.90))))).lower()
    return sum(w in blob for w in words) >= max(1, int(len(words) * 0.6))

def open_chat(app, contact):
    open_app(app)
    for _ in range(15):                      # app ki window aane tak
        if app.lower() in active_title().lower():
            break
        time.sleep(0.3)
    else:
        return f"{app} window active nahi hui (title: {active_title()})"
    time.sleep(1.2)
    pyautogui.hotkey("ctrl", "f")           # WhatsApp me search box
    time.sleep(0.5)
    pyautogui.hotkey("ctrl", "a")
    type_text(contact)
    time.sleep(1.6)
    c = contact.lower()
    cand = [(n, x, y) for t, n, x, y in uia_items(250, 1.5) if t in ("ListItem", "Hyperlink", "Button") and c in n.lower()]
    if not cand:
        cand = [(t, x, y) for t, x, y in ocr_items(grab_screen()) if c in t.lower()]
        cand = sorted(cand, key=lambda i: (i[2], i[1]))[1:]        # pehla = search box me typed naam
    if not cand:
        return f"'{contact}' search me nahi mila"
    pyautogui.click(cand[0][1], cand[0][2])
    time.sleep(1.2)
    if not chat_header_ok(contact):
        return f"chat header me '{contact}' nahi dikha, galat chat ho sakti hai, bheja nahi"
    return "ok"

def post_text(text, contact="", ask=True, act=None):
    """khuli chat me text type + (optional confirm) + Enter + verify. -> (status, verified)"""
    type_text(text)
    time.sleep(0.3)
    if ask:
        a = act if act is not None else {}
        a["note"] = f"{contact} ko '{text[:60]}' bhej raha hoon"
        a["text"], a["contact"] = text, contact
        if not confirm(a):
            return "reject", None
    pyautogui.press("enter")
    time.sleep(1.2)
    return "ok", verify_sent(text)

def send_message(act):
    app = str(act.get("app") or "whatsapp")
    contact, text = str(act.get("contact", "")).strip(), str(act.get("text", "")).strip()
    if not contact or not text:
        return "send_message me contact aur text dono chahiye"
    act["_auth"] = user_authorized(act)          # romanize se pehle (user ke asli shabdon se match)
    contact, text = to_roman(contact), to_roman(text)
    r = open_chat(app, contact)
    if r != "ok":
        return r
    act["contact"] = contact
    st, ver = post_text(text, contact, True, act)
    if st == "reject":
        return "user ne risky action reject kiya"
    if ver is False:
        print("     (message bheja par screen pe dikha nahi, ek baar khud check kar)")
    return "ok"

def run_macro(act):
    a = act.get("action")
    if a == "open_path":
        import files
        return files.open_best(str(act.get("folder", "")), str(act.get("file", "")), str(act.get("sub", "")))
    import chatbot
    return chatbot.reply_unread(act) if a == "reply_unread" else chatbot.converse(act)

# ---------------- EXECUTION ----------------
def to_screen(x, y, scale, img):
    sw, sh = pyautogui.size()
    return int(x * scale * sw / img.width), int(y * scale * sh / img.height)

def type_text(text: str):
    if text.isascii() and len(text) <= 25 and "\n" not in text:
        pyautogui.write(text, interval=0.003)
        return
    old = None
    try:
        old = pyperclip.paste()
    except Exception:
        pass
    pyperclip.copy(text)                    # lamba ya Hindi text: paste = fast
    time.sleep(0.05)
    pyautogui.hotkey("command" if platform.system() == "Darwin" else "ctrl", "v")
    time.sleep(0.25)
    try:
        if old is not None:
            pyperclip.copy(old)
    except Exception:
        pass

def find_office(app):
    """wps / word ka exe dhoondo"""
    import glob
    pf = [os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")]
    la = os.environ.get("LOCALAPPDATA", "")
    pats = {
        "wps": [la + r"\Kingsoft\WPS Office\*\office6\wps.exe", pf[0] + r"\Kingsoft\WPS Office\*\office6\wps.exe",
                pf[1] + r"\Kingsoft\WPS Office\*\office6\wps.exe"],
        "word": [p + r"\Microsoft Office\root\Office16\WINWORD.EXE" for p in pf] + [p + r"\Microsoft Office\Office16\WINWORD.EXE" for p in pf],
    }
    order = ["wps", "word"] if app in ("auto", "") else [app]
    for k in order:
        w = shutil.which({"wps": "wps", "word": "winword"}[k])
        if w:
            return w
        for pat in pats.get(k, []):
            hit = sorted(glob.glob(pat))
            if hit:
                return hit[-1]
    return None

def make_docx(path, title="", text=""):
    """chhota valid .docx (title bold+center, niche text), bina kisi library ke"""
    import zipfile
    from xml.sax.saxutils import escape
    def para(t, ppr="", rpr=""):
        return f'<w:p>{ppr}<w:r>{rpr}<w:t xml:space="preserve">{escape(t)}</w:t></w:r></w:p>'
    body = ""
    if title:
        body += para(title, '<w:pPr><w:jc w:val="center"/></w:pPr>', '<w:rPr><w:b/><w:sz w:val="56"/></w:rPr>')
    for line in str(text).split("\n"):
        if line.strip():
            body += para(line)
    if not body:
        body = "<w:p/>"
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
           f"<w:body>{body}<w:sectPr/></w:body></w:document>")
    ct = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", doc)

def new_doc(act):
    title, text = str(act.get("title", "")).strip(), str(act.get("text", "")).strip()
    app = str(act.get("app") or "auto").lower()
    folder = pathlib.Path.home() / "Documents" / "AgentDocs"
    folder.mkdir(parents=True, exist_ok=True)
    base = re.sub(r'[\\/:*?"<>|]+', " ", title).strip()[:40] or "Document"
    path, n = folder / f"{base}.docx", 2
    while path.exists():
        path = folder / f"{base} ({n}).docx"
        n += 1
    make_docx(path, title, text)
    prev = active_title()
    exe = find_office(app)
    if exe:
        subprocess.Popen([exe, str(path)])
    elif platform.system() == "Windows":
        os.startfile(str(path))
    else:
        return f"document banaya par kholne wala app nahi mila: {path}"
    wait_window(prev, "wps" if "wps" in (exe or "").lower() else "word", 8.0)
    print(f"     document: {path}")
    return "ok"

PROCS = {"whatsapp": ["WhatsApp.Root.exe", "WhatsApp.exe"], "chrome": ["chrome.exe"], "google chrome": ["chrome.exe"], "wps": ["wps.exe", "wpp.exe", "et.exe"],
         "wps office": ["wps.exe", "wpp.exe", "et.exe"], "notepad": ["notepad.exe"], "calculator": ["CalculatorApp.exe"], "calc": ["CalculatorApp.exe"],
         "spotify": ["Spotify.exe"], "edge": ["msedge.exe"], "word": ["WINWORD.EXE"], "excel": ["EXCEL.EXE"], "vs code": ["Code.exe"], "vscode": ["Code.exe"],
         "telegram": ["Telegram.exe"], "paint": ["mspaint.exe"], "camera": ["WindowsCamera.exe"], "task manager": ["Taskmgr.exe"]}
FORCE_CLOSE = {"whatsapp", "spotify", "calculator", "calc", "telegram", "paint", "camera"}      # inme unsaved kaam nahi hota

def close_app(name):
    n = str(name).lower().strip()
    if platform.system() != "Windows":
        return "close_app abhi sirf Windows pe"
    closed = False
    for exe in PROCS.get(n, [n if n.endswith(".exe") else n + ".exe"]):
        cmd = ["taskkill", "/IM", exe] + (["/F"] if n in FORCE_CLOSE else [])
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode == 0:
            closed = True
    time.sleep(0.8)
    return "ok" if closed else f"'{name}' chal hi nahi raha (ya band nahi hua)"

def wait_window(prev, name, timeout=4.0):
    end, n = time.time() + timeout, name.lower()
    while time.time() < end and not STOP:
        t = active_title().lower()
        if n in t or (t != prev.lower() and t not in ("(none)", "(unknown)")):
            break
        time.sleep(0.2)
    time.sleep(0.3)

def open_app(name: str):
    prev = active_title()
    if platform.system() == "Windows" and name.lower().strip() in ("wps", "wps office", "winword", "word"):
        exe = find_office("wps" if "wps" in name.lower() else "word")
        if exe:
            subprocess.Popen([exe])
            wait_window(prev, "wps" if "wps" in name.lower() else "word", 8.0)
            return
    if platform.system() == "Windows":
        try:
            os.startfile({"whatsapp": "whatsapp:", "telegram": "tg:"}.get(name.lower().strip(), name))   # notepad, calc, chrome, whatsapp seedha khulte hain
            wait_window(prev, name)
            return
        except OSError:
            pass
    if platform.system() == "Darwin":
        pyautogui.hotkey("command", "space")
    else:
        pyautogui.press("win")
    time.sleep(0.9)
    type_text(name)
    time.sleep(1.4)
    pyautogui.press("enter")
    wait_window(prev, name, 5.0)

CURRENT_TASK = ""
LAST_FAIL = ""
QUIET = False            # lagataar chalne wale kaam me har message pe bolna band
LAST_SUMMARY = ""
CANCEL_SEC = float(os.getenv("AGENT_CANCEL_SEC", "3"))
TRUST_FILE = BASE / "trust.json"
DEV = re.compile(r"[\u0900-\u097F]")

def trust_load():
    return set(_jload(TRUST_FILE, {}).get("always", []))

def trust_add(k):
    d = _jload(TRUST_FILE, {"always": []})
    if k not in d["always"]:
        d["always"].append(k)
        TRUST_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")

def trust_key(act):
    if act.get("action") == "send_message":
        return "send_message:" + str(act.get("contact", "")).lower().strip()
    return None

def _words(s):
    return re.sub(r"[^\w\s]", " ", str(s).lower()).split()

def user_authorized(act):
    """user ne task me khud contact + message bola tha? to alag se poochne ki zarurat nahi"""
    if act.get("action") != "send_message":
        return False
    tw, cw, xw = set(_words(CURRENT_TASK)), _words(act.get("contact", "")), _words(act.get("text", ""))
    return bool(cw and xw) and all(w in tw for w in cw) and sum(w in tw for w in xw) / len(xw) >= 0.8

def confirm(act) -> bool:
    """Smart consent: (1) 'hamesha allow' diya ho to seedha, (2) user ne khud bola tha to 3s ka cancel-window
    ('ruko' bolke rok sakta hai), (3) baaki sab me ek chhota sawaal (y / n / a=hamesha)."""
    global LAST_RISK
    tk, note = trust_key(act), str(act.get("note") or "")
    if tk and tk in trust_load():
        print(f"[AUTO] {note or tk}")
        return True
    LAST_RISK = note
    if act.get("_auth"):
        print(f"[GO] {note}")
        for _ in range(max(1, int(CANCEL_SEC / 0.3))):
            if STOP:
                return False
            time.sleep(0.3)
        return True
    shown = {k: v for k, v in act.items() if not k.startswith("_")}
    print(f"\n[RISKY] {note or json.dumps(shown, ensure_ascii=False)}")
    ans = input("Allow? (y/n/a): ").strip().lower()
    if ans == "a" and tk:
        trust_add(tk)
    return ans in ("y", "a")

def to_roman(text):
    """Devanagari -> Roman Hinglish (message galti se Hindi script me na jaye)"""
    text = str(text)
    if os.getenv("AGENT_ROMAN_TEXT", "1") != "1" or not DEV.search(text):
        return text
    if re.search(r"devanagari|hindi\s+(?:me|mein)\s+(?:likh|type)|\u0939\u093f\u0902\u0926\u0940\s+(?:\u092e\u0947\u0902|\u092e\u0947)", CURRENT_TASK, re.I):
        return text
    try:
        ensure_ready()
        out = ask_text("Is text ko Roman (English letters) me Hinglish jaise likh. Words/matlab mat badal, sirf script. "
                       "Sirf text de, quotes ya explanation nahi:\n" + text, None, "Tu transliteration karta hai.").strip().strip("\"'`")
        return out if out and not DEV.search(out) else text
    except Exception:
        return text

SEND_APPS = ("whatsapp", "telegram", "gmail", "outlook", "slack", "discord", "messenger", "teams", "instagram", "mail")
_last_typed = ""

def execute(act, scale, img) -> str:
    global _last_typed
    a = act.get("action")
    keys = [str(k).lower() for k in act.get("keys", [])] if a == "hotkey" else []
    if a == "send_message":
        return send_message(act)
    if a in ("open_path", "reply_unread", "converse"):
        return run_macro(act)
    if a == "close_app":
        return close_app(str(act.get("name", "")))
    if a == "new_doc":
        return new_doc(act)
    sending = (a == "hotkey" and keys == ["enter"]) or (a == "type" and act.get("enter"))
    if sending and any(w in active_title().lower() for w in SEND_APPS):
        fn = focused_name()   # search/address box me Enter = send nahi; baaki sab me poochho
        if not any(k in fn for k in ("search", "find", "address", "url", "filter")):
            act["risky"] = True
            act["note"] = f"'{(act.get('text') or _last_typed)[:60]}' bheja ja raha hai ({active_title()})"
    if act.get("risky") and not confirm(act):
        _last_typed = ""
        return "user ne risky action reject kiya"

    if a in ("click", "double_click", "right_click"):
        if act.get("text"):
            p = find_target(act["text"], act.get("index"))
            if not p:
                return f"text '{act['text']}' screen pe nahi mila"
            x, y = p
        elif "x" in act and "y" in act:
            x, y = to_screen(float(act["x"]), float(act["y"]), scale, img)
        else:
            return "click me text ya x,y chahiye"
        {"click": pyautogui.click, "double_click": pyautogui.doubleClick,
         "right_click": pyautogui.rightClick}[a](x, y)
    elif a == "type":
        type_text(str(act.get("text", "")))
        if act.get("enter"):
            pyautogui.press("enter")
    elif a == "hotkey":
        pyautogui.hotkey(*act["keys"])
    elif a == "scroll":
        pyautogui.scroll(int(act["amount"]))
    elif a == "open_app":
        open_app(str(act["name"]))
    elif a == "open_chrome":
        r = open_chrome(str(act.get("profile", "")), str(act.get("url", "")))
        if r != "ok":
            return r
    elif a == "open_url":
        if act.get("profile"):
            r = open_chrome(str(act["profile"]), str(act["url"]))
            if r != "ok":
                return r
        else:
            prev = active_title()
            webbrowser.open(str(act["url"]))
            wait_window(prev, "chrome", 5.0)
    elif a == "focus_window":
        try:
            import pygetwindow as gw
            want = str(act["title"]).lower()
            ws = gw.getWindowsWithTitle(str(act["title"]))
            if not ws:
                ws = [w for w in gw.getAllWindows() if (w.title or "").strip() and want in w.title.lower()]
            if not ws:
                names = [w.title for w in gw.getAllWindows() if (w.title or "").strip()][:8]
                return f"window '{act['title']}' nahi mili. Khuli windows: {names}"
            if ws[0].isMinimized:
                ws[0].restore()
            ws[0].activate()
            time.sleep(0.4)
        except Exception as e:
            return f"focus fail: {str(e)[:60]}"
    elif a == "wait":
        nap(min(float(act.get("seconds", 1)), 10))
    else:
        return f"unknown action: {a}"
    _last_typed = str(act.get("text", "")) if a == "type" else ""
    time.sleep(0.25)
    return "ok"

def brief(x):
    a = x.get("action")
    v = x.get("text") or x.get("contact") or x.get("profile") or x.get("file") or x.get("folder") or x.get("name") or x.get("url") or x.get("title") or x.get("keys") or x.get("amount") or ""
    if a == "click" and not x.get("text") and "x" in x:
        v = f"({x.get('x')},{x.get('y')})"
    return f"  -> {a} {str(v)[:60]}".rstrip()

def flatten(objs):
    for o in objs:
        if not isinstance(o, dict):
            continue
        if isinstance(o.get("actions"), list):          # purana format bhi chalega
            if o.get("thought"):
                yield {"thought": o["thought"]}
            for a in o["actions"]:
                if isinstance(a, dict):
                    yield a
        else:
            yield o

# ---------------- PLAN PHASE (ek call = poora plan) ----------------
def titles_now():
    try:
        import pygetwindow as gw
        return [w.title for w in gw.getAllWindows() if (w.title or "").strip() and "Desktop Agent" not in w.title][:12]
    except Exception:
        return []

def check_expect(act):
    et, ex = act.get("expect_title"), act.get("expect")
    if not et and not ex:
        return True
    end = time.time() + float(act.get("timeout", 6))
    while True:
        ok = (not et or str(et).lower() in active_title().lower()) and (not ex or screen_has(ex))
        if ok:
            return True
        if time.time() > end or STOP:
            return False
        time.sleep(0.4)

def replay_plan(hit, history):
    """cache me saved plan bina model ke chalao. True=done, False=fail (naya plan), None=ruk gaya"""
    img = grab_screen()
    for a in hit["acts"]:
        if STOP:
            print("STOPPED: user ne roka.")
            return None
        x = dict(a)
        print(brief(x))
        res = execute(x, 1.0, img)
        history.append(f"cache: {json.dumps(a, ensure_ascii=False)} -> {res}")
        if res.startswith("user ne"):
            print("STOPPED: risky action reject hua.")
            return None
        if res != "ok":
            print(f"     ({res})")
            return False
        if x.get("action") in ("click", "double_click", "right_click") and not (x.get("expect") or x.get("expect_title")):
            time.sleep(0.6)
        if not check_expect(x):
            return False
    print("DONE:", hit.get("summary") or "ho gaya")
    return True

def plan_phase(task, history):
    """ek hi model call me poora plan, streaming execution. True=done, False=reactive loop se aage, None=ruk gaya"""
    key = task_key(task)
    hit = PLAN_CACHE.get(key) if PLAN_CACHE_ON else None
    if hit:
        print(f"[cache] ye kaam pehle ho chuka hai, wahi plan ({len(hit['acts'])} actions), model call nahi")
        r = replay_plan(hit, history)
        if r is not False:
            return r
        PLAN_CACHE.pop(key, None)
        pc_save()
        print("[cache] purana plan fail hua, naya plan banata hoon")
    acts, asked = [], False
    img = grab_screen()
    obs = f"Active window title: {active_title()}\nKhuli windows: {titles_now()}\n" + observe(img)
    prompt = f"TASK: {task}\n{profiles_line()}{memory_line()}\nCurrent screen:\n{obs}\n\nPoora plan do (har line me ek JSON)."
    n = 0
    try:
        for x in flatten(stream_actions(prompt, None, False, PLAN_SYSTEM)):
            if STOP:
                print("STOPPED: user ne roka.")
                return None
            a = x.get("action")
            if x.get("thought"):
                print(f"[plan/{LAST_MODEL}] {str(x['thought']).strip()}")
            if not a:
                continue
            if a == "done":
                if x.get("expect") and not check_expect(x):
                    history.append("plan ka done: expected result screen pe nahi dikha, verify kar")
                    return False
                print("DONE:", str(x.get("summary", "")).strip())
                if acts and not asked and PLAN_CACHE_ON:
                    PLAN_CACHE[key] = {"acts": acts, "summary": str(x.get("summary", "")), "ts": time.time()}
                    pc_save()
                return True
            if a == "need_vision":
                continue
            if a == "ask_user":
                asked = True
                ans = input(f"Agent puchta hai: {x.get('question')}\n> ")
                history.append(f"plan: user ne bola: {ans}")
                continue
            print(brief(x))
            raw = dict(x)
            result = execute(x, 1.0, img)
            n += 1
            history.append(f"plan {n}: {json.dumps(x, ensure_ascii=False)} -> {result}")
            if result.startswith("user ne"):
                print("STOPPED: risky action reject hua.")
                return None
            if result != "ok":
                print(f"     ({result})")
                return False
            if a in ("click", "double_click", "right_click") and not (x.get("expect") or x.get("expect_title")):
                time.sleep(0.6)
            if not check_expect(x):
                print("     (expected screen nahi aayi, screen dekh ke aage badhta hoon)")
                history.append(f"plan {n}: expect '{x.get('expect') or x.get('expect_title')}' nahi mila")
                return False
            acts.append(raw)
            if n >= 25:
                break
    except pyautogui.FailSafeException:
        raise
    except Exception as e:
        print(f"[plan] error: {str(e)[:150]}")
        if "available nahi" in str(e):
            return None
    return False

# ---------------- MAIN LOOP ----------------
def run_skill(sk):
    """skill ke actions chalao. True=ho gaya, False=fail, None=user ne roka/reject kiya"""
    global LAST_FAIL
    LAST_FAIL = ""
    img = grab_screen()
    for a in sk["acts"]:
        if STOP:
            print("STOPPED: user ne roka.")
            return None
        x = dict(a)
        print(brief(x))
        res = execute(x, 1.0, img)
        if res.startswith("user ne"):
            print("STOPPED: risky action reject hua.")
            return None
        if res != "ok":
            print(f"     ({res})")
            LAST_FAIL = res
            return False
    if LAST_SUMMARY:
        sk["done"] = LAST_SUMMARY
    return True

def run(task: str):
    global client, CURRENT_TASK
    global LAST_SUMMARY
    CURRENT_TASK, LAST_SUMMARY = task, ""
    sk, subs = None, None
    try:
        import skills
        subs = skills.decompose(task)
        if subs and len(subs) >= 2:
            import planner
            return planner.run_steps(task, subs)          # bada task: steps ki list + ek-ek karke
        if subs:
            sk = subs[0]["sk"]
    except Exception as e:
        print("[skills] error:", str(e)[:100])
    if not sk:
        import re as _re
        if len(task.split()) >= 14 or _re.search(r"\b(aur\s+phir|uske\s+baad|phir|then|karke|krke)\b", task, _re.I):
            import planner
            return planner.run_llm(task)                  # model task ko steps me todega
    if sk:
        print(f"[skill] {sk['name']} (bina model call ke)")
        r = run_skill(sk)
        if r is None:
            return
        if r and not sk.get("rest"):
            print("DONE:", sk.get("done", "ho gaya"))
            return
        if r:
            task = CURRENT_TASK = sk["rest"]        # baaki kaam (jaise video click) model karega
        else:
            print("[skill] nahi chala, model se karta hoon")
    if not API_KEY:
        sys.exit("GEMINI_API_KEY set kar (AI Studio se key bana).")
    client = genai.Client(api_key=API_KEY)
    init_pool()

    print(f"Task: {task}\n(emergency stop: mouse ko top-left corner me le ja)")
    nap(0.6)
    sw, sh = pyautogui.size()
    pyautogui.moveTo(sw // 2, sh // 2)   # mouse corner me ho to fail-safe na lage

    history = []
    if os.getenv("AGENT_PLAN", "1") == "1":
        r = plan_phase(task, history)       # ek call = poora plan
        if r is not False:
            return
        print("Plan poora nahi hua, ab screen dekh ke aage badhta hoon...")
    vision_left, use_vision = 0, False
    recent = []                                  # loop pakadne ke liye: pichle actions ki keys
    stuck, prev_sig, last_acted = 0, None, False
    for step in range(1, MAX_STEPS + 1):
        if STOP:
            print("STOPPED: user ne roka.")
            return

        img = grab_screen()
        cur = sig(img)
        if prev_sig is not None and last_acted:
            if same_screen(prev_sig, cur):
                stuck += 1
                history.append(f"step {step-1}: screen me koi badlav nahi aaya, action kaam nahi kiya. Alag tareeka try kar.")
            else:
                stuck = 0
        prev_sig = cur
        if stuck >= 5:
            print("Agent atak gaya (screen badal hi nahi rahi). Task ko aur clear bol ke dobara try kar.")
            return

        if use_vision:
            vision_left, use_vision = 3, False
        escalate = stuck >= 2
        if escalate and vision_left < 2:
            vision_left = 2
        if vision_left > 0:
            vision_left -= 1
            image_part, scale, obs = vision_observation(img)
            mode = "VISION"
        else:
            image_part, scale, obs = None, 1.0, observe(img)
            mode = "OCR"
        obs = f"Active window title: {active_title()}\n" + obs

        prompt = (f"TASK: {task}\n{profiles_line()}{memory_line()}\nStep {step}/{MAX_STEPS}\nPichle steps:\n"
                  f"{chr(10).join(history[-8:]) or '(none)'}\n\nCurrent observation:\n{obs}\n\n"
                  f"Ab agle step ke actions do (har line me ek JSON).")

        count, acted, nonwait, stop_batch = 0, False, 0, False
        try:
            for x in flatten(stream_actions(prompt, image_part, escalate)):
                if STOP:
                    print("STOPPED: user ne roka.")
                    return
                a = x.get("action")
                if x.get("thought"):
                    print(f"[{step}/{mode}/{LAST_MODEL}] {str(x['thought']).strip()}")
                if not a:
                    continue
                if a == "done":
                    if nonwait:
                        history.append(f"step {step}: done abhi nahi, pehle screen pe result verify kar")
                        break
                    print("DONE:", str(x.get("summary", "")).strip())
                    return
                if a == "need_vision":
                    if mode == "VISION":
                        history.append(f"step {step}: image pehle se mili hui hai, need_vision mat bol, seedha action de")
                    else:
                        use_vision = True
                        history.append(f"step {step}: vision maanga")
                    break
                if a == "ask_user":
                    ans = input(f"Agent puchta hai: {x.get('question')}\n> ")
                    history.append(f"step {step}: user ne bola: {ans}")
                    break
                print(brief(x))
                result = execute(x, scale, img)
                history.append(f"step {step}: {json.dumps(x, ensure_ascii=False)} -> {result}")
                key = f"{a}|{x.get('text') or ''}|{round(float(x.get('x', 0) or 0) / 40)}|{round(float(x.get('y', 0) or 0) / 40)}"
                recent.append(key)
                if a != "wait" and recent[-8:].count(key) >= 3:
                    history.append(f"step {step}: WARNING: '{a}' baar-baar ho raha hai par kaam nahi aa raha. Bilkul alag tareeka try kar (keyboard shortcut / doosra button), ya ask_user bol.")
                    stuck = max(stuck, 2)
                if a != "wait" and recent[-10:].count(key) >= 5:
                    print("Agent loop me fas gaya (wahi action baar-baar). Maine rok diya. Task ko chhote steps me tod ke bol.")
                    return
                if result != "ok":
                    print(f"     ({result})")
                count += 1
                acted = True
                if a != "wait":
                    nonwait += 1
                if count >= MAX_ACTIONS:
                    break
                if a in ("click", "double_click", "right_click") and not x.get("chain"):
                    break     # click ke baad screen badalti hai, naya observation chahiye
                if result != "ok":
                    break
        except pyautogui.FailSafeException:
            raise
        except Exception as e:
            print(f"[{step}] model error: {str(e)[:160]}")
            history.append(f"step {step}: model error, retry")
            if "available nahi" in str(e):
                return
            nap(2)
            continue
        last_acted = nonwait > 0
        if count == 0 and not use_vision:
            history.append(f"step {step}: koi action nahi aaya")

    print("MAX_STEPS ho gaye, task adhura reh sakta hai.")

if __name__ == "__main__":
    if "--models" in sys.argv:
        if not API_KEY:
            sys.exit("GEMINI_API_KEY set kar.")
        client = genai.Client(api_key=API_KEY)
        for k in sorted(list_models()):
            print(k)
        sys.exit(0)
    task = " ".join(sys.argv[1:]) or input("Task kya hai? > ")
    try:
        run(task)
    except pyautogui.FailSafeException:
        print("\nEMERGENCY STOP: mouse corner me gaya, agent ruk gaya.")
    except KeyboardInterrupt:
        print("\nCtrl+C: agent band.")
