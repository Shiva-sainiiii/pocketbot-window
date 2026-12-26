"""
Floating voice orb (Jarvis jaisa) - sabhi windows ke upar, taskbar ke paas.
 * Idle: chhota orb | Live/sun raha: pill failta hai + waveform | soch raha / kaam kar raha / bol raha: alag rang
 * Click = voice on/off, drag = jagah badlo. Focus nahi churaata aur screenshot/OCR me dikhta nahi.
"""
import os, json, time, math, ctypes, platform, queue
import tkinter as tk

W, H = 400, 100
KEY = "#010203"          # transparent color-key
COL = {"idle": "#c2410c", "live": "#f26a0f", "hearing": "#d99a00",
       "thinking": "#7c3aed", "acting": "#16a34a", "speaking": "#db2777"}
CAP = {"live": "bolo, main sun raha hoon", "hearing": "sun raha hoon...", "thinking": "samajh raha hoon..."}
N = 26


ORANGE, INK, TAG = "#f26a0f", "#1a1209", "#ffd83a"
ICON = {"todo": "\u25CB", "run": "\u25B6", "ok": "\u2713", "fail": "\u2717", "skip": "\u2013"}
ICOL = {"todo": "#ffe0c2", "run": "#ffffff", "ok": "#bbf7d0", "fail": "#fecaca", "skip": "#ffcfa3"}


