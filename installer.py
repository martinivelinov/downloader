"""Downloader — graphical installer / uninstaller.

Installs Downloader.exe into Program Files, adds Start-menu / desktop shortcuts, registers an uninstaller, and
downloads yt-dlp (and optionally ffmpeg) if they aren't already on the PC.

GUI:      Setup.exe
Silent:   Setup.exe --silent [--dir PATH] [--bin-dir PATH] [--no-shortcuts] [--no-registry] [--no-ffmpeg] [--force-ytdlp]
Remove:   Uninstall.exe   (or  Setup.exe --uninstall [--silent])
"""
import ctypes
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
import urllib.request
import zipfile
from tkinter import filedialog

try:
    import winreg
except ImportError:      # not Windows
    winreg = None

import music_dl as m
from PIL import ImageTk

APP, VERSION, PUBLISHER = "Downloader", "1.0.0", m.BRAND
EXE = "Downloader.exe"
YTDLP_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe"
FFMPEG_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Downloader"
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
UA = "Mozilla/5.0 (Windows NT 10.0; Win64) Downloader-Installer"
ACCENT = "#20c4ff"
RECEIPT = "install_info.json"


# ───────────────────────────── helpers ─────────────────────────────
def resource(name):
    return os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), name)


def default_dir():
    return os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), APP)


def default_bin():
    return os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), APP, "bin")


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def known_folder_guid(guid, fallback):
    try:
        g = (ctypes.c_byte * 16)()
        ctypes.windll.ole32.CLSIDFromString(ctypes.c_wchar_p(guid), ctypes.byref(g))
        out = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(out)) == 0:
            p = out.value
            ctypes.windll.ole32.CoTaskMemFree(out)
            return p or fallback
    except Exception:
        pass
    return fallback


def start_menu_dir():
    return known_folder_guid("{0139D44E-6AFE-49F2-8690-3DAFCAE6FFB8}",       # all users' Programs
                             os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"),
                                          r"Microsoft\Windows\Start Menu\Programs"))


def desktop_dirs():
    return [known_folder_guid("{C4AA340D-F20F-4863-AFEF-F87EF2E6BA25}", r"C:\Users\Public\Desktop"),   # public desktop
            os.path.join(os.path.expanduser("~"), "Desktop")]


def tool_path(name):
    return shutil.which(name) or (os.path.join(default_bin(), name + ".exe")
                                  if os.path.exists(os.path.join(default_bin(), name + ".exe")) else None)


def download(url, dest, progress=None, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(dest, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        got = 0
        while True:
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
            got += len(chunk)
            if progress and total:
                progress(got / total)


def make_shortcut(lnk, target, workdir, icon):
    ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LNK);$s.TargetPath=$env:TGT;"
          "$s.WorkingDirectory=$env:WD;$s.IconLocation=$env:ICO;$s.Description='Downloader';$s.Save()")
    env = {**os.environ, "LNK": lnk, "TGT": target, "WD": workdir, "ICO": icon}
    p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], env=env,
                       capture_output=True, text=True, creationflags=NOWIN)
    if p.returncode != 0 or not os.path.exists(lnk):
        raise RuntimeError("couldn't create shortcut " + os.path.basename(lnk) + ": " + (p.stderr or "").strip()[:200])


