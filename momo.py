"""Momo for Windows: installed app ka entry point. User data aur API key %APPDATA%\\Momo me rehte hain."""
import os, sys, shutil, pathlib, runpy

HOME = pathlib.Path(os.getenv("APPDATA") or pathlib.Path.home()) / "Momo"
HOME.mkdir(parents=True, exist_ok=True)
os.environ["MOMO_HOME"] = str(HOME)
RES = pathlib.Path(getattr(sys, "_MEIPASS", pathlib.Path(__file__).parent))
if not (HOME / "app_hints.json").exists():
    shutil.copy(RES / "app_hints.json", HOME / "app_hints.json")
if sys.stdout is None:                      # windowed exe me console nahi hota
    sys.stdout = sys.stderr = open(HOME / "momo.log", "a", encoding="utf-8", buffering=1)


def ask_key():
    env = HOME / ".env"
    if env.exists() and "GEMINI_API_KEY=" in env.read_text(encoding="utf-8"):
        return
    import tkinter as tk
    from tkinter import simpledialog
    root = tk.Tk()
    root.withdraw()
    key = simpledialog.askstring("Momo setup", "Apni Gemini API key daalo (Google AI Studio se):", show="*")
    root.destroy()
    if not (key or "").strip():
        sys.exit(0)
    env.write_text(f"GEMINI_API_KEY={key.strip()}\n", encoding="utf-8")


if "--selftest" in sys.argv:                # CI: saari libraries bundle hui ya nahi
    import app, chatbot, pet, rapidocr_onnxruntime, uiautomation, sounddevice, edge_tts, av
    rapidocr_onnxruntime.RapidOCR()
    os._exit(0)

ask_key()
runpy.run_module("app", run_name="__main__")