class CommandBar:
    """Floating type box (Ctrl+Alt+Space ya orb pe right-click): bada task likh ke Enter, steps ki list live dikhti hai.
    Screenshot/OCR me nahi dikhta. Task chalte waqt focus nahi churaata."""
    W = 560

    def __init__(self, root, api):
        self.root, self.api, self.prev, self.noact, self.sig, self.hard = root, api, 0, False, None, False
        t = self.t = tk.Toplevel(root)
        t.withdraw()
        t.overrideredirect(True)
        t.attributes("-topmost", True)
        t.configure(bg=ORANGE)
        f = self.f = tk.Frame(t, bg=ORANGE, padx=14, pady=10)
        f.pack(fill="both")
        head = tk.Frame(f, bg=ORANGE)
        head.pack(fill="x")
        title = tk.Label(head, text="Momo", bg=ORANGE, fg="white", font=("Segoe UI", 11, "bold"), cursor="fleur")
        title.pack(side="left")
        self.status = tk.Label(head, text="", bg=ORANGE, fg="#ffe9c7", font=("Segoe UI", 9))
        self.status.pack(side="left", padx=10)
        x = tk.Label(head, text="\u2715", bg=ORANGE, fg="white", font=("Segoe UI", 11, "bold"), cursor="hand2")
        x.pack(side="right")
        x.bind("<Button-1>", lambda e: self.hide())
        title.bind("<ButtonPress-1>", self._d0)
        title.bind("<B1-Motion>", self._d1)
        self.txt = tk.Text(f, height=3, width=62, wrap="word", font=("Segoe UI", 11), bd=0, relief="flat", padx=10, pady=8,
                           bg="white", fg=INK, insertbackground=INK)
        self.txt.pack(fill="x", pady=(8, 6))
        self.txt.bind("<Return>", lambda e: (self.submit(), "break")[1])
        self.txt.bind("<Escape>", lambda e: self.hide())
        self.txt.bind("<Button-1>", lambda e: self.t.focus_force())
        row = tk.Frame(f, bg=ORANGE)
        row.pack(fill="x")
        tk.Label(row, text="Enter = chalao \u00b7 Shift+Enter = nayi line \u00b7 Esc = band", bg=ORANGE, fg="#ffe9c7", font=("Segoe UI", 8)).pack(side="left")
        self._btn(row, "Stop", lambda: self.api.stop(), "white", INK).pack(side="right", padx=(6, 0))
        self._btn(row, "Go \u2192", self.submit, INK, "white").pack(side="right")
        self.askf = tk.Frame(f, bg=TAG, padx=10, pady=8)
        self.askl = tk.Label(self.askf, text="", bg=TAG, fg=INK, font=("Segoe UI", 10, "bold"), wraplength=480, justify="left")
        self.askl.pack(anchor="w")
        ab = tk.Frame(self.askf, bg=TAG)
        ab.pack(anchor="w", pady=(6, 0))
        for lab, v, bg, fg in (("Haan", "y", INK, "white"), ("Hamesha", "a", "white", INK), ("Na", "n", "white", INK)):
            self._btn(ab, lab, lambda v=v: self.api.answer(v), bg, fg).pack(side="left", padx=(0, 6))
        self.steps = tk.Frame(f, bg=ORANGE)
        self.steps.pack(fill="x", pady=(8, 0))
        self.t.after(300, self._poll)

    def _btn(self, parent, text, cmd, bg, fg):
        return tk.Button(parent, text=text, command=cmd, bg=bg, fg=fg, bd=0, relief="flat", padx=14, pady=4,
                         font=("Segoe UI", 9, "bold"), activebackground=bg, activeforeground=fg, cursor="hand2")

    # ---- drag ----
    def _d0(self, e):
        self._dx, self._dy = e.x_root - self.t.winfo_x(), e.y_root - self.t.winfo_y()

    def _d1(self, e):
        self.t.geometry(f"+{e.x_root - self._dx}+{e.y_root - self._dy}")

    # ---- win32 ----
    def _hwnd(self):
        u = ctypes.windll.user32
        return u.GetParent(self.t.winfo_id()) or self.t.winfo_id()

    def _harden(self):
        if platform.system() != "Windows" or self.hard:
            return
        try:
            ctypes.windll.user32.SetWindowDisplayAffinity(self._hwnd(), 0x11)      # screenshot/OCR me nahi aayega
            self.hard = True
        except Exception:
            pass

    def _noactivate(self, on):
        if platform.system() != "Windows" or on == self.noact:
            return
        try:
            u, h = ctypes.windll.user32, self._hwnd()
            st = u.GetWindowLongW(h, -20)
            u.SetWindowLongW(h, -20, (st | 0x08000000) if on else (st & ~0x08000000))
            self.noact = on
        except Exception:
            pass

    # ---- show / hide ----
    def visible(self):
        return self.t.state() == "normal"

    def toggle(self):
        self.hide() if self.visible() else self.show()

    def show(self):
        try:
            self.prev = ctypes.windll.user32.GetForegroundWindow() if platform.system() == "Windows" else 0
        except Exception:
            self.prev = 0
        self.t.deiconify()
        self.t.update_idletasks()
        self._harden()
        self._place()
        self.t.lift()
        self.t.attributes("-topmost", True)
        if not self.noact:
            self.t.focus_force()
            self.txt.focus_set()

    def hide(self):
        self.t.withdraw()

    def _place(self):
        self.t.update_idletasks()
        w, h = max(self.W, self.f.winfo_reqwidth()), self.f.winfo_reqheight() + 4
        sw, sh = self.t.winfo_screenwidth(), self.t.winfo_screenheight()
        self.t.geometry(f"{w}x{h}+{(sw - w) // 2}+{max(20, sh - 180 - h)}")

    def submit(self):
        text = self.txt.get("1.0", "end").strip()
        if not text:
            return
        msg = self.api.submit(text)
        self.status.config(text=msg)
        if msg.startswith(("chalu", "jawab")):
            self.txt.delete("1.0", "end")
            try:                                     # focus wapas pehli window ko (agent ki typing yahan na aaye)
                if self.prev:
                    ctypes.windll.user32.SetForegroundWindow(self.prev)
            except Exception:
                pass

    # ---- live state ----
    def _poll(self):
        try:
            if self.visible():
                st = self.api.state()
                self._noactivate(bool(st["running"]))
                if st["running"] and not st["prompt"]:
                    self.status.config(text=("\u23F3 " + st["last"][:70]) if st["last"] else "\u23F3 chal raha hai...")
                elif not st["running"] and self.status.cget("text").startswith("\u23F3"):
                    self.status.config(text="ready")
                if st["prompt"] and "Allow?" in st["prompt"]:
                    self.askl.config(text=(st["risk"] or "Risky action hai") + " \u2014 chalaun?")
                    if not self.askf.winfo_ismapped():
                        self.askf.pack(fill="x", pady=(8, 0), before=self.steps)
                        self._place()
                elif self.askf.winfo_ismapped():
                    self.askf.pack_forget()
                    self._place()
                sig = json.dumps(st["plan"])
                if sig != self.sig:
                    self.sig = sig
                    self._render(st["plan"])
        except Exception:
            pass
        self.t.after(300, self._poll)

    def _render(self, plan):
        for w in self.steps.winfo_children():
            w.destroy()
        for i, p in enumerate(plan):
            tk.Label(self.steps, text=f"{ICON.get(p['st'], '?')}  {i + 1}. {p['t']}", bg=ORANGE, fg=ICOL.get(p["st"], "white"),
                     font=("Segoe UI", 10, "bold" if p["st"] == "run" else "normal"), anchor="w", justify="left", wraplength=500).pack(fill="x")
        self._place()


