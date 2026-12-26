"""
Bade tasks: ek lamba vakya -> steps ki list -> ek-ek step chalao, har step verify, atakne par ruk ke batao (loop nahi).

  rules (skills.decompose)  ->  steps bina model ke       (jaise: whatsapp kholo, msg bhejo, band karo, wps kholo, naya doc)
  nahi to model (run_llm)   ->  steps JSON me: 'action' (pakka kaam) ya 'gui' (screen dekh ke kaam)
  gui step = gui_goal(): chhota loop (max 14 steps) + wahi action 3 baar = alag tareeka, 5 baar = ruk jao + done pe screenshot verify
UI ko progress ke liye '@@PLAN' / '@@STEP i run|ok|fail|skip' lines jaati hain (app.py unhe checklist banata hai).
"""
import os, re, json, time
import agent

HINTS_FILE = agent.BASE / "app_hints.json"
GOAL_STEPS = int(os.getenv("AGENT_GOAL_STEPS", "14"))
NO_FALLBACK = {"send_message", "close_app", "new_doc", "open_path"}     # inme fail ho to screen pe bhatakne ki jagah ruk ke batao
ALLOWED = {"open_app", "close_app", "open_url", "open_chrome", "send_message", "new_doc", "open_path", "wait"}


def hints_for(text):
    d = agent._jload(HINTS_FILE, {})
    low = text.lower()
    out = [f"{k.upper()} hint: {v}" for k, v in d.items() if k.lower() in low]
    return ("\n".join(out) + "\n") if out else ""


def show_plan(titles):
    print(f"Plan ({len(titles)} steps):")
    for i, t in enumerate(titles, 1):
        print(f"  {i}. {t}")
    print("@@PLAN " + json.dumps(titles, ensure_ascii=False))


def mark(i, st):
    print(f"@@STEP {i} {st}")


# ---------------- model se steps banana ----------------
CATALOG = """Step ke 2 type hain:
1. "action": pakka kaam, 'do' me ek JSON action (preferred). Allowed:
   {"action":"open_app","name":"whatsapp|chrome|wps|word|excel|notepad|calc|spotify|settings|explorer|camera"}
   {"action":"close_app","name":"whatsapp"}
   {"action":"open_url","url":"https://...","profile":"(optional chrome profile)"}
   {"action":"open_chrome","profile":"..."}
   {"action":"send_message","app":"whatsapp","contact":"Rajesh","text":"hello"}   (WhatsApp khud khulta hai, search+chat+send sab karta hai)
   {"action":"new_doc","app":"wps|word|auto","title":"Resume","text":"(optional body)"}   (naya Word doc banake khol deta hai)
   {"action":"open_path","folder":"naam","sub":"(andar ka folder)","file":"naam"}
   {"action":"wait","seconds":2}
2. "gui": jo upar nahi aata (kisi app ke andar click/type/padhna). goal = ek saaf chhota kaam, verify = screen pe kya dikhe to maano ho gaya."""

DECOMP_SYS = ("Tu ek Windows desktop agent ka planner hai. User ka lamba (Hinglish) task ordered steps me tod. Har step chhota aur ek hi kaam ka ho.\n"
              + CATALOG +
              "\nRules: max 10 steps. 'usme/wahan' ka matlab pichle step wala app. Pakka action mile to 'action' type hi use kar, 'gui' sirf jab zaroori ho. "
              "Message ka text user ke shabdon me, Roman letters me. title chhota aur saaf (Hinglish/English).\n"
              'Sirf JSON: {"steps":[{"title":"chhota Hinglish naam","type":"action|gui","do":{...},"goal":"...","verify":"..."}]}\n\n'
              'Example task: "whatsapp kholke rajesh ko hello bhej, phir chrome me gmail khol aur last mail ka subject padh"\n'
              '{"steps":[{"title":"Rajesh ko hello bhejna","type":"action","do":{"action":"send_message","app":"whatsapp","contact":"Rajesh","text":"hello"}},'
              '{"title":"Chrome me Gmail kholna","type":"action","do":{"action":"open_url","url":"https://mail.google.com"}},'
              '{"title":"Last mail ka subject padhna","type":"gui","goal":"Inbox me sabse upar wali mail ka subject padh ke bata","verify":"inbox khula hai"}]}')


