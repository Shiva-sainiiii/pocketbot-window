"""
Bade WhatsApp kaam (tere khud ke kehne par, tere account se):
  reply_unread : jitne chats me unread msg hain unka reply
  converse     : kisi ek dost se tere behalf par lagataar baat (naya msg aaye to reply, ruko bolne tak / limit tak)
Safety: paise/OTP/password/address/emotional/serious/group/media/"tu bot hai?" jaisi cheezon pe agent KHUD reply nahi karta,
        bas rok ke tujhe batata hai ([OWNER]). Har message se pehle 'ruko' bolke rokne ka chhota window milta hai.
"""
import re, time, random, difflib
import agent, leads

OWNER_RULES = r"(?i)otp|password|\bpin\b|cvv|card number|account number|upi|udhar|loan|paise bhej|transfer|aadhaar|pan card"


def _pane(img):
    W, H = img.size
    return img.crop((int(W * 0.26), int(H * 0.04), W, int(H * 0.92)))


def chat_text():
    """khuli chat ka OCR text (naya message aaya ya nahi ye pakadne ke liye, model call nahi lagta)"""
    img = agent.grab_screen()
    W, H = img.size
    items = agent.ocr_items(img.crop((int(W * 0.26), int(H * 0.14), W, int(H * 0.88))))
    return " | ".join(t for t, _, _ in sorted(items, key=lambda i: (i[2], i[1])))


def changed(a, b):
    return a != b and difflib.SequenceMatcher(None, a[-600:], b[-600:]).ratio() < 0.985


def system_prompt(contact, goal):
    mem = agent.memory_line() or ""
    return (
        f"Tu apne owner ki taraf se WhatsApp pe '{contact}' ko reply likhta hai (owner ne khud ye karne ko kaha hai).\n"
        "Screenshot me right side ke (hare) bubbles = ME (owner), left side wale = samne wala.\n"
        f"{mem}Style: owner ke pichle messages jaisi — chhote (1-2 line), casual, Roman Hinglish/English (samne wale ki language), "
        "emoji utne hi jitne owner use karta hai.\n"
        f"Goal: {goal or 'normal dostana baat'}.\n"
        "RULES: Khud ko AI/bot kabhi mat bata, par agar samne wala saaf puche 'tu bot/AI hai kya?' ya 'tu kaun hai?' to needs_owner=true. "
        "Jo baat owner ke notes me nahi hai (plans, paise, location, appointment, kisi ka raaz, koi vaada) uski jhooti jaankari ya "
        "commitment mat de - needs_owner=true. Paise/UPI, OTP/password, address, emotional/serious baat, jhagda, legal/medical, "
        "voice note/photo/video/document jo tu padh nahi sakta, ya group chat: needs_owner=true (group me is_group=true). "
        "Last message owner ka (ME) ho ya jawab ki zarurat na ho to needs_reply=false. Baat khatam ho rahi ho (bye/good night) to end=true.\n"
        'Sirf JSON: {"last_from":"lead|me","needs_reply":true,"text":"reply ya khali","needs_owner":false,"why":"1 line",'
        '"is_group":false,"end":false,"friend_said":"unke last msg ka chhota saar"}')


def step(contact, goal=""):
    img = agent.grab_screen()
    part, _, _ = agent.vision_observation(_pane(img))
    j = agent.ask_json("Is chat ka last message dekh ke agla reply batao.", part, system_prompt(contact, goal))
    if j.get("last_from") not in ("lead", "me"):
        raise ValueError("chat samajh nahi aayi")
    return j


def owner_alert(msg):
    print(f"[OWNER] {msg}")
    agent.LAST_SUMMARY = msg


def send_reply(text, contact):
    import pyautogui
    text = agent.to_roman(text)
    time.sleep(min(6.0, 1.2 + 0.04 * len(text) + random.random() * 1.5))      # insaan jaisa delay
    img = agent.grab_screen()
    W, H = img.size
    p = agent.find_target("Type a message")
    x, y = p if p else (int(W * 0.62), int(H * 0.945))
    pyautogui.click(x, y)
    time.sleep(0.3)
    agent.type_text(text)
    time.sleep(0.3)
    ok = agent.confirm({"action": "send_message", "contact": contact, "text": text, "_auth": True,
                        "note": f"{contact} ko '{text[:50]}'"})
    if not ok:
        pyautogui.hotkey("ctrl", "a")
        pyautogui.press("delete")
        return False
    pyautogui.press("enter")
    time.sleep(1.0)
    if agent.verify_sent(text) is False:
        print("     (reply gaya par screen pe dikha nahi, ek baar dekh le)")
    return True


def _ensure_whatsapp():
    import pyautogui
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


# ---------------- unread ----------------
def unread_rows(items, W, H):
    """chat list rows me se jin pe unread badge (chhota number) hai"""
    col = [i for i in items if i[1] < W * 0.26 and H * 0.16 < i[2] < H * 0.95]
    out = []
    for name, x, y, sig in leads.list_rows(items, W, H):
        if any(re.fullmatch(r"\d{1,3}", t.strip()) and cx > W * 0.2 and 10 < cy - y <= 45 for t, cx, cy in col):
            out.append((name, x, y))
    return out


