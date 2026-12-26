"""
Leads follow-up (WhatsApp Business desktop) - context-aware, rule based, human-approved.

Flow:  scan (chats padho) -> leads.db me summary + last message  ->  rules decide kisko kab reply/follow-up
       -> Gemini draft likhta hai (business.json ke hisaab se) -> tu UI me Send dabata hai -> chat kholke bhejta + verify.
Default me KOI message khud nahi jata (business.json: "auto_send": false).
"""
import os, re, json, time, random, sqlite3, datetime, threading, ctypes
import agent

BASE = agent.BASE
DB_PATH = BASE / "leads.db"
BIZ_PATH = BASE / "business.json"

DEFAULT_BIZ = {
    "owner": "",
    "business": "Freelance website developer",
    "offer": "<APNA OFFER YAHAN LIKH: jaise 'Clinics/shops ke liye professional website, pehle free demo'>",
    "price_note": "<PRICE RANGE YAHAN LIKH. Lead puche tabhi price batana, warna nahi>",
    "tone": "Hinglish, friendly, chhota (2-3 line), bina pressure, emoji kam",
    "language_rule": "Lead jis language me likhe usi me reply (Hindi/Hinglish/English)",
    "cta": "free demo dekhne ke liye 'haan' bolo",
    "never": ["fake urgency", "results ki guarantee", "price jab tak lead na puche"],
    "hours": {"start": 10, "end": 20},
    "followup_after_hours": [3, 24, 72, 168],
    "max_followups": 4,
    "daily_cap": 25,
    "min_gap_sec": [45, 120],
    "reply_sla_min": 15,
    "auto_send": False,
    "scan_limit": 15,
    "scan_every_min": 30,
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS leads(
  key TEXT PRIMARY KEY, name TEXT, stage TEXT DEFAULT 'new', status TEXT DEFAULT 'active',
  summary TEXT DEFAULT '', intent TEXT DEFAULT 'unknown', transcript TEXT DEFAULT '[]',
  last_dir TEXT DEFAULT 'me', needs_reply INTEGER DEFAULT 1, last_text TEXT DEFAULT '', last_ts REAL,
  row_sig TEXT DEFAULT '', followups INTEGER DEFAULT 0, asked TEXT DEFAULT '', notes TEXT DEFAULT '', updated REAL);
CREATE TABLE IF NOT EXISTS drafts(
  id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT, kind TEXT, n INTEGER DEFAULT 0, text TEXT,
  note TEXT DEFAULT '', needs_owner INTEGER DEFAULT 0, status TEXT DEFAULT 'pending', created REAL, sent REAL);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, key TEXT, kind TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
"""

JOB = {"running": False, "msg": ""}
_job_lock = threading.Lock()


# ---------------- basics ----------------
def biz():
    try:
        d = json.loads(BIZ_PATH.read_text(encoding="utf-8"))
    except Exception:
        d = {}
    out = dict(DEFAULT_BIZ)
    out.update(d)
    return out


def db():
    c = sqlite3.connect(DB_PATH, timeout=15)
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA)
    return c


def kv_get(k, default=""):
    with db() as c:
        r = c.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
    return r["v"] if r else default


def kv_set(k, v):
    with db() as c:
        c.execute("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, str(v)))


def event(key, kind, text=""):
    with db() as c:
        c.execute("INSERT INTO events(ts,key,kind,text) VALUES(?,?,?,?)", (time.time(), key, kind, text[:300]))


def norm_key(name):
    d = re.sub(r"\D", "", name)
    return d[-10:] if len(d) >= 8 else re.sub(r"\s+", " ", name.lower().strip())


def idle_seconds():
    try:
        class LII(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
        li = LII()
        li.cbSize = ctypes.sizeof(li)
        ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li))
        return (ctypes.windll.kernel32.GetTickCount() - li.dwTime) / 1000.0
    except Exception:
        return 9999.0


def in_hours(now=None, b=None):
    b = b or biz()
    h = datetime.datetime.fromtimestamp(now or time.time()).hour
    return b["hours"]["start"] <= h < b["hours"]["end"]


def sent_today():
    t0 = datetime.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    with db() as c:
        return c.execute("SELECT COUNT(*) n FROM events WHERE kind='sent' AND ts>=?", (t0,)).fetchone()["n"]


def can_send(b=None):
    b = b or biz()
    if not in_hours(b=b):
        return False, f"abhi working hours ({b['hours']['start']}-{b['hours']['end']}) ke bahar hai"
    if sent_today() >= b["daily_cap"]:
        return False, f"aaj ka cap ({b['daily_cap']}) poora"
    with db() as c:
        r = c.execute("SELECT MAX(ts) t FROM events WHERE kind='sent'").fetchone()
    gap = b["min_gap_sec"][0]
    if r and r["t"] and time.time() - r["t"] < gap:
        return False, f"{int(gap - (time.time() - r['t']))}s ruko (do messages ke beech gap)"
    return True, ""


# ---------------- rules ----------------
def decide(L, b, now):
    """lead row -> {'kind': reply|followup|cold, 'n':, 'due': ts} ya None"""
    if L["status"] != "active" or L["intent"] == "declined":
        return None
    ts = L["last_ts"] or now
    if L["last_dir"] == "lead" and L["needs_reply"]:
        return {"kind": "reply", "n": 0, "due": ts}
    n = L["followups"] or 0
    if L["last_dir"] == "me" or not L["needs_reply"]:
        if n >= b["max_followups"]:
            return {"kind": "cold", "n": n, "due": ts}
        delays = b["followup_after_hours"]
        return {"kind": "followup", "n": n + 1, "due": ts + delays[min(n, len(delays) - 1)] * 3600}
    return None


# ---------------- drafting ----------------
def draft_system(b):
    return (f"Tu {b['owner']} ({b['business']}) ka WhatsApp assistant hai. Lead ko {b['owner']} ki taraf se message likhta hai.\n"
            f"Offer: {b['offer']}\nPrice info: {b['price_note']}\nTone: {b['tone']}\nLanguage: {b['language_rule']}\n"
            f"CTA: {b['cta']}\nKabhi mat kar: {', '.join(b['never'])}\n\n"
            "Rules: sirf EK message likh (max 3 chhoti lines). Jo baat upar nahi likhi (price, timeline, guarantee, features) use invent mat kar. "
            "Agar lead ne kuch aisa pucha jiska jawab upar ki info me nahi hai to needs_owner=true kar aur ek safe line likh "
            "('main check karke batata hoon'). Follow-up me pichli baat ka reference de, generic 'just checking in' mat likh. "
            "Agar lead ne saaf mana kiya hai to text khali rakh.\n"
            'OUTPUT sirf JSON: {"text": "...", "needs_owner": false, "note": "1 line: ye message kyun"}')


def make_draft(L, d, b):
    tr = json.loads(L["transcript"] or "[]")[-8:]
    convo = "\n".join(f"{'ME' if m.get('from') == 'me' else 'LEAD'}: {m.get('text', '')}" for m in tr) or "(history nahi)"
    hrs = max(0, (time.time() - (L["last_ts"] or time.time())) / 3600)
    what = "Lead ke last message ka reply" if d["kind"] == "reply" else f"Follow-up #{d['n']} (lead ne {hrs:.0f} ghante se reply nahi diya)"
    prompt = (f"Aaj: {datetime.datetime.now():%A %d %b %Y %I:%M %p}\nLead: {L['name']}\nStage: {L['stage']} | intent: {L['intent']}\n"
              f"Summary: {L['summary']}\nPending sawaal: {L['asked'] or '-'}\nOwner ke notes: {L['notes'] or '-'}\n\n"
              f"Chat (purana -> naya):\n{convo}\n\nKaam: {what}. Message likh.")
    j = agent.ask_json(prompt, None, draft_system(b))
    text = str(j.get("text") or "").strip()
    return text, bool(j.get("needs_owner")), str(j.get("note") or "")[:160]


def refresh_drafts(limit=5):
    """DB se: jinka time aa gaya unke draft banao (UI nahi chhoota, sirf model call)"""
    b, now, made = biz(), time.time(), 0
    with db() as c:
        leads = c.execute("SELECT * FROM leads WHERE status='active'").fetchall()
        have = {r["key"] for r in c.execute("SELECT key FROM drafts WHERE status IN ('pending','approved')")}
    leads = sorted(leads, key=lambda L: (L["last_dir"] != "lead", L["last_ts"] or 0))
    for L in leads:
        if made >= limit or agent.STOP:
            break
        if L["key"] in have or float(kv_get("snooze:" + L["key"], "0") or 0) > now:
            continue
        d = decide(L, b, now)
        if not d:
            continue
        if d["kind"] == "cold":
            with db() as c:
                c.execute("UPDATE leads SET status='cold' WHERE key=?", (L["key"],))
            event(L["key"], "cold", f"{d['n']} follow-up ke baad bhi reply nahi")
            continue
        if now < d["due"]:
            continue
        try:
            text, needs_owner, note = make_draft(L, d, b)
        except Exception as e:
            JOB["msg"] = "draft error: " + str(e)[:80]
            break
        if not text:
            with db() as c:
                c.execute("UPDATE leads SET status='paused' WHERE key=?", (L["key"],))
            event(L["key"], "paused", note or "model ne message nahi likha (lead ne mana kiya?)")
            continue
        with db() as c:
            c.execute("INSERT INTO drafts(key,kind,n,text,note,needs_owner,status,created) VALUES(?,?,?,?,?,?,?,?)",
                      (L["key"], d["kind"], d["n"], text, note, int(needs_owner),
                       "approved" if (b["auto_send"] and not needs_owner) else "pending", now))
        made += 1
    return made


# ---------------- reading the screen ----------------
DATE_RE = re.compile(r"^(today|yesterday|monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
                     r"\d{1,2}:\d{2}\s?(am|pm)?|\d{1,2}/\d{1,2}/\d{2,4})$", re.I)


def list_rows(items, W, H):
    """OCR items [(text,x,y)] -> chat list rows [(name, x, y, sig)] (date wali line se row pehchanta hai)"""
    col = [i for i in items if i[1] < W * 0.26 and H * 0.16 < i[2] < H * 0.95]
    rows = []
    for t, x, y in col:
        if not DATE_RE.match(t.strip()):
            continue
        same = sorted((c for c in col if abs(c[2] - y) <= 14 and c[1] < x - 20 and not DATE_RE.match(c[0].strip())), key=lambda c: c[1])
        if not same:
            continue
        name = same[0]
        below = [c[0] for c in col if 10 < c[2] - y <= 45 and c[1] < W * 0.26]
        rows.append((name[0], name[1], name[2], f"{name[0]}|{t}|{' '.join(below)[:60]}"))
    return sorted(rows, key=lambda r: r[2])


EXTRACT_SYS = ("Tu WhatsApp chat screenshot padhta hai. Right side wale (hare/dark-green) bubbles = 'me' (business owner), "
               "left side wale = 'lead'. Sirf JSON de, koi explanation nahi.")


def read_open_chat():
    img = agent.grab_screen()
    W, H = img.size
    part, _, _ = agent.vision_observation(img.crop((int(W * 0.26), int(H * 0.04), W, int(H * 0.92))))
    now = datetime.datetime.now()
    prompt = (f"Aaj: {now:%A %d %B %Y, %I:%M %p}. Is chat me jo messages dikh rahe hain (max pichle 8) oldest se newest padh ke ye JSON de:\n"
              '{"messages":[{"from":"lead|me","text":"..."}], "last_from":"lead|me", "last_age_hours": <number, date separator '
              '(TODAY/YESTERDAY/weekday/date) aur message ke time se andaza>, "needs_reply": <true agar lead ka last message jawab maangta hai; '
              '"ok/thanks" jaisa closing ho to false>, "summary": "lead kaun hai, kya chahta hai, ab tak kya baat hui (max 2 line)", '
              '"intent": "hot|warm|cold|declined|unknown", "stage": "new|interested|price_asked|demo_sent|negotiating|won|lost", '
              '"asked": "lead ka koi unanswered sawaal ya khali string"}')
    j = agent.ask_json(prompt, part, EXTRACT_SYS)
    if j.get("last_from") not in ("lead", "me") or not isinstance(j.get("messages"), list):
        raise ValueError("chat samajh nahi aayi")
    return j


def upsert(name, j, sig):
    key, now = norm_key(name), time.time()
    msgs = [m for m in j["messages"] if isinstance(m, dict)][-8:]
    last_text = str(msgs[-1].get("text", ""))[:200] if msgs else ""
    try:
        age = max(0.0, float(j.get("last_age_hours") or 0))
    except Exception:
        age = 0.0
    with db() as c:
        old = c.execute("SELECT * FROM leads WHERE key=?", (key,)).fetchone()
        changed = (not old) or old["last_text"] != last_text or old["last_dir"] != j["last_from"]
        ts = (now - age * 3600) if changed else old["last_ts"]
        fu = 0 if (j["last_from"] == "lead") else (old["followups"] if old else 0)
        status = old["status"] if old else "active"
        if j.get("intent") == "declined" or j.get("stage") == "lost":
            status = "lost"
        elif j.get("stage") == "won":
            status = "won"
        vals = (name, j.get("stage") or "new", status, str(j.get("summary", ""))[:400], j.get("intent") or "unknown",
                json.dumps(msgs, ensure_ascii=False), j["last_from"], 1 if j.get("needs_reply", True) else 0,
                last_text, ts, sig, fu, str(j.get("asked", ""))[:200], now, key)
        if old:
            c.execute("UPDATE leads SET name=?,stage=?,status=?,summary=?,intent=?,transcript=?,last_dir=?,needs_reply=?,"
                      "last_text=?,last_ts=?,row_sig=?,followups=?,asked=?,updated=? WHERE key=?", vals)
        else:
            c.execute("INSERT INTO leads(name,stage,status,summary,intent,transcript,last_dir,needs_reply,last_text,last_ts,"
                      "row_sig,followups,asked,updated,key) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", vals)
        if changed and old:       # nayi baat hui -> purane draft stale
            c.execute("UPDATE drafts SET status='stale' WHERE key=? AND status IN ('pending','approved')", (key,))
    if changed:
        event(key, "seen", f"{j['last_from']}: {last_text[:80]}")
    return changed


def scan(limit=None, progress=lambda m: None):
    """WhatsApp chat list ke upar se `limit` chats padho. Sirf badli hui chats pe model call lagta hai."""
    import pyautogui
    b = biz()
    limit = limit or b["scan_limit"]
    agent.ensure_ready()
    agent.open_app("whatsapp")
    for _ in range(15):
        if "whatsapp" in agent.active_title().lower():
            break
        time.sleep(0.3)
    else:
        raise RuntimeError("WhatsApp window nahi khuli")
    time.sleep(1.0)
    pyautogui.press("esc")
    time.sleep(0.4)
    seen, done, changed, skipped = set(), 0, 0, 0
    for page in range(6):
        img = agent.grab_screen()
        W, H = img.size
        rows = [r for r in list_rows(agent.ocr_items(img), W, H) if norm_key(r[0]) not in seen]
        if not rows:
            break
        for name, x, y, sig in rows:
            if agent.STOP or done >= limit:
                break
            key = norm_key(name)
            seen.add(key)
            with db() as c:
                old = c.execute("SELECT row_sig,summary FROM leads WHERE key=?", (key,)).fetchone()
            if old and old["row_sig"] == sig and old["summary"]:
                skipped += 1
                done += 1
                continue                        # chat badli hi nahi: click/model call bachao
            progress(f"padh raha hoon: {name} ({done + 1}/{limit})")
            pyautogui.click(x, y)
            time.sleep(1.1)
            try:
                j = read_open_chat()
                changed += 1 if upsert(name, j, sig) else 0
            except Exception as e:
                event(key, "scan_error", str(e)[:120])
                progress(f"{name}: padh nahi paya ({str(e)[:50]})")
            done += 1
        if agent.STOP or done >= limit:
            break
        pyautogui.moveTo(int(W * 0.13), int(H * 0.55))
        pyautogui.scroll(-600)
        time.sleep(0.8)
    kv_set("last_scan", time.time())
    return f"scan poora: {done} chats, {changed} me nayi baat, {skipped} unchanged (skip)"


# ---------------- sending ----------------
def send_draft(did, progress=lambda m: None):
    b = biz()
    with db() as c:
        d = c.execute("SELECT * FROM drafts WHERE id=?", (did,)).fetchone()
        L = c.execute("SELECT * FROM leads WHERE key=?", (d["key"],)).fetchone() if d else None
    if not d or not L:
        return "draft nahi mila"
    if d["status"] not in ("pending", "approved"):
        return f"draft ka status {d['status']} hai"
    ok, why = can_send(b)
    if not ok:
        return why
    agent.ensure_ready()
    progress(f"{L['name']} ki chat khol raha hoon")
    r = agent.open_chat("whatsapp", L["name"])
    if r != "ok":
        with db() as c:
            c.execute("UPDATE drafts SET status='failed', note=? WHERE id=?", (r[:150], did))
        event(L["key"], "send_fail", r)
        return r
    st, ver = agent.post_text(d["text"], L["name"], ask=False)
    now = time.time()
    with db() as c:
        c.execute("UPDATE drafts SET status='sent', sent=? WHERE id=?", (now, did))
        c.execute("UPDATE leads SET last_dir='me', last_ts=?, last_text=?, needs_reply=1, row_sig='', followups=? WHERE key=?",
                  (now, d["text"][:200], 0 if d["kind"] == "reply" else d["n"], L["key"]))
    event(L["key"], "sent", d["text"])
    return "bhej diya" + (" (screen pe verify hua)" if ver else " (verify nahi ho paya, ek baar dekh le)" if ver is False else "")


# ---------------- job runner / autopilot ----------------
def busy():
    return JOB["running"]


def start_job(fn, busy_fn=lambda: False):
    with _job_lock:
        if JOB["running"] or busy_fn():
            return False
        JOB["running"], JOB["msg"] = True, "shuru..."

    def run():
        agent.STOP = False
        try:
            r = fn(lambda m: JOB.update(msg=m))
            JOB["msg"] = r if isinstance(r, str) else "ho gaya"
        except Exception as e:
            JOB["msg"] = "error: " + str(e)[:100]
        finally:
            JOB["running"] = False
    threading.Thread(target=run, daemon=True).start()
    return True


def scan_and_draft(progress):
    msg = scan(progress=progress)
    n = refresh_drafts()
    return f"{msg}. {n} naye draft"


def autopilot(busy_fn):
    """background: scan (sirf jab tu idle ho) + draft + approved messages bhejna. Auto-scan UI toggle se on/off."""
    while True:
        time.sleep(30)
        try:
            b = biz()
            if not JOB["running"]:
                refresh_drafts(2)                                   # DB only, UI nahi chhoota
            if busy_fn() or JOB["running"]:
                continue
            with db() as c:
                nxt = c.execute("SELECT id FROM drafts WHERE status='approved' ORDER BY id LIMIT 1").fetchone()
            if nxt and can_send(b)[0] and idle_seconds() > 20:
                start_job(lambda p: send_draft(nxt["id"], p), busy_fn)
                time.sleep(random.uniform(*b["min_gap_sec"]))
                continue
            last = float(kv_get("last_scan", "0") or 0)
            if (kv_get("autoscan", "0") == "1" and in_hours(b=b) and idle_seconds() > 120
                    and time.time() - last > b["scan_every_min"] * 60):
                start_job(scan_and_draft, busy_fn)
        except Exception as e:
            JOB["msg"] = "autopilot: " + str(e)[:80]


# ---------------- UI data ----------------
def _age(ts):
    if not ts:
        return "-"
    h = (time.time() - ts) / 3600
    return f"{int(h * 60)}m" if h < 1 else f"{h:.0f}h" if h < 48 else f"{h / 24:.0f}d"


def state():
    b = biz()
    now = time.time()
    with db() as c:
        drafts = [dict(r) for r in c.execute(
            "SELECT d.*, l.name, l.summary, l.last_text, l.last_dir, l.last_ts FROM drafts d JOIN leads l ON l.key=d.key "
            "WHERE d.status IN ('pending','approved') ORDER BY d.needs_owner DESC, d.kind='reply' DESC, d.id")]
        leads = [dict(r) for r in c.execute("SELECT * FROM leads ORDER BY updated DESC LIMIT 80")]
    for d in drafts:
        d["age"] = _age(d["last_ts"])
    rows = []
    for L in leads:
        nx = decide(L, b, now)
        due = "-" if not nx or nx["kind"] == "cold" else ("abhi" if now >= nx["due"] else f"{max(1, int((nx['due'] - now) / 3600))}h me")
        rows.append({"name": L["name"], "stage": L["stage"], "status": L["status"], "dir": L["last_dir"], "age": _age(L["last_ts"]),
                     "summary": L["summary"], "next": (nx["kind"] if nx else "-") + (f" {due}" if nx and nx["kind"] != "cold" else ""),
                     "followups": L["followups"]})
    return {"drafts": drafts, "leads": rows, "job": dict(JOB), "autoscan": kv_get("autoscan", "0") == "1",
            "sent_today": sent_today(), "cap": b["daily_cap"], "in_hours": in_hours(b=b),
            "last_scan": _age(float(kv_get("last_scan", "0") or 0)) if kv_get("last_scan") else "-",
            "auto_send": b["auto_send"]}