def llm_decompose(task):
    j = agent.ask_json(f"{agent.profiles_line()}{agent.memory_line()}Task: {task}", None, DECOMP_SYS)
    steps = []
    for s in (j.get("steps") or [])[:10]:
        title = str(s.get("title") or "step")[:70]
        do = s.get("do") if isinstance(s.get("do"), dict) else None
        if s.get("type") == "action" and do and do.get("action") in ALLOWED:
            if do["action"] == "wait":
                do = {"action": "wait", "seconds": float(do.get("seconds", 2))}
            steps.append({"title": title, "sk": {"name": do["action"], "acts": [do], "done": title}, "goal": title, "verify": ""})
        else:
            goal = str(s.get("goal") or title)
            steps.append({"title": title, "sk": None, "goal": goal, "verify": str(s.get("verify") or "")})
    if not steps:
        raise ValueError("model ne steps nahi diye")
    return steps


def run_llm(task):
    try:
        agent.ensure_ready()
        steps = llm_decompose(task)
    except Exception as e:
        print("[planner] steps nahi bane:", str(e)[:100], "-> poora task ek goal ki tarah")
        steps = [{"title": task[:60], "sk": None, "goal": task, "verify": ""}]
    return run_steps(task, steps)


# ---------------- steps chalana ----------------
def run_steps(task, steps):
    A = agent
    steps = [s if "goal" in s else {"title": s["title"], "sk": s["sk"], "goal": s.get("cmd", s["title"]), "verify": ""} for s in steps]
    n = len(steps)
    show_plan([s["title"] for s in steps])
    ctx = []
    for i, st in enumerate(steps):
        if A.STOP:
            _abort(i, n, "user ne roka")
            return
        mark(i, "run")
        print(f"[{i + 1}/{n}] {st['title']}")
        A.LAST_SUMMARY, A.LAST_FAIL = "", ""
        try:
            ok, msg = exec_step(task, st, ctx)
        except Exception as e:
            if type(e).__name__ == "FailSafeException":
                raise
            ok, msg = False, "error: " + str(e)[:100]
        if ok:
            mark(i, "ok")
            ctx.append(f"{i + 1}. {st['title']} -> ho gaya")
            time.sleep(0.6)
            continue
        mark(i, "fail")
        _abort(i, n, msg or "step nahi hua", failed=st["title"] if ok is False else None)
        return
    print(f"DONE: saare {n} steps ho gaye" + (f". {A.LAST_SUMMARY}" if A.LAST_SUMMARY else ""))


def _abort(i, n, why, failed=None):
    for j in range(i + 1, n):
        mark(j, "skip")
    if failed:
        print(f"STOPPED: step {i + 1} ('{failed}') nahi ho paya: {why}. Baaki {n - i - 1} steps nahi chale.")
    else:
        print(f"STOPPED: {why}. Baaki {n - i - 1} steps nahi chale.")


def exec_step(task, st, ctx):
    A = agent
    sk = st.get("sk")
    if not sk:
        return gui_goal(task, st["goal"], ctx, st.get("verify", ""))
    for a in sk["acts"]:
        if a.get("action") == "wait":
            time.sleep(float(a.get("seconds", 2)))
            return True, ""
    r = A.run_skill(sk)
    if r is None:
        return None, "tune roka ya reject kiya"
    if r and sk.get("rest"):
        return gui_goal(task, sk["rest"], ctx, st.get("verify", ""))
    if r:
        return True, ""
    why = A.LAST_FAIL or "action nahi chala"
    if any(a.get("action") in NO_FALLBACK for a in sk["acts"]):
        return False, why
    print("   skill nahi chala, screen dekh ke try karta hoon")
    return gui_goal(task, st["goal"] or st["title"], ctx, st.get("verify", ""))


# ---------------- GUI sub-goal (loop-proof) ----------------
def verify_goal(goal, verify):
    A = agent
    try:
        part, _, _ = A.vision_observation(A.grab_screen())
        j = A.ask_json(f"Sub-goal: {goal}\nPoora hone ka saboot: {verify or 'goal poora hua dikh raha ho'}\n"
                       'Screenshot dekh ke strict ho ke batao: kya ye sub-goal sach me poora ho gaya? Sirf JSON: {"ok":true,"why":"1 line"}',
                       part, "Tu strict verifier hai. Shak ho to ok=false.")
        return bool(j.get("ok")), str(j.get("why", ""))[:100]
    except Exception:
        return True, ""          # verifier hi fail ho to kaam rokna theek nahi