# ───────────────────────────── install / uninstall logic ─────────────────────────────
def do_install(o, log, progress):
    """o: dict(dir, bin, shortcuts_menu, shortcuts_desktop, ytdlp, ffmpeg, registry). Raises RuntimeError on failure."""
    d = o["dir"]
    receipt = {"bin_dir": o["bin"], "ytdlp": False, "ffmpeg": False, "version": VERSION}

    log(f"Creating {d}")
    try:
        os.makedirs(d, exist_ok=True)
        dest = os.path.join(d, EXE)
        log("Copying Downloader.exe")
        shutil.copyfile(resource(EXE), dest)
        if os.path.exists(resource("icon.ico")):
            shutil.copyfile(resource("icon.ico"), os.path.join(d, "icon.ico"))
    except PermissionError:
        raise RuntimeError("Access denied. Close Downloader if it's running, and run the installer as administrator "
                           "(or choose a folder you can write to).")
    progress(0.10)

    if o["ytdlp"]:
        os.makedirs(o["bin"], exist_ok=True)
        yt = os.path.join(o["bin"], "yt-dlp.exe")
        log("Downloading yt-dlp (about 23 MB)…")
        try:
            download(YTDLP_URL, yt + ".part", lambda f: progress(0.10 + 0.30 * f))
            os.replace(yt + ".part", yt)
            ver = subprocess.run([yt, "--version"], capture_output=True, text=True, creationflags=NOWIN).stdout.strip()
            if not ver:
                raise RuntimeError("downloaded file didn't run")
            receipt["ytdlp"] = True
            log(f"yt-dlp {ver} installed")
        except Exception as ex:
            raise RuntimeError(f"Couldn't download yt-dlp ({ex}). Check your internet connection and run the installer again.")
    else:
        log("yt-dlp already installed — skipped")
    progress(0.40)

    if o["ffmpeg"]:
        os.makedirs(o["bin"], exist_ok=True)
        log("Downloading ffmpeg (about 120 MB)…")
        tmp = os.path.join(tempfile.gettempdir(), "downloader_ffmpeg.zip")
        try:
            download(FFMPEG_URL, tmp, lambda f: progress(0.40 + 0.45 * f))
            log("Extracting ffmpeg…")
            with zipfile.ZipFile(tmp) as z:
                for name in z.namelist():
                    base = os.path.basename(name).lower()
                    if base in ("ffmpeg.exe", "ffprobe.exe") and "/bin/" in name.replace("\\", "/"):
                        with z.open(name) as src, open(os.path.join(o["bin"], base), "wb") as out:
                            shutil.copyfileobj(src, out)
            if not os.path.exists(os.path.join(o["bin"], "ffmpeg.exe")):
                raise RuntimeError("ffmpeg.exe not found in the download")
            receipt["ffmpeg"] = True
            log("ffmpeg installed")
        except Exception as ex:
            log(f"⚠ ffmpeg download failed ({ex}). MP3 conversion needs ffmpeg — install it later with: winget install ffmpeg")
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
    else:
        log("ffmpeg already installed — skipped")
    progress(0.88)

    exe, ico = os.path.join(d, EXE), os.path.join(d, "icon.ico") if os.path.exists(os.path.join(d, "icon.ico")) \
        else os.path.join(d, EXE)
    if o["shortcuts_menu"]:
        log("Adding Start-menu shortcut")
        make_shortcut(os.path.join(start_menu_dir(), APP + ".lnk"), exe, d, ico)
    if o["shortcuts_desktop"]:
        log("Adding desktop shortcut")
        made = False
        for dd in desktop_dirs():
            try:
                make_shortcut(os.path.join(dd, APP + ".lnk"), exe, d, ico)
                made = True
                break
            except Exception:
                continue
        if not made:
            log("⚠ couldn't create the desktop shortcut")
    progress(0.94)

    # uninstaller = a copy of this setup program
    if getattr(sys, "frozen", False):
        try:
            shutil.copyfile(sys.executable, os.path.join(d, "Uninstall.exe"))
        except OSError:
            log("⚠ couldn't write Uninstall.exe")
    with open(os.path.join(d, RECEIPT), "w", encoding="utf-8") as f:
        json.dump(receipt, f)

    if o["registry"] and winreg:
        log("Registering with Windows (Apps & features)")
        try:
            with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, REG_KEY, 0, winreg.KEY_WRITE) as k:
                size = sum(os.path.getsize(os.path.join(d, f)) for f in os.listdir(d)) // 1024
                for name, val in (("DisplayName", APP), ("DisplayVersion", VERSION), ("Publisher", PUBLISHER),
                                  ("InstallLocation", d), ("DisplayIcon", exe),
                                  ("UninstallString", f'"{os.path.join(d, "Uninstall.exe")}" --uninstall')):
                    winreg.SetValueEx(k, name, 0, winreg.REG_SZ, val)
                winreg.SetValueEx(k, "NoModify", 0, winreg.REG_DWORD, 1)
                winreg.SetValueEx(k, "NoRepair", 0, winreg.REG_DWORD, 1)
                winreg.SetValueEx(k, "EstimatedSize", 0, winreg.REG_DWORD, int(size))
        except OSError as ex:
            log(f"⚠ couldn't register uninstaller ({ex}) — run as administrator")
    progress(1.0)
    log("Done.")


