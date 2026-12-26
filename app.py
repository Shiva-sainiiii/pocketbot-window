"""
Momo v3
 * Live voice (voice.py) + floating orb overlay (overlay.py) - sabhi windows ke upar
 * Agent pehle poora plan ek call me banata hai, phir chalata hai (agent.py)
Run:  python app.py      (voice on/off: Ctrl+Alt+J ya orb pe click)
"""
import os, re, sys, io, json, time, queue, threading, subprocess, webbrowser
from flask import Flask, request, jsonify
import agent  # same folder wali agent.py
import voice
import leads

PORT = 5055
app = Flask(__name__)


@app.before_request
def only_local():
    # koi website browser se is local server ko command na bhej sake
    from flask import request, abort
    ok = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
    origin = request.headers.get("Origin")
    if request.host not in ok or (origin and origin.split("://")[-1] not in ok):
        abort(403)

S = {"logs": [], "running": False, "prompt": None, "plan": []}
answers = queue.Queue()
YES = re.compile(r"\b(haan|han|haa|ha|hanji|yes|yeah|yep|sure|allow|ok|okay|kar do|kardo|karo|theek|thik|sahi|chalao|chala do|bhejo|bhej do|send|ji)\b|हाँ|हां|हा|ठीक|कर दो|करदो|करो|चलाओ|चला दो|भेजो|भेज दो|जी", re.I)
ALWAYS = re.compile(r"\b(hamesha|hamesa|always|har baar|every time)\b|हमेशा|हर बार", re.I)
NO = re.compile(r"\b(nahi|nahin|nhi|no|na|mat|ruk|ruko|stop|cancel|reject|band)\b|नहीं|नही|मत|ना\b|रुक|बंद", re.I)


def hook(s):
    """agent ke print() se overlay/voice update"""
    if s.startswith("[GO]"):
        if getattr(agent, "QUIET", False):
            V.set_text(s[4:].strip())              # lagataar kaam me har message pe bolna nahi (ruko sunai de)
        else:
            V.say(s[4:].strip() + ". Rokna ho to ruko bolo.")
    elif s.startswith("[OWNER]"):
        V.say(s[7:].strip()[:200])
    elif s.startswith("[RISKY]"):
        note = getattr(agent, "LAST_RISK", "")
        V.say((note + ". Chalaun?") if note else "Ye risky hai. Chalaun?")
    elif s.startswith("->"):
        V.set_text(s[2:].strip())
    elif s.startswith("DONE:"):
        V.say(s[5:].strip() or "ho gaya")
    elif s.startswith("STOPPED"):
        V.say("Ruk gaya")
    elif s.startswith("[") and "]" in s:
        V.set_text(s.split("]", 1)[1].strip()[:90])


def marker(s):
    """planner ke '@@PLAN' / '@@STEP i status' lines -> checklist"""
    try:
        if s.startswith("@@PLAN "):
            S["plan"] = [{"t": x, "st": "todo"} for x in json.loads(s[7:])]
        elif s.startswith("@@STEP "):
            _, i, st = s.split()
            S["plan"][int(i)]["st"] = st
    except Exception:
        pass


class Writer(io.TextIOBase):
    """agent.py ke print() ko UI log me bhejta hai"""
    def write(self, t):
        s = t.strip()
        if s.startswith("@@"):
            marker(s)
            return len(t)
        if s:
            S["logs"].append(t.rstrip())
            try:
                hook(s)
            except Exception:
                pass
        return len(t)


def ui_input(prompt=""):
    """agent.py ka input() (risky confirm / ask_user) UI ya voice se jawab lega"""
    S["prompt"] = prompt.strip()
    if V.live and "Allow?" not in prompt:
        V.say(prompt.replace("Agent puchta hai:", "").replace("\n>", "").strip())
    V.short_mode = "Allow?" in prompt
    try:
        ans = answers.get()
    finally:
        V.short_mode = False
        S["prompt"] = None
    return ans


agent.input = ui_input  # module-level input() ko override
import planner
planner.input = ui_input