def gui_goal(task, goal, ctx, verify="", max_steps=None):
    A = agent
    max_steps = max_steps or GOAL_STEPS
    history, recent = [], []
    stuck, prev, last_acted, vf, vision_left, use_vision = 0, None, False, 0, 1, False
    hint = hints_for(goal + " " + task)
    for step in range(1, max_steps + 1):
        if A.STOP:
            return None, "user ne roka"
        img = A.grab_screen()
        cur = A.sig(img)
        if prev is not None and last_acted:
            if A.same_screen(prev, cur):
                stuck += 1
                history.append(f"step {step - 1}: screen me koi badlav nahi aaya, action kaam nahi kiya. Alag tareeka try kar.")
            else:
                stuck = 0
        prev = cur
        if stuck >= 4:
            return False, "screen badal hi nahi rahi (kaam atak gaya)"
        if use_vision:
            vision_left, use_vision = 3, False
        escalate = stuck >= 2 or vf >= 1
        if escalate and vision_left < 2:
            vision_left = 2
        if vision_left > 0:
            vision_left -= 1
            image_part, scale, obs = A.vision_observation(img)
            mode = "VISION"
        else:
            image_part, scale, obs = None, 1.0, A.observe(img)
            mode = "OCR"
        obs = f"Active window title: {A.active_title()}\n" + obs
        prompt = (f"POORA TASK (sirf context): {task}\n\nAB SIRF YE EK SUB-GOAL KAR: {goal}\n"
                  + (f"Ye pehle ho chuka hai: {'; '.join(ctx[-6:])}\n" if ctx else "")
                  + (f"Poora hone ka saboot: {verify}\n" if verify else "")
                  + hint
                  + "Sub-goal ke aage ka kaam mat kar; poora hote hi done bol. Wahi cheez baar-baar try mat kar, fail ho to alag tareeka.\n"
                  + f"{A.profiles_line()}{A.memory_line()}\nStep {step}/{max_steps}\nPichle steps:\n{chr(10).join(history[-8:]) or '(none)'}\n\n"
                  f"Current observation:\n{obs}\n\nAb agle step ke actions do (har line me ek JSON).")
        count, nonwait = 0, 0
        try:
            for x in A.flatten(A.stream_actions(prompt, image_part, escalate)):
                if A.STOP:
                    return None, "user ne roka"
                a = x.get("action")
                if x.get("thought"):
                    print(f"   [{step}/{mode}/{A.LAST_MODEL}] {str(x['thought']).strip()}")
                if not a:
                    continue
                if a == "done":
                    if nonwait:
                        history.append(f"step {step}: done abhi nahi, pehle screen pe result verify kar")
                        break
                    ok, why = verify_goal(goal, verify)
                    if ok:
                        return True, str(x.get("summary", ""))
                    vf += 1
                    history.append(f"step {step}: done bola par verify fail: {why}. Kaam abhi poora nahi hua, aage badho.")
                    if vf >= 3:
                        return False, f"verify nahi hua: {why}"
                    break
                if a == "need_vision":
                    if mode == "OCR":
                        use_vision = True
                    break
                if a == "ask_user":
                    ans = input(f"Agent puchta hai: {x.get('question')}\n> ")
                    history.append(f"step {step}: user ne bola: {ans}")
                    break
                print(A.brief(x))
                result = A.execute(x, scale, img)
                history.append(f"step {step}: {json.dumps(x, ensure_ascii=False)} -> {result}")
                if result.startswith("user ne"):
                    return None, "tune risky action reject kiya"
                if result != "ok":
                    print(f"     ({result})")
                key = f"{a}|{x.get('text') or ''}|{round(float(x.get('x', 0) or 0) / 40)}|{round(float(x.get('y', 0) or 0) / 40)}"
                recent.append(key)
                if a != "wait" and recent[-8:].count(key) >= 3:
                    history.append(f"step {step}: WARNING: '{a}' baar-baar ho raha hai par kaam nahi aa raha. Bilkul alag tareeka try kar.")
                    stuck = max(stuck, 2)
                if a != "wait" and recent[-10:].count(key) >= 5:
                    return False, "wahi action baar-baar (loop) — ruk gaya"
                count += 1
                if a != "wait":
                    nonwait += 1
                if count >= A.MAX_ACTIONS or result != "ok":
                    break
                if a in ("click", "double_click", "right_click") and not x.get("chain"):
                    break
        except Exception as e:
            if type(e).__name__ == "FailSafeException":
                raise
            history.append(f"step {step}: model error, retry")
            if "available nahi" in str(e):
                return False, "koi model available nahi (quota)"
            A.nap(2)
            continue
        last_acted = nonwait > 0
    return False, f"{max_steps} steps me ho nahi paya"