def reply_unread(act):
    import pyautogui
    max_chats = int(act.get("max_chats") or 10)
    skip = {leads.norm_key(n) for n in (agent._jload(agent.MEM_FILE, {}).get("no_auto_reply") or [])}
    agent.ensure_ready()
    _ensure_whatsapp()
    agent.QUIET = True
    done, owner, skipped, seen = [], [], 0, set()
    W, H = pyautogui.size()
    try:
        for page in range(4):
            while len(done) + len(owner) < max_chats and not agent.STOP:
                img = agent.grab_screen()
                W, H = img.size
                rows = [r for r in unread_rows(agent.ocr_items(img), W, H) if leads.norm_key(r[0]) not in seen]
                if not rows:
                    break
                name, x, y = rows[0]
                seen.add(leads.norm_key(name))
                if leads.norm_key(name) in skip:
                    skipped += 1
                    continue
                print(f"   unread: {name}")
                pyautogui.click(x, y)
                time.sleep(1.2)
                j = step(name, "unread message ka reply")
                if j.get("is_group"):
                    skipped += 1
                    continue
                if j.get("last_from") == "me" or not j.get("needs_reply"):
                    continue
                if j.get("needs_owner") or not j.get("text") or re.search(OWNER_RULES, str(j.get("friend_said", ""))):
                    owner.append(f"{name} ({j.get('why', 'tujhe dekhna hai')[:40]})")
                    continue
                if send_reply(j["text"], name):
                    done.append(name)
                else:
                    break
            if agent.STOP or len(done) + len(owner) >= max_chats:
                break
            pyautogui.moveTo(int(W * 0.13), int(H * 0.55))
            pyautogui.scroll(-600)
            time.sleep(0.8)
    finally:
        agent.QUIET = False
    msg = f"{len(done)} chats me reply kiya" + (f" ({', '.join(done[:5])})" if done else "")
    if owner:
        msg += f". {len(owner)} tujhe dekhni hain: " + "; ".join(owner[:4])
    if skipped:
        msg += f". {skipped} skip (group/no-reply list)"
    agent.LAST_SUMMARY = msg
    print("[summary] " + msg)
    return "ok"


# ---------------- continuous conversation ----------------
def converse(act):
    contact = str(act.get("contact", "")).strip()
    goal = str(act.get("goal", "")).strip()
    max_turns = int(act.get("max_turns") or 30)
    idle_min = int(act.get("idle_min") or 20)
    if not contact:
        return "converse me contact chahiye"
    agent.ensure_ready()
    r = agent.open_chat("whatsapp", contact)
    if r != "ok":
        return r
    agent.QUIET = True
    turns, reason = 0, "ruk gaya"
    try:
        base, pending, last_act = chat_text(), True, time.time()
        print(f"   {contact} se baat shuru (ruko bolke rok sakta hai, max {max_turns} replies)")
        while not agent.STOP and turns < max_turns:
            if "whatsapp" not in agent.active_title().lower():
                reason = "WhatsApp window se hat gaya, pause kiya"
                break
            cur = chat_text()
            if pending or changed(base, cur):
                stable = time.time()
                while time.time() - stable < 3.5 and not agent.STOP:      # wo abhi type kar raha ho to ruko
                    time.sleep(1.0)
                    c2 = chat_text()
                    if changed(cur, c2):
                        cur, stable = c2, time.time()
                pending = False
                j = step(contact, goal)
                if j.get("is_group"):
                    reason = "ye group chat hai, nahi kiya"
                    break
                if j.get("last_from") == "me" or not j.get("needs_reply"):
                    base = chat_text()
                    continue
                if j.get("needs_owner") or not j.get("text") or re.search(OWNER_RULES, str(j.get("friend_said", ""))):
                    reason = f"tujhe dekhna hai: {j.get('why', 'sensitive baat')[:60]} (unhone: {str(j.get('friend_said', ''))[:60]})"
                    owner_alert(f"{contact} ki chat me ruk gaya. {reason}")
                    break
                if not send_reply(j["text"], contact):
                    reason = "tune roka"
                    break
                turns += 1
                last_act = time.time()
                base = chat_text()
                if j.get("end"):
                    reason = "baat khatam ho gayi"
                    break
            elif time.time() - last_act > idle_min * 60:
                reason = f"{idle_min} min se koi naya msg nahi"
                break
            time.sleep(2.5)
        else:
            reason = "tune roka" if agent.STOP else f"{max_turns} replies ki limit poori"
    finally:
        agent.QUIET = False
    agent.LAST_SUMMARY = f"{contact} se baat band: {reason}. {turns} replies bheje."
    print("[summary] " + agent.LAST_SUMMARY)
    return "ok"