def do_uninstall(d, log, registry=True):
    receipt = {}
    try:
        with open(os.path.join(d, RECEIPT), encoding="utf-8") as f:
            receipt = json.load(f)
    except (OSError, ValueError):
        pass
    log("Removing shortcuts")
    for p in [os.path.join(start_menu_dir(), APP + ".lnk"), *(os.path.join(x, APP + ".lnk") for x in desktop_dirs())]:
        try:
            os.remove(p)
        except OSError:
            pass
    if registry and winreg:
        log("Removing Windows registration")
        try:
            winreg.DeleteKey(winreg.HKEY_LOCAL_MACHINE, REG_KEY)
        except OSError:
            pass
    bin_dir = receipt.get("bin_dir")
    if bin_dir and os.path.isdir(bin_dir):
        log("Removing tools installed by Setup")
        for flag, names in (("ytdlp", ("yt-dlp.exe",)), ("ffmpeg", ("ffmpeg.exe", "ffprobe.exe"))):
            if receipt.get(flag):
                for n in names:
                    try:
                        os.remove(os.path.join(bin_dir, n))
                    except OSError:
                        pass
        for p in (bin_dir, os.path.dirname(bin_dir)):
            try:
                os.rmdir(p)
            except OSError:
                pass
    log("Deleting program files")
    me = os.path.normcase(sys.executable) if getattr(sys, "frozen", False) else None
    for name in os.listdir(d):
        p = os.path.join(d, name)
        if me and os.path.normcase(p) == me:
            continue
        try:
            shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
        except OSError:
            log(f"⚠ couldn't remove {name} (is Downloader still running?)")
    if me:      # we can't delete ourselves while running — a tiny batch file does it after we exit
        bat = os.path.join(tempfile.gettempdir(), "downloader_uninstall.bat")
        with open(bat, "w") as f:
            f.write(f'@echo off\nping 127.0.0.1 -n 4 >nul\nrmdir /s /q "{d}"\ndel "%~f0"\n')
        subprocess.Popen(["cmd", "/c", bat], creationflags=NOWIN | getattr(subprocess, "DETACHED_PROCESS", 0))
    else:
        try:
            os.rmdir(d)
        except OSError:
            pass
    log("Done.")


# ───────────────────────────── GUI ─────────────────────────────
class Check(tk.Frame):
    def __init__(self, master, text, value=True, sub="", enabled=True):
        super().__init__(master, bg=m.BG)
        self.var = tk.BooleanVar(value=value)
        self.enabled = enabled
        self.box = tk.Label(self, font=(m.FONT, 13), bg=m.BG, cursor="hand2" if enabled else "arrow")
        self.box.pack(side="left", anchor="n")
        col = tk.Frame(self, bg=m.BG)
        col.pack(side="left", padx=(6, 0))
        self.title = tk.Label(col, text=text, font=(m.FONT, 10, "bold"), fg=m.TEXT, bg=m.BG, anchor="w")
        self.title.pack(anchor="w")
        self.sub = tk.Label(col, text=sub, font=(m.FONT, 9), fg=m.MUTED, bg=m.BG, anchor="w")
        if sub:
            self.sub.pack(anchor="w")
        for w in (self, self.box, self.title, self.sub, col):
            w.bind("<Button-1>", lambda e: self.toggle())
        self.paint()

    def toggle(self):
        if self.enabled:
            self.var.set(not self.var.get())
            self.paint()

    def paint(self):
        self.box.config(text="☑" if self.var.get() else "☐", fg=ACCENT if self.enabled and self.var.get() else m.DIM)

    def get(self):
        return self.var.get()


