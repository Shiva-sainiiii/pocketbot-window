"""
Fast skills: common commands bina Gemini call ke, turant aur pakke (Hinglish/English).
match(task) -> {"name", "acts": [...], "rest": optional baaki kaam (model karega), "done": optional} ya None.
Match na ho to agent normal model-plan se chalta hai.
"""
import re
from urllib.parse import quote_plus

APPS = {
    "notepad": "notepad", "calculator": "calc", "calc": "calc", "paint": "mspaint", "chrome": "chrome",
    "google chrome": "chrome", "whatsapp": "whatsapp", "spotify": "spotify", "settings": "ms-settings:",
    "camera": "microsoft.windows.camera:", "file explorer": "explorer", "explorer": "explorer",
    "task manager": "taskmgr", "cmd": "cmd", "command prompt": "cmd", "vs code": "code", "vscode": "code",
    "word": "winword", "excel": "excel", "wps": "wps", "wps office": "wps", "wps writer": "wps", "edge": "msedge", "telegram": "telegram",
}
SITES = {
    "youtube": "https://www.youtube.com", "yt": "https://www.youtube.com", "gmail": "https://mail.google.com",
    "github": "https://github.com", "instagram": "https://www.instagram.com", "facebook": "https://www.facebook.com",
    "chatgpt": "https://chatgpt.com", "google": "https://www.google.com", "maps": "https://maps.google.com",
    "google maps": "https://maps.google.com", "drive": "https://drive.google.com", "linkedin": "https://www.linkedin.com",
    "amazon": "https://www.amazon.in", "flipkart": "https://www.flipkart.com", "vercel": "https://vercel.com",
}

OPEN = r"(?:khol(?:o|na|do|de)?|open(?:\s+kar(?:o|do)?)?|launch(?:\s+kar(?:o|do)?)?|chalu\s+kar(?:o|do)?|start\s+kar(?:o|do)?)"
PLAY = r"(?:chala(?:o|na|do|de)?|play(?:\s+kar(?:o|do)?)?|laga(?:o|na|do|de)?|dikha(?:o|na|do)?|sun(?:ao|na|a do)?|dekh(?:na|o)?)"
SEARCH = r"(?:search(?:\s+kar(?:o|do|na)?)?|dhoond(?:o|na)|dhundh(?:o|na)|dhundo|google\s+kar(?:o|do)?)"
ON = r"(?:pe|par|per|me|mein|on|in)"

_I = re.I


def _clean(s):
    s = s.strip().strip("\"'`“”‘’").strip(" ,.!?\u0964")
    return re.sub(r"\s+", " ", s)


def _yt(q, profile=None):
    a = {"action": "open_url", "url": "https://www.youtube.com/results?search_query=" + quote_plus(q)}
    if profile:
        a["profile"] = profile
    return a


_SHORT = [(r"\bkr\b", "kar"), (r"\bkro\b", "karo"), (r"\bkrdo\b", "kar do"), (r"\bkrke\b", "karke"), (r"\bkrna\b", "karna"),
          (r"\bbnao\b", "banao"), (r"\bbna\b", "bana"), (r"\bopn\b", "open"), (r"\bke\s+pa+s+\b", "ko"), (r"\bnayi\b", "naya")]


def _short(t):
    """typing shorthand: kr/krke/bnao, 'rajesh ke pass' -> 'rajesh ko'"""
    for a, b in _SHORT:
        t = re.sub(a, b, t, flags=re.I)
    return t


CLOSE = r"(?:band|close|quit|exit)(?:\s+kar(?:o|na|do|de)?)?"
NOCLOSE = {"awaaz", "sound", "volume", "mute", "chat", "baat", "baatein", "screen", "tab"}
TITLE_FRAG = re.compile(r"^(?:usme\s+|isme\s+)?(?:title|heading|naam)\s+(?:(?:daal|dal|likh|rakh)\w*\s+(?P<t>.+)|(?P<t2>.+?)(?:\s+(?:daal|dal|likh|rakh)\w*)?)$", re.I)


