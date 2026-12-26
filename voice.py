"""
Live voice engine (offline STT + natural TTS)

 * Mic hamesha khula nahi rehta: hotkey (Ctrl+Alt+J) ya overlay pe click = LIVE session on.
   Live me tu jitni baar bole, har baar poori baat sunta hai (1.2s chup hone tak), phir command jaata hai.
 * "aur / phir / then" pe baat ruk jaye to agla hissa 5s tak wait karke jod deta hai.
 * Agent chal raha ho to sirf "ruko / stop" aur haan/na (risky confirm) sunta hai.
 * VOICE_WAKE=1 => hamesha sunega, "Jarvis ..." bolne pe hi kaam karega.
 * TTS: edge-tts (online, achhi Hindi/English awaaz), na chale to pyttsx3.
"""
import os, re, io, sys, time, queue, threading
from collections import deque
import numpy as np

SR = 16000
LANG = os.getenv("VOICE_LANG", "auto")          # hi / en / auto
STT_BACKEND = os.getenv("STT_BACKEND", "auto")   # auto = faster-whisper installed ho to wahi, warna Gemini | gemini | local
END_SIL = float(os.getenv("VOICE_END_SIL", "1.2"))
IDLE_OFF = float(os.getenv("VOICE_IDLE", "25"))
HINTS = {
    "hi": "नोटपैड खोलो, क्रोम खोलो, व्हाट्सएप खोलकर राजेश को मैसेज भेजो, गूगल पर सर्च करो, यूट्यूब खोलो।",
    "en": "Open Notepad, open Chrome, send a WhatsApp message to Rajesh, search on Google, open YouTube.",
}
JUNK = {"thank you", "thanks", "thanks for watching", "you", "bye", "धन्यवाद", "ok", "okay"}
WAKE_RE = re.compile("(" + "|".join(re.escape(w.strip()) for w in os.getenv(
    "WAKE_WORDS", "jarvis,jarvish,jarwis,जार्विस,जारविस,जार्विश,जर्विस,झार्विस").split(",")) + ")", re.I)
STOP_RE = re.compile(r"\b(ruko|ruk jao|ruk ja|rukko|stop|band kar|band karo|bas kar|cancel)\b|रुको|रुक जा|रुक जाओ|बंद कर|स्टॉप|बस कर", re.I)
CONJ = re.compile(r"(?:\b(?:aur|phir|fir|then|and|uske baad|uske bad)\b|और|फिर|उसके बाद)[\s,.\u0964]*$", re.I)


def _to_wav(audio):
    import wave
    peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
    if 0.003 < peak < 0.5:                       # dheemi mic awaaz ko normalize (STT accuracy badhti hai)
        audio = audio * min(8.0, 0.8 / peak)
    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2").tobytes()
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm)
    return b.getvalue()


class Vad:
    """energy VAD: bolna shuru -> end_sil tak chup = ek poora utterance"""
    def __init__(self, end_sil=END_SIL, min_speech=0.35, max_len=40.0):
        self.end_sil, self.min_speech, self.max_len = end_sil, min_speech, max_len
        self.floor = 0.004
        self.reset()

    def reset(self):
        self.pre = deque(maxlen=10)
        self.seg, self.speaking, self.above = [], False, 0
        self.silence = self.dur = 0.0
        self.thr = 0.02

    def feed(self, f):
        rms = float(np.sqrt(np.mean(f * f)) + 1e-9)
        n = len(f) / SR
        if not self.speaking:
            self.pre.append(f)
            thr = max(0.012, self.floor * 3.0)
            if rms > thr:
                self.above += 1
            else:
                self.above = 0
                self.floor = self.floor * 0.95 + rms * 0.05
            if self.above >= 3:
                self.speaking, self.seg, self.silence, self.dur, self.thr = True, list(self.pre), 0.0, 0.0, thr
            return None
        self.seg.append(f)
        self.dur += n
        self.silence = 0.0 if rms > self.thr * 0.7 else self.silence + n
        if self.silence >= self.end_sil or self.dur >= self.max_len:
            audio = np.concatenate(self.seg)
            speech = len(audio) / SR - self.silence
            floor = self.floor
            self.reset()
            self.floor = floor
            return audio if speech >= self.min_speech else None
        return None


def _edge(text, voice):
    import asyncio, edge_tts

    async def go():
        data = b""
        async for ch in edge_tts.Communicate(text, voice).stream():
            if ch["type"] == "audio":
                data += ch["data"]
        return data
    return asyncio.run(go())