class Wizard(tk.Tk):
    STEPS = ["Welcome", "Options", "Installing", "Finished"]

    def __init__(self, uninstall=False, target_dir=None):
        super().__init__()
        self.uninstall = uninstall
        self.title(f"{APP} {'Uninstall' if uninstall else 'Setup'} — {m.BRAND}")
        self.S = self.winfo_fpixels("1i") / 96
        self.geometry(f"{int(720 * self.S)}x{int(480 * self.S)}")
        self.resizable(False, False)
        self.configure(bg=m.BG)
        self.icons = [ImageTk.PhotoImage(m.make_icon(s)) for s in (256, 64, 32)]
        self.iconphoto(True, *self.icons)
        self.q = queue.Queue()
        self.page = 0
        self.busy = False
        self.error = None
        self.target = target_dir or default_dir()
        self.dark()
        self.build()
        self.show(0)
        self.after(50, self.pump)
        self.center()

    def px(self, n):
        return int(n * self.S)

    def dark(self):
        try:
            self.update()
            v = ctypes.c_int(1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.windll.user32.GetParent(self.winfo_id()), 20,
                                                       ctypes.byref(v), 4)
        except Exception:
            pass

    def center(self):
        self.update_idletasks()
        w, h = self.winfo_width(), self.winfo_height()
        self.geometry(f"+{(self.winfo_screenwidth() - w) // 2}+{(self.winfo_screenheight() - h) // 3}")

    def lab(self, master, text, size=10, color=None, bold=False, **kw):
        kw.setdefault("bg", master["bg"])
        return tk.Label(master, text=text, font=(m.FONT, size, "bold" if bold else "normal"), fg=color or m.TEXT, **kw)

    def build(self):
        side = tk.Frame(self, bg=m.CARD, width=self.px(210))
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        self.side_icon = ImageTk.PhotoImage(m.make_icon(self.px(84)))
        tk.Label(side, image=self.side_icon, bg=m.CARD).pack(pady=(self.px(28), self.px(8)))
        self.lab(side, APP, 16, m.TEXT, True, bg=m.CARD).pack()
        self.lab(side, f"version {VERSION}", 9, m.DIM, bg=m.CARD).pack()
        self.lab(side, f"© {m.BRAND}", 9, m.DIM, bg=m.CARD).pack(side="bottom", pady=self.px(16))
        self.step_lbls = []
        steps = ["Confirm", "Removing", "Finished"] if self.uninstall else self.STEPS
        box = tk.Frame(side, bg=m.CARD)
        box.pack(pady=(self.px(34), 0), padx=self.px(26), anchor="w")
        for s in steps:
            l = tk.Label(box, text="○  " + s, font=(m.FONT, 10), fg=m.DIM, bg=m.CARD, anchor="w")
            l.pack(anchor="w", pady=self.px(4))
            self.step_lbls.append(l)

        main = tk.Frame(self, bg=m.BG)
        main.pack(side="left", fill="both", expand=True)
        self.content = tk.Frame(main, bg=m.BG)
        self.content.pack(fill="both", expand=True, padx=self.px(30), pady=(self.px(26), 0))
        foot = tk.Frame(main, bg=m.BG)
        foot.pack(fill="x", padx=self.px(30), pady=self.px(18))
        self.cancel_btn = m.Btn(foot, "Cancel", self.on_cancel, padx=self.px(18), pady=self.px(8))
        self.cancel_btn.pack(side="left")
        self.next_btn = m.Btn(foot, "Next", self.on_next, "primary", padx=self.px(26), pady=self.px(8))
        self.next_btn.set_accent(ACCENT)
        self.next_btn.pack(side="right")
        self.back_btn = m.Btn(foot, "Back", self.on_back, padx=self.px(18), pady=self.px(8))
        self.back_btn.pack(side="right", padx=(0, self.px(8)))

    # ── pages ──
    def clear(self):
        for w in self.content.winfo_children():
            w.destroy()

    def show(self, i):
        self.page = i
        self.clear()
        for n, l in enumerate(self.step_lbls):
            l.config(text=("●  " if n == i else "✓  " if n < i else "○  ") + l.cget("text")[3:],
                     fg=ACCENT if n == i else m.MUTED if n < i else m.DIM)
        self.back_btn.pack_forget()
        self.cancel_btn.pack(side="left")
        self.next_btn.set_enabled(True)
        c = self.content
        if self.uninstall:
            return self.show_uninstall(i)
        if i == 0:
            self.place_logo(c, 150)
            self.lab(c, f"Install {APP}", 20, m.TEXT, True).pack(anchor="w")
            self.lab(c, f"by {m.BRAND}", 9, m.DIM).pack(anchor="w")
            self.lab(c, "Download music, videos and photos from Spotify, YouTube, TikTok, Instagram, Facebook, "
                        "Pinterest and more.", 10, m.MUTED, wraplength=self.px(440), justify="left").pack(anchor="w", pady=(8, 18))
            for t in (f"Installs Downloader to Program Files", "Adds a Start-menu and desktop shortcut",
                      "Downloads yt-dlp if it isn't on this PC", "Adds an uninstaller to Windows Settings"):
                row = tk.Frame(c, bg=m.BG)
                row.pack(anchor="w", pady=3)
                self.lab(row, "✓", 11, ACCENT, True).pack(side="left")
                self.lab(row, "  " + t, 10, m.TEXT).pack(side="left")
            if not is_admin() and not getattr(sys, "frozen", False):
                self.lab(c, "Tip: run as administrator to install into Program Files.", 9, m.AMBER).pack(anchor="w", pady=(18, 0))
            self.next_btn.config(text="Next")
        elif i == 1:
            self.lab(c, "Choose options", 18, m.TEXT, True).pack(anchor="w")
            self.lab(c, "Install location", 9, m.DIM).pack(anchor="w", pady=(16, 3))
            row = tk.Frame(c, bg=m.CARD2)
            row.pack(fill="x")
            self.dir_var = tk.StringVar(value=self.target)
            tk.Entry(row, textvariable=self.dir_var, bg=m.CARD2, fg=m.TEXT, insertbackground=m.TEXT, relief="flat",
                     font=(m.FONT, 10), highlightthickness=0).pack(side="left", fill="x", expand=True,
                                                                 ipady=self.px(6), padx=self.px(8))
            m.Btn(row, "Browse", self.browse, padx=self.px(14), pady=self.px(5)).pack(side="right")
            yt = tool_path("yt-dlp")
            ff = tool_path("ffmpeg")
            box = tk.Frame(c, bg=m.BG)
            box.pack(fill="x", pady=(18, 0))
            self.c_menu = Check(box, "Start-menu shortcut", True)
            self.c_menu.pack(anchor="w", pady=4)
            self.c_desk = Check(box, "Desktop shortcut", True)
            self.c_desk.pack(anchor="w", pady=4)
            self.c_yt = Check(box, "Install yt-dlp" if not yt else "yt-dlp is already installed", not yt,
                              "Required — downloads ~23 MB" if not yt else yt, enabled=not yt)
            self.c_yt.pack(anchor="w", pady=4)
            self.c_ff = Check(box, "Install ffmpeg" if not ff else "ffmpeg is already installed", not ff,
                              "Needed for MP3 / merging video — downloads ~120 MB" if not ff else ff, enabled=not ff)
            self.c_ff.pack(anchor="w", pady=4)
            self.back_btn.pack(side="right", padx=(0, self.px(8)))
            self.next_btn.config(text="Install")
        elif i == 2:
            self.lab(c, "Installing…", 18, m.TEXT, True).pack(anchor="w")
            self.step_lbl = self.lab(c, "Starting", 10, m.MUTED)
            self.step_lbl.pack(anchor="w", pady=(8, 14))
            self.bar = m.Bar(c, 6, m.CARD2, ACCENT, thick=True)
            self.bar.pack(fill="x")
            self.logbox = tk.Text(c, height=9, bg=m.CARD, fg=m.MUTED, relief="flat", font=("Consolas", 9),
                                  highlightthickness=0, padx=10, pady=8, state="disabled", wrap="word")
            self.logbox.pack(fill="both", expand=True, pady=(16, 0))
            self.cancel_btn.pack_forget()
            self.next_btn.set_enabled(False)
            self.next_btn.config(text="Install")
        else:
            ok = self.error is None
            if ok:
                self.place_logo(c, 130)
            self.lab(c, "All set!" if ok else "Setup failed", 22, m.TEXT, True).pack(anchor="w")
            if ok:
                self.lab(c, f"{APP} was installed to:\n{self.target}", 10, m.MUTED, justify="left").pack(anchor="w", pady=(8, 18))
                self.c_run = Check(c, f"Launch {APP}", True)
                self.c_run.pack(anchor="w")
            else:
                self.lab(c, self.error, 10, m.RED, wraplength=self.px(440), justify="left").pack(anchor="w", pady=(10, 0))
                self.back_btn.pack(side="right", padx=(0, self.px(8)))
            self.cancel_btn.pack_forget()
            self.next_btn.set_enabled(True)
            self.next_btn.config(text="Finish")

    def place_logo(self, parent, size):
        """Marti corp. logo pinned to the bottom-right of the page."""
        li = m.logo_image(self.px(size), self.px(14))
        if li:
            self._page_logo = ImageTk.PhotoImage(li)
            tk.Label(parent, image=self._page_logo, bg=m.BG).place(relx=1.0, rely=1.0, anchor="se", y=-self.px(4))

    def show_uninstall(self, i):
        c = self.content
        if i == 0:
            self.lab(c, f"Uninstall {APP}?", 20, m.TEXT, True).pack(anchor="w")
            self.lab(c, f"This removes {APP}, its shortcuts and its Windows registration from:\n{self.target}\n\n"
                        "yt-dlp / ffmpeg are only removed if Setup installed them. Your downloaded files and "
                        "settings are kept.", 10, m.MUTED, wraplength=self.px(440), justify="left").pack(anchor="w", pady=(10, 0))
            self.next_btn.config(text="Uninstall")
        elif i == 1:
            self.lab(c, "Removing…", 18, m.TEXT, True).pack(anchor="w")
            self.bar = m.Bar(c, 6, m.CARD2, ACCENT, thick=True)
            self.bar.pack(fill="x", pady=(16, 0))
            self.logbox = tk.Text(c, height=9, bg=m.CARD, fg=m.MUTED, relief="flat", font=("Consolas", 9),
                                  highlightthickness=0, padx=10, pady=8, state="disabled")
            self.logbox.pack(fill="both", expand=True, pady=(16, 0))
            self.cancel_btn.pack_forget()
            self.next_btn.set_enabled(False)
        else:
            self.lab(c, f"{APP} was removed", 20, m.TEXT, True).pack(anchor="w")
            self.lab(c, "Thanks for using it.", 10, m.MUTED).pack(anchor="w", pady=(8, 0))
            self.cancel_btn.pack_forget()
            self.next_btn.set_enabled(True)
            self.next_btn.config(text="Close")

    # ── actions ──
    def browse(self):
        d = filedialog.askdirectory(initialdir=self.dir_var.get(), title="Install folder")
        if d:
            d = os.path.normpath(d)
            self.dir_var.set(d if os.path.basename(d).lower() == APP.lower() else os.path.join(d, APP))

    def on_back(self):
        if not self.busy and self.page > 0:
            self.show(self.page - 1 if self.page != 3 else 1)

    def on_cancel(self):
        if not self.busy:
            self.destroy()

    def on_next(self):
        if self.uninstall:
            if self.page == 0:
                self.show(1)
                self.run_thread(lambda: do_uninstall(self.target, self.log), 2)
            else:
                self.destroy()
            return
        if self.page in (0,):
            self.show(1)
        elif self.page == 1:
            self.target = os.path.normpath(self.dir_var.get().strip() or default_dir())
            opts = dict(dir=self.target, bin=default_bin(), shortcuts_menu=self.c_menu.get(),
                        shortcuts_desktop=self.c_desk.get(), ytdlp=self.c_yt.get(), ffmpeg=self.c_ff.get(),
                        registry=True)
            self.error = None
            self.show(2)
            self.run_thread(lambda: do_install(opts, self.log, self.prog), 3)
        elif self.page == 3:
            if self.error is None and getattr(self, "c_run", None) and self.c_run.get():
                # via explorer so the app starts un-elevated (this installer is running as administrator)
                subprocess.Popen(["explorer.exe", os.path.join(self.target, EXE)])
            self.destroy()

    def run_thread(self, fn, next_page):
        self.busy = True

        def work():
            try:
                fn()
                self.q.put(("done", None, next_page))
            except Exception as ex:  # noqa
                self.q.put(("done", str(ex), next_page))
        threading.Thread(target=work, daemon=True).start()

    def log(self, text):
        self.q.put(("log", text, None))

    def prog(self, f):
        self.q.put(("prog", f, None))

    def pump(self):
        try:
            while True:
                kind, val, extra = self.q.get_nowait()
                if kind == "log":
                    self.logbox.config(state="normal")
                    self.logbox.insert("end", val + "\n")
                    self.logbox.see("end")
                    self.logbox.config(state="disabled")
                    if hasattr(self, "step_lbl") and self.page == 2:
                        self.step_lbl.config(text=val)
                elif kind == "prog":
                    self.bar.set(val)
                else:
                    self.busy = False
                    self.error = val
                    self.show(extra if not self.uninstall else 2)
        except queue.Empty:
            pass
        except tk.TclError:
            return
        self.after(50, self.pump)