def worker(task):
    S["running"] = True
    agent.STOP = False
    V.set_text(task)
    old, sys.stdout = sys.stdout, Writer()
    try:
        agent.run(task)
    except SystemExit as e:
        print(e)
    except Exception as e:
        print("ERROR:", e)
    finally:
        sys.stdout = old
        S["running"] = False
        agent.history_add(task, list(S["logs"]))
        V.touch()


REMEMBER = re.compile(r"^\s*(yaad rakh(?:na)?|yaad rakho|remember(?: that)?|याद रख(?:ना)?|याद रखो)[\s:,\-]*", re.I)


def launch(task):
    import pet
    handled, task = pet.routine(task)
    if handled:
        V.say("Theek hai, routine yaad rakh li")
        return True
    if S["running"] or leads.busy():
        return False
    m = REMEMBER.match(task)
    if m and task[m.end():].strip():          # "yaad rakh Rajesh mera cousin hai" -> memory.json, model call nahi
        note = agent.remember(task[m.end():])
        S["logs"].clear()
        S["logs"] += ["> " + task, "DONE: yaad kar liya: " + note]
        V.say("Yaad kar liya")
        return True
    S["logs"].clear()
    S["plan"] = []
    S["logs"].append("> " + task)
    threading.Thread(target=worker, args=(task,), daemon=True).start()
    return True


def stop_agent():
    agent.STOP = True
    if S["prompt"]:
        answers.put("n")


def on_voice_text(t):
    if S["prompt"]:                                  # risky confirm / sawaal ka jawab
        if "Allow?" in S["prompt"]:
            y, n = bool(YES.search(t)), bool(NO.search(t))
            if ALWAYS.search(t) and not n:
                answers.put("a")
            elif y and not n:
                answers.put("y")
            elif n and not y:
                answers.put("n")
            else:                                   # samajh nahi aaya: reject mat karo, dobara pucho
                V.say("Samajh nahi aaya. Haan ya na bolo.")
        else:
            answers.put(t)
    elif S["running"]:
        if voice.STOP_RE.search(t):
            stop_agent()
    else:
        launch(t)


class BarApi:
    """floating command bar (overlay.py) ke liye"""
    def submit(self, text):
        if S["prompt"]:
            answers.put(text)
            return "jawab bhej diya"
        if S["running"] or leads.busy():
            return "agent abhi busy hai (Stop se rok sakte ho)"
        return "chalu kar diya" if launch(text) else "nahi chala"

    def answer(self, a):
        answers.put(a)

    def stop(self):
        stop_agent()

    def state(self):
        return {"running": S["running"] or leads.busy(), "plan": list(S["plan"]), "prompt": S["prompt"],
                "risk": getattr(agent, "LAST_RISK", ""), "last": (S["logs"][-1] if S["logs"] else "")}


V = voice.Voice(on_text=on_voice_text, running_fn=lambda: S["running"], stt_fn=agent.transcribe_audio)


@app.get("/")
def home():
    return HTML


@app.post("/voice/toggle")
def voice_toggle():
    V.toggle()
    return jsonify(live=V.live, err=V.err)


@app.post("/voice/tts")
def voice_tts():
    V.tts_on = bool(request.json.get("on"))
    return jsonify(ok=True)


@app.post("/voice/lang")
def voice_lang():
    l = request.json.get("lang", "auto")
    V.lang = l if l == "auto" else l[:2]
    return jsonify(ok=True)


def _busy():
    return S["running"]


@app.get("/leads/state")
def leads_state():
    return jsonify(leads.state())


@app.post("/leads/scan")
def leads_scan():
    return jsonify(ok=leads.start_job(leads.scan_and_draft, _busy))


@app.post("/leads/drafts")
def leads_drafts():
    return jsonify(ok=True, made=leads.refresh_drafts(5))


@app.post("/leads/autoscan")
def leads_autoscan():
    leads.kv_set("autoscan", "1" if request.json.get("on") else "0")
    return jsonify(ok=True)