def _match1(task, profile=None):
    t = _clean(task)
    t = re.sub(r"\s+(?:do|de|dijiye|dena)$", "", t, flags=_I)      # "bhej do", "khol de" -> "bhej", "khol"
    t = _short(t)
    lead = re.match(r"^(?:usme|isme|us\s+me|is\s+me|wahan|waha)\s+", t, _I)
    inctx = bool(lead)
    if lead:
        t = t[lead.end():]
    if not t:
        return None

    # "<profile> profile me <baaki>"  -> profile alag nikalo, baaki pe skill lagao
    m = re.match(r"^(?:chrome\s+)?(?P<p>[\w ]{1,25}?)\s+profile\s+(?:me|mein|pe|par|se)\s+(?P<r>.+)$", t, _I)
    if m and not profile:
        return _match1(m["r"], _clean(m["p"]))

    # ---- WhatsApp unread ke reply ----
    if re.search(r"\bunread\b.*\b(?:reply|jawab|jawaab|answer|respond)\b|\b(?:reply|jawab|jawaab)\b.*\bunread\b|"
                 r"\b(?:sab|sabhi|saare|sabke|sabka)\b.*\b(?:msgs?|messages?)\b.*\b(?:reply|jawab)\b", t, _I):
        n = re.search(r"\b(\d{1,2})\s*(?:unread\s+)?(?:chats?|msgs?|messages?|logon)", t, _I)
        return {"name": "reply_unread", "acts": [{"action": "reply_unread", "max_chats": int(n[1]) if n else 10}], "done": "unread chats ka kaam ho gaya"}

    # ---- dost se mere behalf par lagataar baat ----
    BEH = r"(?:mere\s+(?:behalf|jagah|badle|taraf se)\s+(?:par|pe|me|mein|se)?\s*)?"
    m = (re.match(r"^(?P<c>.+?)\s+se\s+" + BEH + r"(?:baat|chat|baatein|conversation)\s+kar(?:o|na|ta rah|te raho)?\s*" + BEH + r"(?:\s*(?:aur|or|ki|ki\s+tarah)\s+(?P<g>.+))?$", t, _I)
         or re.match(r"^(?:talk|chat)\s+to\s+(?P<c>.+?)\s+on\s+my\s+behalf(?:\s+(?:and|to)\s+(?P<g>.+))?$", t, _I))
    if m:
        c = re.sub(r"^(?:mere\s+)?(?:dost|friend|frnd|yaar|bhai)\s+", "", _clean(m["c"]), flags=_I)
        c = re.sub(r"^(?:whatsapp\s+" + ON + r"\s+)", "", c, flags=_I)
        if c and len(c.split()) <= 4:
            return {"name": "converse", "acts": [{"action": "converse", "contact": c.title(), "goal": _clean(m["g"] or "")}],
                    "done": f"{c.title()} se baat poori hui"}

    # ---- folder / file kholna ----
    PRE = r"(?:mere\s+)?(?:(?:pc|laptop|computer)\s+(?:ka|ke|ki)\s+)?"
    IN = r"(?:usme|isme|us\s+me|is\s+me|uske\s+andar|iske\s+andar|wahan)"
    fm = (re.match(r"^" + PRE + r"(?P<f>.+?)\s+folder\s+(?:me|mein|ke\s+andar)\s+(?P<x>.+?)\s+(?:file\s+)?(?:ko\s+)?" + OPEN + r"$", t, _I)
          or re.match(r"^" + PRE + r"(?P<f>.+?)\s+folder\s+(?:ko\s+)?" + OPEN + r"\s+(?:aur|phir|fir)\s+" + IN + r"\s+(?P<x>.+?)\s+(?:file\s+)?(?:ko\s+)?" + OPEN + r"$", t, _I))
    if fm:
        f, x = _clean(fm["f"]), _clean(fm["x"])
        sub = re.match(r"^(?P<n>.+?)\s+(?:folder|directory)$", x, _I)
        if sub:                                   # "DESKTOP 2 folder me leads folder" -> andar ka folder
            return {"name": "open_folder", "acts": [{"action": "open_path", "folder": f, "sub": _clean(sub["n"])}],
                    "done": f"{_clean(sub['n'])} folder khul gaya"}
        return {"name": "open_file", "acts": [{"action": "open_path", "folder": f, "file": x}], "done": f"{f} folder me {x} khul gayi"}
    fm = re.match(r"^" + PRE + r"(?P<f>.+?)\s+(?:folder|directory)\s+(?:ko\s+)?" + OPEN + r"$", t, _I)
    if fm:
        f = _clean(fm["f"])
        return {"name": "open_folder", "acts": [{"action": "open_path", "folder": f}], "done": f"{f} folder khul gaya"}
    fm = re.match(r"^(?:" + IN + r"\s+)?(?P<x>.+?)\s+file\s+(?:ko\s+)?" + OPEN + r"$", t, _I)
    if fm and not re.search(r"\b(?:naya|new)\b", fm["x"], _I):
        x = _clean(re.sub(r"^" + PRE, "", fm["x"], flags=_I))
        inlast = inctx or bool(re.match(r"^" + IN + r"\s", t, _I))
        return {"name": "open_file", "acts": [{"action": "open_path", "folder": "__last__" if inlast else "", "file": x}],
                "done": f"{x} khul gayi"}

    # ---- message bhejna ----
    msg = (
        re.match(r"^(?:whatsapp\s+" + ON + r"\s+)?(?P<c>.+?)\s+ko\s+(?:message|msg|sms|text)\s+(?:bhej(?:o|na|do|de)?|send(?:\s*kar(?:o|do)?)?)\s+(?P<t>.+)$", t, _I)
        or re.match(r"^send\s+(?:a\s+)?(?:whatsapp\s+)?(?:message|msg)\s+to\s+(?P<c>.+?)\s+(?:saying|that|:)\s*(?P<t>.+)$", t, _I)
        or re.match(r"^(?:whatsapp\s+" + ON + r"\s+)?(?P<c>.+?)\s+ko\s+(?:(?:whatsapp|wa|msg|message|sms|text)\s+)?(?P<t>.+?)\s+(?:bhej(?:o|na|do|de)?|send(?:\s*kar(?:o|do)?)?|likh(?:o|do)?|bol(?:o|na|do|de)?)$", t, _I)
    )
    if msg:
        c, tx = _clean(msg["c"]), _clean(re.sub(r"^(?:ki|ye|yeh|ek)\s+", "", _clean(msg["t"]), flags=_I))
        if c and tx and len(c.split()) <= 4:
            return {"name": "send_message", "acts": [{"action": "send_message", "app": "whatsapp", "contact": c.title(), "text": tx}],
                    "done": f"{c.title()} ko message bhej diya"}

    # ---- YouTube ----
    for rx in (r"^(?:youtube|yt)\s+" + ON + r"\s+(?P<q>.+?)\s+" + PLAY + r"$",
               r"^(?P<q>.+?)\s+(?:youtube|yt)\s+" + ON + r"\s+" + PLAY + r"$",
               r"^(?:play|chala(?:o)?)\s+(?P<q>.+?)\s+(?:on|pe|par)\s+(?:youtube|yt)$",
               r"^(?P<q>.+?)\s+" + ON + r"\s+(?:youtube|yt)\s+" + PLAY + r"$"):
        m = re.match(rx, t, _I)
        if m and _clean(m["q"]):
            q = _clean(m["q"])
            return {"name": "youtube_play", "acts": [_yt(q, profile)],
                    "rest": f"YouTube search results khule hain ('{q}'). Sabse relevant pehle video (ad ya Shorts nahi) pe click karke play kar. "
                            f"Video chalne lage tab done bol.",
                    "done": f"{q} chal raha hai"}
    m = re.match(r"^(?:youtube|yt)\s+" + ON + r"\s+(?P<q>.+?)\s+" + SEARCH + r"$", t, _I)
    if m:
        return {"name": "youtube_search", "acts": [_yt(_clean(m["q"]), profile)], "done": "YouTube pe search khol diya"}

    # ---- naya Word/WPS document ----
    nd = re.match(r"^(?:(?P<app>wps(?:\s+office)?|word|ms\s+word|microsoft\s+word)\s+(?:me|mein|pe|par)\s+)?(?:ek\s+)?(?:naya|new)\s+(?:(?:word|wps|docx?)\s+)?"
                  r"(?:file|document|doc|page)\s*(?:" + OPEN + r"|banao|bana|create(?:\s+kar\w*)?)?\s*(?P<rest>.*)$", t, _I)
    if nd:
        rest = _clean(nd["rest"])
        title, body = "", ""
        mt = re.search(r"(?:title|heading|naam)\s+(?:(?:daal|dal|likh|rakh)\w*\s+(?P<a>.+)|(?P<b>.+?)(?:\s+(?:daal|dal|likh|rakh)\w*|\s+ho|\s+se)?)$", rest, _I)
        if mt:
            title = _clean(mt["a"] or mt["b"] or "")
        app = (nd["app"] or "").lower()
        app = "wps" if "wps" in app else "word" if "word" in app else "auto"
        return {"name": "new_doc", "acts": [{"action": "new_doc", "app": app, "title": title.title() if title.islower() else title, "text": body}],
                "done": "naya document khul gaya" + (f" (title: {title})" if title else "")}

    # ---- app band karna ----
    cm = re.match(r"^(?P<x>.+?)\s+(?:ko\s+)?" + CLOSE + r"$", t, _I) or re.match(r"^(?:close|quit|exit)\s+(?P<x>.+)$", t, _I)
    if cm:
        x = re.sub(r"\b(app|window|ko)\b", "", _clean(cm["x"]), flags=_I).strip().lower()
        x = re.sub(r"\s+", " ", x)
        if x and len(x.split()) <= 3 and not (set(x.split()) & NOCLOSE):
            return {"name": "close_app", "acts": [{"action": "close_app", "name": x}], "done": f"{x} band ho gaya"}

    # ---- site / app kholna ----
    m = re.match(r"^(?P<x>.+?)\s+(?:ko\s+)?" + OPEN + r"$", t, _I) or re.match(r"^" + OPEN + r"\s+(?P<x>.+)$", t, _I)
    if m:
        x = re.sub(r"\b(app|website|site|ko)\b", "", _clean(m["x"]), flags=_I).strip().lower()
        x = re.sub(r"\s+", " ", x)
        if x in SITES or re.match(r"^[\w-]+\.(com|in|org|net|io|dev|app)(/\S*)?$", x):
            url = SITES.get(x) or "https://" + x
            a = {"action": "open_url", "url": url}
            if profile:
                a["profile"] = profile
            return {"name": "open_site", "acts": [a], "done": f"{x} khul gaya"}
        if x in APPS and not profile:
            return {"name": "open_app", "acts": [{"action": "open_app", "name": APPS[x]}], "done": f"{x} khul gaya"}
        if x == "chrome" and profile:
            return {"name": "open_chrome", "acts": [{"action": "open_chrome", "profile": profile}], "done": f"Chrome {profile} profile me khul gaya"}

    # ---- Google search ----
    for rx in (r"^google\s+" + ON + r"\s+(?P<q>.+?)\s+" + SEARCH + r"$",
               r"^(?P<q>.+?)\s+" + SEARCH + r"$",
               r"^(?:search|google)\s+(?P<q>.+)$"):
        m = re.match(rx, t, _I)
        if m and _clean(m["q"]) and len(_clean(m["q"]).split()) <= 12:
            a = {"action": "open_url", "url": "https://www.google.com/search?q=" + quote_plus(_clean(m["q"]))}
            if profile:
                a["profile"] = profile
            return {"name": "google_search", "acts": [a], "done": "Google pe search khol diya"}

    # ---- system ----
    tl = t.lower()
    if len(tl.split()) > 6:
        return None
    if re.match(r"^(?:\w+\s+){0,1}(?:volume|awaaz|sound)\b.*\b(badha\w*|up|zyada|tez|increase|high)\b", tl):
        return {"name": "volume_up", "acts": [{"action": "hotkey", "keys": ["volumeup"]}] * 6, "done": "volume badha diya"}
    if re.match(r"^(?:\w+\s+){0,1}(?:volume|awaaz|sound)\b.*\b(kam|ghata\w*|down|dheema|decrease|low)\b", tl):
        return {"name": "volume_down", "acts": [{"action": "hotkey", "keys": ["volumedown"]}] * 6, "done": "volume kam kar diya"}
    if re.match(r"^(?:mute|unmute|awaaz band|sound band|volume mute)(?:\s+kar(?:o|do)?)?$", tl):
        return {"name": "mute", "acts": [{"action": "hotkey", "keys": ["volumemute"]}], "done": "ho gaya"}
    if re.match(r"^(?:\w+\s+){0,2}screenshot\b.*\b(le|lo|lena|kheench\w*|capture|kar)\b", tl):
        return {"name": "screenshot", "acts": [{"action": "hotkey", "keys": ["win", "printscreen"]}],
                "done": "screenshot Pictures/Screenshots me save ho gaya"}
    return None