class Overlay:
    def __init__(self, V, api=None):
        self.V = V
        r = self.root = tk.Tk()
        r.overrideredirect(True)
        r.attributes("-topmost", True)
        r.configure(bg=KEY)
        r.attributes("-transparentcolor", KEY)
        sw, sh = r.winfo_screenwidth(), r.winfo_screenheight()
        r.geometry(f"{W}x{H}+{(sw - W) // 2}+{sh - H - 60}")
        self.c = tk.Canvas(r, width=W, height=H, bg=KEY, highlightthickness=0)
        self.c.pack()
        self.w, self.lv, self.moved, self.frame = 46.0, 0.0, False, 0
        self.c.bind("<ButtonPress-1>", self._down)
        self.c.bind("<B1-Motion>", self._drag)
        self.c.bind("<ButtonRelease-1>", self._up)
        self.q = queue.Queue()
        self.bar = CommandBar(r, api) if api else None
        if self.bar:
            self.c.bind("<Button-3>", lambda e: self.q.put("toggle"))
            try:
                from pynput import keyboard
                self._hk = keyboard.GlobalHotKeys({os.getenv("BAR_HOTKEY", "<ctrl>+<alt>+<space>"): lambda: self.q.put("toggle")})
                self._hk.daemon = True
                self._hk.start()
            except Exception:
                pass
        r.after(300, self._harden)
        r.after(33, self._tick)

    def run(self):
        self.root.mainloop()

    # ---------- window tricks (Windows) ----------
    def _harden(self):
        if platform.system() != "Windows":
            return
        try:
            u = ctypes.windll.user32
            hwnd = u.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            st = u.GetWindowLongW(hwnd, -20)
            u.SetWindowLongW(hwnd, -20, st | 0x08000000 | 0x00000080 | 0x00080000)   # NOACTIVATE | TOOLWINDOW | LAYERED
            u.SetWindowDisplayAffinity(hwnd, 0x11)    # screenshot/OCR me nahi aayega
        except Exception:
            pass

    # ---------- mouse ----------
    def _down(self, e):
        self._dx, self._dy = e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y()
        self._p, self.moved = (e.x_root, e.y_root), False

    def _drag(self, e):
        if abs(e.x_root - self._p[0]) + abs(e.y_root - self._p[1]) > 4:
            self.moved = True
            self.root.geometry(f"+{e.x_root - self._dx}+{e.y_root - self._dy}")

    def _up(self, e):
        if not self.moved:
            self.V.toggle()

    # ---------- drawing ----------
    def _pill(self, x1, y1, x2, y2, fill):
        c, h = self.c, y2 - y1
        c.create_oval(x1, y1, x1 + h, y2, fill=fill, outline=fill)
        c.create_oval(x2 - h, y1, x2, y2, fill=fill, outline=fill)
        c.create_rectangle(x1 + h / 2, y1, x2 - h / 2, y2, fill=fill, outline=fill)

    def _amp(self, mode, i, t):
        if mode in ("hearing", "speaking"):
            return 0.1 + min(0.9, self.lv * (0.5 + 0.5 * math.sin(t * 10 + i * 0.8) ** 2))
        if mode == "thinking":
            return 0.2 + 0.18 * math.sin(t * 6 - i * 0.55)
        if mode == "acting":
            return 0.2 + 0.14 * math.sin(t * 4 + i * 0.45)
        return 0.08 + 0.05 * math.sin(t * 2 + i * 0.5)

    def _tick(self):
        try:
            while not self.q.empty():
                if self.q.get_nowait() == "toggle" and self.bar:
                    self.bar.toggle()
            self._draw()
        except Exception:
            pass
        self.frame += 1
        if self.frame % 90 == 0:
            self.root.attributes("-topmost", True)
            self.root.lift()
        self.root.after(33, self._tick)

    def _draw(self):
        V, c, t = self.V, self.c, time.time()
        mode = V.mode()
        col = COL[mode]
        self.w += ((360 if mode != "idle" else 46) - self.w) * 0.22
        self.lv = max(min(1.0, V.level), self.lv * 0.82)
        c.delete("all")
        cx, cy = W / 2, H / 2
        grow = max(0.0, min(1.0, (self.w - 46) / 314))
        h = 46 + 30 * grow
        x1, x2, y1, y2 = cx - self.w / 2, cx + self.w / 2, cy - h / 2, cy + h / 2
        self._pill(x1 - 1.5, y1 - 1.5, x2 + 1.5, y2 + 1.5, "#fdba74")
        self._pill(x1, y1, x2, y2, "#ffffff")
        ox, oy = x1 + h / 2, cy
        r = 9 + 3 * math.sin(t * 3) if mode == "idle" else 10 + 5 * self.lv
        ring = r + 6 + 3 * math.sin(t * 4)
        if mode != "idle":
            c.create_oval(ox - ring, oy - ring, ox + ring, oy + ring, outline=col, width=2)
        c.create_oval(ox - r, oy - r, ox + r, oy + r, fill=col, outline="")
        if self.w < 200:
            return
        bl, br, by = x1 + h + 4, x2 - 20, cy - 10
        step = (br - bl) / (N - 1)
        for i in range(N):
            a = max(0.06, min(1.0, self._amp(mode, i, t)))
            x = bl + i * step
            c.create_line(x, by - a * 20, x, by + a * 20, width=3, capstyle="round", fill=col)
        fresh = t - V.text_t < 12
        cap = V.text if (mode in ("acting", "speaking") or fresh) and V.text else CAP.get(mode, "")
        if len(cap) > 52:
            cap = cap[:51] + "…"
        c.create_text((bl + br) / 2, cy + 25, text=cap, fill="#7c2d12", font=("Segoe UI", 9))
