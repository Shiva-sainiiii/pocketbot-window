"""
Folder/file kholna (bina GUI click ke): Desktop (OneDrive wala bhi), Documents, Downloads me fuzzy search.
"X folder kholo", "X folder me Y file kholo", "Y file kholo".  Naam thoda galat ho (STT) to bhi chalta hai.
Extra jagah: .env / environment me AGENT_ROOTS="D:\\projects;E:\\data"
"""
import os, re, time, difflib, pathlib

SKIP = {"node_modules", ".git", "venv", ".venv", "env", "__pycache__", "site-packages", ".next", "dist", "build", ".idea", ".vscode"}
BAD_EXT = {".pyc", ".tmp", ".bak", ".lnk", ".ini"}
MAX_ENTRIES, MAX_DEPTH = 80000, 5
LAST_FOLDER = None
_IDX = [0.0, [], []]          # time, folders, files


def roots():
    home = pathlib.Path.home()
    cand = [home / "Desktop", home / "Documents", home / "Downloads"]
    for k in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        v = os.environ.get(k)
        if v:
            cand += [pathlib.Path(v) / "Desktop", pathlib.Path(v) / "Documents"]
    cand += [pathlib.Path(x) for x in os.environ.get("AGENT_ROOTS", "").split(";") if x.strip()]
    out, seen = [], set()
    for c in cand:
        try:
            r = c.resolve()
        except Exception:
            continue
        if r.exists() and str(r).lower() not in seen:
            seen.add(str(r).lower())
            out.append(r)
    return out


def index(force=False):
    if not force and time.time() - _IDX[0] < 300 and _IDX[1]:
        return _IDX[1], _IDX[2]
    folders, files, n = [], [], 0
    for root in roots():
        stack = [(root, 0)]
        while stack and n < MAX_ENTRIES:
            d, depth = stack.pop()
            try:
                with os.scandir(d) as it:
                    for e in it:
                        n += 1
                        if e.name.startswith(("$", ".")) or e.name in SKIP:
                            continue
                        p = pathlib.Path(e.path)
                        if e.is_dir(follow_symlinks=False):
                            folders.append(p)
                            if depth < MAX_DEPTH:
                                stack.append((p, depth + 1))
                        else:
                            files.append(p)
            except Exception:
                continue
    _IDX[:] = [time.time(), folders, files]
    return folders, files


def norm(s):
    return re.sub(r"\s+", " ", re.sub(r"[_\-.]+", " ", str(s).lower())).strip()


def score(q, name):
    qn, nn = norm(q), norm(name)
    if not qn or not nn:
        return 0.0
    qt, nt = qn.split(), nn.split()
    if all(any(w.startswith(t) for w in nt) for t in qt):
        return 1.0 - 0.015 * max(0, len(nt) - len(qt))
    return difflib.SequenceMatcher(None, qn, nn).ratio() * 0.95


def best(paths, q, k=3, use_stem=False):
    sc = []
    for p in paths:
        s = score(q, p.stem if use_stem else p.name)
        if use_stem and p.suffix.lower() in BAD_EXT:
            s -= 0.1
        if s >= 0.6:
            try:
                mt = p.stat().st_mtime
            except Exception:
                mt = 0
            sc.append((s, -len(p.parts), mt, p))
    sc.sort(key=lambda t: (t[0], t[1], t[2]), reverse=True)
    return [t[3] for t in sc[:k]]


def open_best(folder="", file="", sub=""):
    global LAST_FOLDER
    import os as _os
    folders, files = index()
    base = None
    folder, file = (folder or "").strip(), (file or "").strip()
    if folder == "__last__":
        base = LAST_FOLDER
        if not base:
            return "pehle kaunsa folder khola tha ye pata nahi, folder ka naam bol"
    elif folder:
        top = best(folders, folder)
        if not top:
            index(force=True)
            top = best(index()[0], folder)
        if not top:
            return f"'{folder}' naam ka folder nahi mila (Desktop/Documents/Downloads me)"
        base = top[0]
        if len(top) > 1:
            print(f"     (kai folder mile: {', '.join(str(p) for p in top[:3])} -> pehla khol raha hoon)")
    if sub:
        inner = best([p for p in folders if _is_under(p, base) and p != base], sub)
        if not inner:
            return f"'{base.name}' ke andar '{sub}' folder nahi mila"
        base = inner[0]
    if not file:
        _os.startfile(str(base))
        LAST_FOLDER = base
        print(f"     {base}")
        return "ok"
    pool = [p for p in files if base is None or _is_under(p, base)]
    top = best(pool, file, use_stem=True)
    if not top:
        where = f" '{base.name}' folder me" if base else ""
        return f"'{file}' naam ki file{where} nahi mili"
    if len(top) > 1:
        print(f"     (milti-julti files: {', '.join(p.name for p in top[:3])} -> pehli khol raha hoon)")
    _os.startfile(str(top[0]))
    LAST_FOLDER = top[0].parent
    print(f"     {top[0]}")
    return "ok"


def _is_under(p, base):
    try:
        p.relative_to(base)
        return True
    except Exception:
        return False