@app.post("/leads/draft/<int:did>/<act>")
def leads_draft(did, act):
    with leads.db() as c:
        d = c.execute("SELECT key FROM drafts WHERE id=?", (did,)).fetchone()
        if not d:
            return jsonify(ok=False)
        if act == "send":
            txt = (request.json or {}).get("text", "").strip()
            if txt:
                c.execute("UPDATE drafts SET text=? WHERE id=?", (txt, did))
            ok, why = leads.can_send()
            if not ok:
                return jsonify(ok=False, msg=why)
        elif act == "skip":
            c.execute("UPDATE drafts SET status='skipped' WHERE id=?", (did,))
        elif act == "lost":
            c.execute("UPDATE drafts SET status='skipped' WHERE id=?", (did,))
            c.execute("UPDATE leads SET status='lost' WHERE key=?", (d["key"],))
    if act == "send":
        return jsonify(ok=leads.start_job(lambda p: leads.send_draft(did, p), _busy))
    if act in ("skip", "lost"):
        leads.event(d["key"], act)
        if act == "skip":
            leads.kv_set("snooze:" + d["key"], time.time() + 6 * 3600)     # 6 ghante dobara draft nahi       # connection band hone ke baad (sqlite lock na ho)
        return jsonify(ok=True)
    return jsonify(ok=False)


@app.get("/history")
def history():
    return jsonify(rows=agent.history_recent(15))


@app.post("/cache/clear")
def cache_clear():
    agent.PLAN_CACHE.clear()
    agent.pc_save()
    return jsonify(ok=True)


@app.get("/usage")
def usage():
    return jsonify(rows=agent.usage_summary())


@app.post("/run")
def run_task():
    return jsonify(ok=launch(request.json["task"]))


@app.post("/stop")
def stop():
    stop_agent()
    return jsonify(ok=True)


@app.post("/answer")
def answer():
    answers.put(request.json["text"])
    return jsonify(ok=True)


@app.get("/events")
def events():
    since, n = int(request.args.get("since", 0)), len(S["logs"])
    reset = since > n
    return jsonify(logs=S["logs"] if reset else S["logs"][since:], n=n, reset=reset,
                   running=S["running"], prompt=S["prompt"], voice=V.mode(), err=V.err, risk=getattr(agent, "LAST_RISK", ""), plan=S["plan"])