def _decode(data):
    import av
    c = av.open(io.BytesIO(data))
    rs = av.AudioResampler(format="s16", layout="mono", rate=24000)
    out = []
    for fr in c.decode(audio=0):
        r = rs.resample(fr)
        for f in (r if isinstance(r, list) else [r]):
            if f is not None:
                out.append(f.to_ndarray().reshape(-1))
    return np.concatenate(out), 24000


class Voice:
    def __init__(self, on_text, running_fn=lambda: False, stt_fn=None):
        self.on_text, self.running_fn, self.stt_fn = on_text, running_fn, stt_fn
        self.backend = "local"
        self.live = self.hearing = self.busy_stt = self.speaking = False
        self.tts_on = True
        self.lang = LANG
        self.level, self.text, self.text_t, self.err = 0.0, "", 0.0, ""
        self.wake = os.getenv("VOICE_WAKE", "0") == "1"
        self.model, self.stream, self.in_sr = None, None, SR
        self.q, self.jobs = queue.Queue(maxsize=600), queue.Queue()
        self.mute_until = self.convo_until = 0.0
        self.last_act = time.time()
        self.pending, self._timer = "", None
        self.short_mode = False      # haan/na ka intezaar: chhote shabd bhi sunna
        self.tts_lock = threading.Lock()
        threading.Thread(target=self._load_model, daemon=True).start()
        threading.Thread(target=self._stt_worker, daemon=True).start()
        threading.Thread(target=self._watchdog, daemon=True).start()
        self._start_hotkey()
        if self.wake:
            self.start_live()

    # ---------- state ----------
    def mode(self):
        if self.speaking:
            return "speaking"
        if self.running_fn():
            return "acting"
        if self.busy_stt:
            return "thinking"
        if self.hearing:
            return "hearing"
        return "live" if self.live else "idle"

    def set_text(self, t):
        self.text, self.text_t = t, time.time()

    def touch(self):
        self.last_act = time.time()

    # ---------- model / hotkey ----------
    def _load_model(self):
        if STT_BACKEND != "gemini":
            try:
                from faster_whisper import WhisperModel
                self.model = WhisperModel(os.getenv("STT_MODEL", "small"), device="cpu", compute_type="int8")
                self.backend = "local"
                return
            except Exception as e:
                if STT_BACKEND == "local" or not self.stt_fn:
                    self.err = "faster-whisper: " + str(e)[:100]
                    print("Voice model load nahi hua:", self.err, file=sys.stderr)
                    return
        self.backend, self.model = "gemini", True      # Gemini STT: kuch download/install nahi

    def _start_hotkey(self):
        try:
            from pynput import keyboard
            hk = os.getenv("VOICE_HOTKEY", "<ctrl>+<alt>+j")
            self._hk = keyboard.GlobalHotKeys({hk: self.toggle})
            self._hk.daemon = True
            self._hk.start()
        except Exception as e:
            print("Hotkey nahi chala (overlay pe click use kar):", str(e)[:80], file=sys.stderr)

    # ---------- mic ----------
    def toggle(self):
        self.stop_live() if self.live else self.start_live()

    def start_live(self):
        if self.live:
            return
        try:
            import sounddevice as sd
        except Exception:
            self.err = "pip install sounddevice"
            self.set_text("mic ke liye: pip install sounddevice")
            return
        try:
            try:
                self.in_sr = SR
                st = sd.InputStream(samplerate=SR, channels=1, dtype="float32", blocksize=512, callback=self._cb)
            except Exception:
                self.in_sr = int(sd.query_devices(kind="input")["default_samplerate"])
                st = sd.InputStream(samplerate=self.in_sr, channels=1, dtype="float32",
                                    blocksize=int(self.in_sr * 0.032), callback=self._cb)
            st.start()
        except Exception as e:
            self.err = "mic: " + str(e)[:80]
            self.set_text("mic nahi khula (Windows Privacy > Microphone allow kar)")
            return
        self.stream, self.live, self.err = st, True, ""
        self.touch()
        threading.Thread(target=self._vad_loop, daemon=True).start()

    def stop_live(self):
        self.live = False
        self.hearing = False
        st, self.stream = self.stream, None
        try:
            if st:
                st.stop()
                st.close()
        except Exception:
            pass

    def _cb(self, indata, frames, t, status):
        f = indata[:, 0].copy()
        if self.in_sr != SR:
            f = np.interp(np.linspace(0, len(f) - 1, int(len(f) * SR / self.in_sr)), np.arange(len(f)), f).astype("float32")
        self.level = min(1.0, float(np.sqrt(np.mean(f * f))) * 10)
        try:
            self.q.put_nowait(f)
        except queue.Full:
            pass

    def _vad_loop(self):
        vad = Vad()
        while self.live:
            try:
                f = self.q.get(timeout=0.3)
            except queue.Empty:
                continue
            if self.speaking or time.time() < self.mute_until:
                vad.reset()
                self.hearing = False
                continue
            vad.min_speech = 0.12 if self.short_mode else 0.35
            audio = vad.feed(f)
            self.hearing = vad.speaking
            if vad.speaking:
                self.last_act = time.time()
            if audio is not None:
                self.jobs.put(audio)

    def _watchdog(self):
        while True:
            time.sleep(1)
            if (self.live and not self.wake and not self.running_fn() and not self.hearing and not self.busy_stt
                    and not self.speaking and not self.pending and time.time() - self.last_act > IDLE_OFF):
                self.stop_live()

    # ---------- speech to text ----------
    def _stt_worker(self):
        while True:
            audio = self.jobs.get()
            t0 = time.time()
            while self.model is None and not self.err and time.time() - t0 < 180:
                self.set_text("voice model load ho raha hai (pehli baar download hota hai)...")
                time.sleep(1)
            if self.model is None:
                continue
            self.busy_stt = True
            try:
                text = self._transcribe(audio)
            except Exception as e:
                text = ""
                print("STT error:", str(e)[:100], file=sys.stderr)
                self.set_text("awaaz samajh nahi aayi: " + str(e)[:60])
            self.busy_stt = False
            if text:
                self._handle(text)

    def _transcribe(self, audio):
        if self.backend == "gemini":
            return self.stt_fn(_to_wav(audio), "auto" if self.lang == "auto" else self.lang[:2]).strip()
        lang = None if self.lang == "auto" else self.lang[:2]
        segs, _ = self.model.transcribe(audio, language=lang, beam_size=1, vad_filter=True,
                                        condition_on_previous_text=False,
                                        initial_prompt=HINTS.get(lang or "hi", HINTS["hi"]))
        return " ".join(s.text.strip() for s in segs if getattr(s, "no_speech_prob", 0) < 0.6).strip()

    def _handle(self, text):
        t = text.strip()
        if self._timer:
            self._timer.cancel()
            self._timer = None
        if self.pending:
            t, self.pending = (self.pending + " " + t).strip(), ""
        if len(t) < 2 or (t.lower().strip(" .!?।") in JUNK and not self.short_mode):
            return
        stopword = bool(self.running_fn() and STOP_RE.search(t))
        if self.wake and not stopword:
            m = WAKE_RE.search(t)
            if m:
                t = (t[:m.start()] + " " + t[m.end():]).strip(" ,.!?।")
                self.convo_until = time.time() + 20
            elif time.time() > self.convo_until:
                return
            if not t:
                self.say("Haan, bolo")
                return
        if CONJ.search(t) and not stopword:      # "... aur" pe ruk gaya: agle hisse ka wait
            self.pending = t
            self.set_text(t)
            self._timer = threading.Timer(5.0, self._flush)
            self._timer.daemon = True
            self._timer.start()
            return
        self._deliver(t)

    def _flush(self):
        t, self.pending = self.pending, ""
        if t:
            self._deliver(t)

    def _deliver(self, t):
        self.set_text(t)
        self.touch()
        self.convo_until = time.time() + 20
        self.on_text(t)

    # ---------- text to speech ----------
    def say(self, text):
        text = re.sub(r"[*_`#]", "", str(text)).strip()[:300]
        if text and self.tts_on:
            threading.Thread(target=self._say, args=(text,), daemon=True).start()

    def _say(self, text):
        with self.tts_lock:
            self.speaking = True
            self.set_text(text)
            try:
                self._tts(text)
            finally:
                self.speaking = False
                self.mute_until = time.time() + 0.6
                self.touch()

    def _tts(self, text):
        try:
            name = "hi-IN-SwaraNeural" if re.search(r"[\u0900-\u097F]", text) else os.getenv("VOICE_TTS", "en-IN-NeerjaNeural")
            pcm, sr = _decode(_edge(text, name))
            import sounddevice as sd
            x = pcm.astype("float32") / 32768.0
            w = int(sr * 0.04)
            env = [min(1.0, float(np.sqrt(np.mean(x[i:i + w] ** 2))) * 6) for i in range(0, max(1, len(x) - w), w)] or [0.3]
            sd.play(x, sr)
            t0, dur = time.time(), len(x) / sr
            while time.time() - t0 < dur + 0.1:
                self.level = env[min(int((time.time() - t0) / 0.04), len(env) - 1)]
                time.sleep(0.03)
            sd.stop()
            return
        except Exception as e:
            print("edge-tts nahi chala:", str(e)[:80], file=sys.stderr)
        try:
            import pyttsx3
            eng = pyttsx3.init()
            eng.say(text)
            eng.runAndWait()
        except Exception:
            pass