SPLIT = r"\s+(?:aur\s+phir|uske\s+baad|aur|phir|fir|then|and\s+then)\s+|\s+karke\s+|(?<=\bkar)\s+(?=(?:usme|isme)\b)"


def describe(sk):
    a = sk["acts"][0]
    k = a.get("action")
    if k == "open_app":
        return f"{a['name']} kholna"
    if k == "open_url":
        return "Website kholna: " + a["url"].replace("https://", "")[:40]
    if k == "close_app":
        return f"{a['name']} band karna"
    if k == "send_message":
        return f"{a['contact']} ko '{a['text'][:30]}' bhejna"
    if k == "new_doc":
        return "Naya document banana" + (f" (title: {a['title']})" if a.get("title") else "")
    if k == "open_path":
        return "Folder/file kholna: " + (a.get("file") or a.get("sub") or a.get("folder") or "")
    return sk["name"].replace("_", " ")


def decompose(task, profile=None):
    """task -> [{"cmd","sk","title"}] sirf rules se (bina model). Kisi hisse ka rule na mile to None (model decompose karega)."""
    whole = _match1(task, profile)
    if whole:
        return [{"cmd": task, "sk": whole, "title": describe(whole)}]
    t = _short(_clean(re.sub(r"[,;]+", " ", task)))
    parts = [p.strip() for p in re.split(SPLIT, t, flags=_I) if p.strip()]
    if len(parts) < 2:
        return None
    subs = []
    for p in parts:
        m = TITLE_FRAG.match(p)
        if m and subs and subs[-1]["sk"]["acts"][-1].get("action") == "new_doc":
            ttl = _clean(m["t"] or m["t2"] or "")
            subs[-1]["sk"]["acts"][-1]["title"] = ttl.title() if ttl.islower() else ttl
            subs[-1]["title"] = describe(subs[-1]["sk"])
            continue
        sk = _match1(p, profile)
        if sk is None:
            return None
        subs.append({"cmd": p, "sk": sk, "title": describe(sk)})
    for i, sub in enumerate(subs):               # pehle WPS/Word khola ho to naya doc usi me
        act = sub["sk"]["acts"][-1]
        if act.get("action") == "new_doc" and act.get("app") == "auto":
            for prev in subs[:i][::-1]:
                pa = prev["sk"]["acts"][0]
                if pa.get("action") == "open_app" and pa.get("name") in ("wps", "winword"):
                    act["app"] = "wps" if pa["name"] == "wps" else "word"
                    break
    return subs or None


def match(task, profile=None):
    """purana interface: ek (jodi hui) skill ya None"""
    subs = decompose(task, profile)
    if not subs:
        return None
    if len(subs) == 1:
        return subs[0]["sk"]
    if any(x["sk"].get("rest") for x in subs[:-1]):
        return None
    return {"name": " + ".join(x["sk"]["name"] for x in subs), "acts": [a for x in subs for a in x["sk"]["acts"]],
            "rest": subs[-1]["sk"].get("rest"), "done": subs[-1]["sk"].get("done", "ho gaya")}