HTML = r"""<!doctype html><meta charset=utf-8><title>Momo</title>
<meta name=viewport content="width=device-width,initial-scale=1">
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@500;700;800;900&display=swap" rel=stylesheet>
<style>
*{box-sizing:border-box}
:root{--o1:#ff9a2e;--o2:#f26a0f;--o3:#b93a08;--tag:#ffd83a;--ink:#1a1209}
body{margin:0;height:100vh;display:flex;flex-direction:column;color:#fff;font:14px/1.35 Inter,'Segoe UI',system-ui,sans-serif;
 background:radial-gradient(120% 60% at 90% 100%,rgba(255,214,120,.55),transparent 60%),linear-gradient(165deg,var(--o1) 0%,var(--o2) 45%,var(--o3) 100%)}
.tabs{display:flex;gap:6px;padding:0 16px 8px}.tabs button{background:rgba(255,255,255,.18);color:#fff;border-radius:999px;padding:6px 14px;font-weight:800;cursor:pointer}
.tabs button.on{background:#fff;color:var(--ink)}
.pane{flex:1;overflow:auto;padding:6px 14px;display:none;flex-direction:column;gap:10px}.pane::-webkit-scrollbar{width:0}
.card{background:#fff;color:var(--ink);border-radius:18px;padding:12px;box-shadow:0 6px 18px rgba(100,25,0,.22)}
.card h4{margin:0 0 2px;font-size:14px;font-weight:900}.card small{color:#7a6a58;font-weight:600;display:block}
.card textarea{width:100%;min-height:74px;margin:8px 0;border:2px solid #ffe2b8;border-radius:12px;padding:8px;font:600 13px Inter,system-ui;color:var(--ink);resize:vertical}
.card .row{display:flex;gap:6px;flex-wrap:wrap}.card .pill{padding:7px 14px;box-shadow:none;border:2px solid #eee}.card .pill.go{background:var(--ink);color:#fff;border-color:var(--ink)}
.mini{background:rgba(255,255,255,.17);border-radius:12px;padding:8px 11px;font-size:12px}.mini b{font-weight:800}
.stat{display:flex;gap:6px;flex-wrap:wrap;align-items:center}
header{padding:16px 16px 8px;display:flex;flex-wrap:wrap;gap:8px;align-items:center}
h1{margin:0;font-size:24px;font-weight:900;letter-spacing:-.5px;flex:1}
.tag{position:relative;background:var(--tag);color:var(--ink);font-weight:800;font-size:12px;padding:5px 12px 5px 22px;border-radius:10px 14px 14px 10px;white-space:nowrap}
.tag:before{content:"";position:absolute;left:8px;top:50%;width:6px;height:6px;margin-top:-3px;border-radius:50%;background:#f26a0f}
.bar{width:100%;display:flex;gap:8px;align-items:center}
select,input,button{font:inherit;border:0;outline:0}
select,.chk{background:rgba(255,255,255,.2);color:#fff;border-radius:999px;padding:7px 12px;font-weight:700;backdrop-filter:blur(6px)}
select option{color:#000}
.chk{display:flex;align-items:center;gap:6px;cursor:pointer}.chk input{accent-color:#ffd83a;margin:0}
.pill{background:#fff;color:var(--ink);font-weight:800;border-radius:999px;padding:8px 16px;cursor:pointer;box-shadow:0 4px 14px rgba(120,30,0,.25)}
.pill:disabled{opacity:.45;cursor:default}
.pill:active{transform:scale(.97)}
#hero{flex:1;display:flex;flex-direction:column;justify-content:center;padding:0 22px;gap:12px}
#hero h2{margin:0;font-size:46px;line-height:1.02;font-weight:900;letter-spacing:-1.5px;text-shadow:0 3px 18px rgba(120,30,0,.3)}
#plan{display:none;margin:4px 14px 0;background:#fff;color:var(--ink);border-radius:18px;padding:10px 14px;box-shadow:0 6px 18px rgba(100,25,0,.22)}
#plan .ps{display:flex;gap:8px;align-items:flex-start;padding:3px 0;font-weight:700;font-size:13px}
#plan .ic{width:18px;text-align:center;font-weight:900}.st-ok .ic{color:#16a34a}.st-fail .ic{color:#dc2626}.st-run .ic{color:#f26a0f;animation:p 1s infinite}.st-todo,.st-skip{color:#9a8a78}
.chips{display:flex;flex-wrap:wrap;gap:6px}.chips button{background:rgba(255,255,255,.2);color:#fff;border-radius:999px;padding:7px 13px;font-weight:800;cursor:pointer;backdrop-filter:blur(6px)}
#hero p{margin:0;font-weight:500;color:rgba(255,255,255,.9);max-width:280px}
#hero .tag{align-self:flex-start;font-size:15px;padding:8px 16px 8px 26px;transform:rotate(-2deg)}
#log{flex:1;overflow:auto;padding:8px 14px;display:none;flex-direction:column;gap:8px}
#log::-webkit-scrollbar{width:0}
.m{background:rgba(255,255,255,.17);border:1px solid rgba(255,255,255,.22);backdrop-filter:blur(8px);border-radius:16px;padding:9px 13px;font-size:13px;white-space:pre-wrap;word-break:break-word}
.me{background:var(--tag);color:var(--ink);font-weight:800;border:0;border-radius:16px 16px 4px 16px;align-self:flex-end;max-width:88%}
.ok{background:#fff;color:var(--ink);font-weight:700;border:0;border-radius:16px 16px 16px 4px}
.ok:before{content:"\2713  ";color:#16a34a;font-weight:900}
.warn{background:#fff3c4;color:#6b3a00;border:0;font-weight:700}
.act{background:rgba(60,15,0,.28);border:0;color:#ffe9c7;font:600 12px ui-monospace,Consolas,monospace;padding:5px 11px;border-radius:999px;align-self:flex-start}
#ask{display:none;margin:6px 14px;padding:14px;background:var(--tag);color:var(--ink);border-radius:20px;box-shadow:0 10px 30px rgba(100,25,0,.35);font-weight:800}
#ask button{margin-top:10px;margin-right:6px}
#ask .go{background:var(--ink);color:#fff}
#ask input{width:100%;margin-top:8px;border-radius:999px;padding:9px 14px;background:#fff;color:var(--ink)}
#us{padding:2px 18px 6px;font-size:11px;color:rgba(255,255,255,.75);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
footer{padding:6px 12px 14px;display:flex;gap:8px;align-items:center}
footer input{flex:1;min-width:0;background:#fff;color:var(--ink);border-radius:999px;padding:12px 16px;font-weight:600;box-shadow:0 4px 14px rgba(120,30,0,.25)}
footer input::placeholder{color:#9a8a78;font-weight:500}
#mic{width:44px;height:44px;border-radius:50%;padding:0;font-size:19px;background:#fff;color:var(--o2);cursor:pointer;box-shadow:0 4px 14px rgba(120,30,0,.25)}
#mic.on{background:var(--ink);color:var(--tag);animation:p 1.1s infinite}@keyframes p{50%{box-shadow:0 0 0 9px rgba(255,255,255,.28)}}
</style>
<header><h1>Momo</h1><span class=tag id=chip>Mic OFF</span>
<div class=bar>
<label class=chk title="Bol ke jawab"><input type=checkbox id=tts checked onchange="post('/voice/tts',{on:this.checked})">&#128266; Awaaz</label>
<select id=lang onchange="post('/voice/lang',{lang:this.value})"><option value=auto>Auto (Hinglish)</option><option value=hi>Hindi</option><option value=en>English</option></select>
<span style="flex:1"></span>
<button class=pill id=stop onclick="post('/stop')" disabled>Stop</button></div></header>
<div class=tabs><button id=t_agent class=on onclick="tab('agent')">Agent</button><button id=t_leads onclick="tab('leads')">Leads</button><button id=t_hist onclick="tab('hist')">History</button></div>
<div class=pane id=p_leads>
<div class=stat><button class=pill onclick=lscan()>Scan now</button><label class=chk><input type=checkbox id=auto onchange="post('/leads/autoscan',{on:this.checked})">Auto-scan</label><button class=pill onclick="post('/leads/drafts').then(lstate)">Draft banao</button></div>
<div class=mini id=lstat>...</div><div id=ldr style="display:flex;flex-direction:column;gap:10px"></div><div id=lall style="display:flex;flex-direction:column;gap:6px"></div></div>
<div class=pane id=p_hist></div>
<div id=hero><span class=tag>Ctrl + Alt + J</span><h2>Bolo.<br>Kaam<br>ho jayega.</h2>
<p>YouTube, WhatsApp, Chrome profiles, files aur bahut kuch &mdash; bas bolo ya likho.</p>
<div class=chips><button onclick="start('unread msgs ke reply karo')">Unread ke reply</button><button onclick="$('task').value='Rajesh se mere behalf par baat karo';$('task').focus()">Dost se baat</button><button onclick="$('task').value='leads folder kholo';$('task').focus()">Folder kholo</button></div></div>
<div id=plan></div>
<div id=log></div>
<div id=ask><div id=q></div>
<div id=yn><button class="pill go" onclick="ans('y')">Haan &rarr;</button><button class=pill onclick="ans('a')">Hamesha</button><button class=pill onclick="ans('n')">Na</button></div>
<div id=tx style="display:none"><input id=a placeholder="Jawab likho..." onkeydown="if(event.key=='Enter')ans($('a').value)"><button class="pill go" onclick="ans($('a').value)">Send &rarr;</button></div></div>
<div id=us></div>
<footer><button id=mic onclick=mic() title="Live voice (Ctrl+Alt+J)">&#127908;</button>
<input id=task placeholder="Task bolo ya likho..." onkeydown="if(event.key=='Enter')start()">
<button class=pill onclick=start()>Go &rarr;</button></footer>
<script>
const $=id=>document.getElementById(id);let since=0,pending=null,busy=false,lastErr='';
const CH={idle:'Mic OFF',live:'Sun raha hoon',hearing:'Sun raha...',thinking:'Soch raha...',acting:'Kaam chal raha',speaking:'Bol raha'};
function tab(t){['agent','leads','hist'].forEach(x=>$('t_'+x).classList.toggle('on',x==t));
 const ag=t=='agent';$('p_leads').style.display=t=='leads'?'flex':'none';$('p_hist').style.display=t=='hist'?'flex':'none';
 ['hero','log','ask','us','plan'].forEach(i=>{if(!ag)$(i).dataset.d=$(i).style.display;$(i).style.visibility=ag?'':'hidden';$(i).style.position=ag?'':'absolute';$(i).style.height=ag?'':'0';$(i).style.overflow=ag?'':'hidden'});
 document.querySelector('footer').style.display=ag?'flex':'none';if(t=='leads')lstate();if(t=='hist')hist()}
function esc(s){const d=document.createElement('div');d.textContent=s==null?'':String(s);return d.innerHTML}
async function lscan(){const r=await post('/leads/scan');if(!r.ok)alert('Agent abhi busy hai');lstate()}
async function lstate(){try{const r=await(await fetch('/leads/state')).json();$('auto').checked=r.autoscan;
 $('lstat').innerHTML='<b>'+(r.job.running?'\u23F3 ':'')+esc(r.job.msg||'ready')+'</b><br>Aaj bheja '+r.sent_today+'/'+r.cap+' \u00b7 '+(r.in_hours?'working hours':'hours ke bahar')+' \u00b7 last scan '+r.last_scan+(r.auto_send?' \u00b7 AUTO-SEND ON':'');
 $('ldr').innerHTML=r.drafts.map(d=>'<div class=card><h4>'+esc(d.name)+'</h4><small>'+(d.kind=='reply'?'Reply due':'Follow-up #'+d.n)+' \u00b7 last: '+(d.last_dir=='lead'?'lead':'main')+' '+d.age+' pehle'+(d.needs_owner?' \u00b7 \u26A0 tujhe dekhna hai':'')+'</small><small>'+esc(d.summary)+'</small><textarea id=dt'+d.id+'>'+esc(d.text)+'</textarea><small>'+esc(d.note)+'</small><div class=row><button class="pill go" onclick="dsend('+d.id+')">Send &rarr;</button><button class=pill onclick="dact('+d.id+',\'skip\')">Skip</button><button class=pill onclick="dact('+d.id+',\'lost\')">Lost</button></div></div>').join('')||'<div class=mini>Koi draft pending nahi.</div>';
 $('lall').innerHTML=r.leads.map(l=>'<div class=mini><b>'+esc(l.name)+'</b> \u00b7 '+esc(l.stage)+' \u00b7 '+l.status+' \u00b7 '+l.dir+' '+l.age+' \u00b7 next: '+esc(l.next)+'<br>'+esc(l.summary)+'</div>').join('')}catch(e){}}
async function dsend(id){const r=await post('/leads/draft/'+id+'/send',{text:$('dt'+id).value});if(!r.ok)alert(r.msg||'Agent busy hai');lstate()}
async function dact(id,a){await post('/leads/draft/'+id+'/'+a);lstate()}
async function hist(){const r=await(await fetch('/history')).json();
 $('p_hist').innerHTML=r.rows.map(x=>'<div class=card><h4>'+esc(x.task)+'</h4><small>'+new Date(x.ts*1000).toLocaleString()+'</small><small style="white-space:pre-wrap">'+esc(x.logs.filter(l=>l.startsWith('DONE')||l.startsWith('STOPPED')||l.startsWith('ERROR')).join('\n')||'(result nahi)')+'</small></div>').join('')||'<div class=mini>Abhi koi history nahi.</div>'}
setInterval(()=>{if($('p_leads').style.display=='flex')lstate()},3000);
const IC={todo:'\u25CB',run:'\u25B6',ok:'\u2713',fail:'\u2717',skip:'\u2013'};
function renderPlan(p){const el=$('plan');if(!p||!p.length){el.style.display='none';el.innerHTML='';return}
 el.innerHTML='<div style="font-weight:900;margin-bottom:4px">Plan</div>'+p.map((x,i)=>'<div class="ps st-'+x.st+'"><span class=ic>'+IC[x.st]+'</span><span>'+(i+1)+'. '+esc(x.t)+'</span></div>').join('');
 el.style.display=document.querySelector('.tabs .on').id=='t_agent'?'block':'none';view()}
function view(){const n=$('log').children.length+($('plan').children.length?1:0);$('log').style.display=n?'flex':'none';$('hero').style.display=n?'none':'flex'}
function add(t,c){const d=document.createElement('div');
 d.className='m '+(c||(t.startsWith('DONE')?'ok':t.includes('RISKY')?'warn':t.startsWith('->')?'act':t.startsWith('> ')?'me':''));
 d.textContent=t.startsWith('->')?t.slice(2).trim():t.startsWith('> ')?t.slice(2):t.startsWith('DONE:')?t.slice(5).trim():t.replace(/^ +/,'');
 $('log').appendChild(d);view();$('log').scrollTop=1e9}
async function post(u,b){return (await fetch(u,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b||{})})).json()}
async function start(t){t=(typeof t=='string'?t:$('task').value).trim();if(!t)return;$('task').value='';await post('/run',{task:t})}
function ans(t){post('/answer',{text:t});pending=null;$('ask').style.display='none';$('a').value=''}
async function mic(){const r=await post('/voice/toggle');if(r.err)add(r.err,'warn')}
async function poll(){if(busy)return;busy=true;try{const r=await(await fetch('/events?since='+since)).json();
 if(r.reset)$('log').innerHTML='';r.logs.forEach(l=>add(l));since=r.n;renderPlan(r.plan);view();
 $('stop').disabled=!r.running;pending=r.prompt;$('ask').style.display=r.prompt?'block':'none';
 $('mic').classList.toggle('on',r.voice!=='idle');$('chip').textContent=CH[r.voice]||r.voice;
 if(r.err&&r.err!==lastErr){lastErr=r.err;add('Voice: '+r.err,'warn')}
 if(r.prompt){$('q').textContent=r.prompt.includes('Allow?')?((r.risk||'Risky action hai')+' \u2014 chalaun?'):r.prompt;const yn=r.prompt.includes('Allow?');$('yn').style.display=yn?'block':'none';$('tx').style.display=yn?'none':'block'}
 }catch(e){}busy=false}
async function usage(){try{const r=await(await fetch('/usage')).json();
 $('us').textContent=r.rows.filter(x=>x.used>0||x.tier=='main').map(x=>x.model+' '+x.used+'/'+x.cap).join('  \u00b7  ')}catch(e){}}
setInterval(poll,300);setInterval(usage,4000);usage();view();
</script>"""


if __name__ == "__main__":
    url = f"http://127.0.0.1:{PORT}"

    def open_ui():
        time.sleep(1.2)
        try:
            sw, sh = agent.pyautogui.size()   # UI ko screen ke right side me chhota rakho
            subprocess.Popen(["cmd", "/c", "start", "", "chrome", f"--app={url}",
                              f"--window-size=380,{sh - 80}", f"--window-position={sw - 380},0"])
        except Exception:
            webbrowser.open(url)

    threading.Thread(target=lambda: app.run(port=PORT, threaded=True, use_reloader=False), daemon=True).start()
    threading.Thread(target=open_ui, daemon=True).start()
    threading.Thread(target=leads.autopilot, args=(_busy,), daemon=True).start()
    try:
        from overlay import Overlay
        Overlay(V, BarApi()).run()          # tkinter main thread me chalta hai
    except KeyboardInterrupt:
        pass
    except Exception as e:
        print("Overlay nahi chala:", e)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