# ───────────────────────────── entry point ─────────────────────────────
def arg(name, default=None):
    if name in sys.argv:
        i = sys.argv.index(name)
        return sys.argv[i + 1] if i + 1 < len(sys.argv) else default
    return default


def main():
    silent = "--silent" in sys.argv
    uninstall = "--uninstall" in sys.argv or os.path.basename(sys.executable).lower().startswith("uninstall")
    folder = arg("--dir")
    if uninstall:
        d = folder or (os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else default_dir())
        if silent:
            do_uninstall(d, print, registry="--no-registry" not in sys.argv)
            return 0
        Wizard(True, d).mainloop()
        return 0
    if silent:
        o = dict(dir=folder or default_dir(), bin=arg("--bin-dir") or default_bin(),
                 shortcuts_menu="--no-shortcuts" not in sys.argv, shortcuts_desktop="--no-shortcuts" not in sys.argv,
                 ytdlp=("--force-ytdlp" in sys.argv) or not tool_path("yt-dlp"),
                 ffmpeg=("--no-ffmpeg" not in sys.argv) and not tool_path("ffmpeg"),
                 registry="--no-registry" not in sys.argv)
        try:
            do_install(o, print, lambda f: None)
            return 0
        except RuntimeError as ex:
            print("ERROR:", ex)
            return 1
    Wizard().mainloop()
    return 0


if __name__ == "__main__":
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Downloader.Setup")
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    sys.exit(main())
