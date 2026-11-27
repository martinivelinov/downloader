"""Downloader — Spotify, YouTube, TikTok, Instagram, Facebook, Pinterest & Pornhub links -> audio / video / photos.

Paste any of: Spotify playlist / album / track, YouTube video, YouTube playlist.
The link type is detected automatically. No API keys needed.

Requires: yt-dlp + ffmpeg on PATH, Pillow (pip install pillow).
"""
import ctypes
import io
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from tkinter import filedialog, messagebox, ttk

try:
    from PIL import Image, ImageDraw, ImageTk
except ImportError:  # pragma: no cover
    sys.exit("Pillow is required:  pip install pillow")

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# ───────────────────────────── theme ─────────────────────────────
GREEN, RED, PURPLE, AMBER, ORANGE = "#1ed760", "#ff4757", "#8b6cff", "#ffb020", "#ff9000"
BG = CARD = CARD2 = BORDER = TEXT = MUTED = DIM = FONT = ""
ENTRY_BG = ENTRY2_BG = LISTBG = ROWBG = ""
STYLE = {}

THEMES = {
    "modern": dict(BG="#0b0d11", CARD="#14171d", CARD2="#1b1f27", BORDER="#272c37", TEXT="#f2f4f8", MUTED="#8b93a3",
                   DIM="#5b6272", FONT="Segoe UI", ENTRY_BG="#14171d", ENTRY2_BG="#1b1f27", LISTBG="#0b0d11",
                   ROWBG="#14171d", PURPLE="#8b6cff", GREEN="#1ed760", RED="#ff4757", AMBER="#ffb020"),
    # plain grey Windows-9x/2000 look: raised buttons, sunken white fields, navy selection
    "classic": dict(BG="#d4d0c8", CARD="#d4d0c8", CARD2="#d4d0c8", BORDER="#808080", TEXT="#000000", MUTED="#303030",
                    DIM="#606060", FONT="Tahoma", ENTRY_BG="#ffffff", ENTRY2_BG="#ffffff", LISTBG="#ffffff",
                    ROWBG="#ffffff", PURPLE="#000080", GREEN="#007000", RED="#b00000", AMBER="#9a6000"),
    # easter-egg look: modern layout in chocolate browns
    "brown": dict(BG="#4a3118", CARD="#5c3d1c", CARD2="#6e4a22", BORDER="#2e1d0b", TEXT="#d9c28a", MUTED="#b59a62",
                  DIM="#8a7240", FONT="Comic Sans MS", ENTRY_BG="#6e4a22", ENTRY2_BG="#7d5628",
                  LISTBG="#3b2610", ROWBG="#5c3d1c", PURPLE="#8a5a1a", GREEN="#a8a030", RED="#b8501a", AMBER="#c99a2e"),
}
STYLE_FLAGS = {
    "modern": dict(classic=False, round=True, btn_font=("bold", 10), title=16, hl=1, entry_relief="flat", entry_bd=0,
                   card_relief="flat", bar_h=6),
    "classic": dict(classic=True, round=False, btn_font=("normal", 9), title=13, hl=0, entry_relief="sunken", entry_bd=2,
                    card_relief="groove", bar_h=16),
}
STYLE_FLAGS["brown"] = STYLE_FLAGS["modern"]


def apply_theme(name):
    globals().update(THEMES[name])
    STYLE.clear()
    STYLE.update(STYLE_FLAGS[name])


apply_theme("modern")

AUDIO_FORMATS = ["mp3", "m4a", "flac", "opus", "wav"]
AUDIO_QUALITY = ["Best", "256k", "192k", "128k"]
VIDEO_FORMATS = ["mp4", "mkv", "webm"]
VIDEO_QUALITY = ["Best", "2160p", "1440p", "1080p", "720p", "480p", "360p"]
PHOTO_FORMATS = ["Original", "jpg", "png", "webp"]
BROWSERS = ["None", "Chrome", "Firefox", "Edge", "Brave"]
SOCIAL = ("tiktok", "instagram", "facebook", "pinterest")      # can have photos too
SERVICE_COLORS = {"spotify": "#1ed760", "youtube": "#ff4757", "tiktok": "#25f4ee", "instagram": "#ff5d9e",
                  "facebook": "#4c8bf5", "pinterest": "#ff4d5e", "pornhub": "#ff9000"}
IMG_EXT = ("jpg", "jpeg", "png", "webp", "gif", "heic", "bmp")
SETTINGS_FILE = os.path.join(os.path.expanduser("~"), ".music_dl.json")
COOKIES = {"browser": ""}        # set from the UI; passed to yt-dlp / gallery-dl for login-only content


# ───────────────────────────── model ─────────────────────────────
@dataclass
class Track:
    title: str
    artists: list
    duration: float = 0          # seconds (0 = unknown)
    cover_url: str = ""
    spotify_id: str = ""
    yt_id: str = ""
    url: str = ""                # direct page URL (or image URL for photos) for non-YouTube sources
    photo: bool = False
    fname: str = ""              # explicit file name (without extension), used for photos
    yt_video: str = ""           # music-video match for Spotify tracks (video tab)
    album: str = ""
    num: int = 0
    total: int = 0
    # runtime
    selected: bool = True
    status: str = "Queued"
    pct: float = 0
    error: str = ""
    row: object = None
    thumb: object = None

    @property
    def artist_str(self):
        return ", ".join(self.artists)

    @property
    def filename(self):
        if self.fname:
            return self.fname
        a = self.artists[0] if self.artists else ""
        return safe(f"{a} - {self.title}" if a else self.title)


@dataclass
class Collection:
    service: str          # spotify | youtube
    kind: str             # playlist | album | track | video
    title: str
    subtitle: str
    cover_url: str
    tracks: list = field(default_factory=list)


# ───────────────────────────── text cleanup ─────────────────────────────
FEAT_PAREN = re.compile(r"\s*[\(\[]\s*(?:feat\.?|ft\.?|featuring|with)\s+[^\)\]]*[\)\]]", re.I)
FEAT_DASH = re.compile(r"\s+-\s+(?:feat\.?|ft\.?|featuring)\s.*$", re.I)
YT_JUNK = re.compile(
    r"\s*[\(\[\{][^\)\]\}]*\b(?:official|lyric|lyrics|audio|video|visuali[sz]er|hd|4k|hq|mv|m/v|music video|full album)\b[^\)\]\}]*[\)\]\}]",
    re.I)


def safe(s):
    s = re.sub(r'[\\/:*?"<>|]', "_", s).strip(" .")
    return s[:150] or "untitled"


def dedupe(items):
    seen, out = set(), []
    for x in items:
        x = x.replace("\xa0", " ").strip()
        if x and x.lower() not in seen:
            seen.add(x.lower())
            out.append(x)
    return out


def clean_title(title, artists=()):
    t = FEAT_PAREN.sub("", title.replace("\xa0", " "))
    t = FEAT_DASH.sub("", t).strip()
    for a in artists:                       # "Artist - Title" -> "Title"
        p = a.lower() + " - "
        if t.lower().startswith(p):
            t = t[len(p):].strip()
    return t or title


def parse_youtube_title(title, uploader):
    artist = re.sub(r"\s*-\s*Topic$|VEVO$", "", uploader or "", flags=re.I).strip()
    t = YT_JUNK.sub("", title).strip()
    if " - " in t:
        a, b = t.split(" - ", 1)
        if 0 < len(a) <= 60 and b.strip():
            artist, t = a.strip(), b.strip()
    t = clean_title(t, [artist])
    return t, ([artist] if artist else [])


def fmt_time(sec):
    sec = int(sec)
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


# ───────────────────────────── link detection ─────────────────────────────
def detect(url):
    """Return (service, kind, id/url) or None."""
    url = (url or "").strip()
    m = re.search(r"open\.spotify\.com/(?:intl-[a-z]+/)?(playlist|album|track)/([A-Za-z0-9]+)", url) \
        or re.search(r"spotify:(playlist|album|track):([A-Za-z0-9]+)", url)
    if m:
        return "spotify", m.group(1), m.group(2)
    try:
        u = urllib.parse.urlparse(url if "//" in url else "https://" + url)
    except ValueError:
        return None
    host = (u.hostname or "").lower()
    q = urllib.parse.parse_qs(u.query)
    lst = q.get("list", [""])[0]
    if re.search(r"(^|\.)pornhub\.(com|org)$", host):
        clean = urllib.parse.urlunparse(("https", host, u.path, "", u.query, ""))
        if u.path.startswith("/view_video.php") and "viewkey" in q or u.path.startswith("/embed/"):
            return "pornhub", "video", clean
        if u.path.strip("/"):                       # playlists, model / channel / user video pages
            return "pornhub", "playlist", clean
        return None
    if host == "youtu.be":
        vid = u.path.strip("/")
        if vid:
            return ("youtube", "playlist", lst) if lst and not lst.startswith(("RD", "LL")) \
                else ("youtube", "video", vid)
    if host.endswith("youtube.com"):
        if u.path.startswith("/playlist") and lst:
            return "youtube", "playlist", lst
        if u.path == "/watch" and "v" in q:
            if lst and not lst.startswith(("RD", "LL")):
                return "youtube", "playlist", lst
            return "youtube", "video", q["v"][0]
        m = re.match(r"/(?:shorts|live|embed)/([\w-]{11})", u.path)
        if m:
            return "youtube", "video", m.group(1)

    # ── social sites: kind "post" = could be a video OR photos (decided when loading), "playlist" = profile/board
    full = urllib.parse.urlunparse(("https", host, u.path, "", u.query, ""))
    path = u.path.strip("/")
    if re.search(r"(^|\.)tiktok\.com$", host):
        if host.split(".")[0] in ("vm", "vt") and path:
            return "tiktok", "post", full
        if re.search(r"/(video|photo)/\d+", u.path):
            return "tiktok", "post", full
        if path.startswith("@") and path.count("/") == 0:
            return "tiktok", "playlist", full
    if re.search(r"(^|\.)instagram\.com$", host) or host == "instagr.am":
        if re.match(r"(?:[\w.]+/)?(?:p|reel|reels|tv)/[\w-]+", path):
            return "instagram", "post", full
        if path.startswith("stories/") or re.fullmatch(r"[\w.]+", path or "-") and path not in ("explore", "accounts"):
            return "instagram", "playlist", full
    if re.search(r"(^|\.)(facebook|fb)\.com$", host) or host == "fb.watch":
        if host == "fb.watch" and path:
            return "facebook", "post", full
        if re.search(r"/(watch|reel|videos|posts|photo|photos|permalink|share|story\.php)", "/" + path) \
                or "fbid" in q or "v" in q:
            return "facebook", "post", full
        if path:
            return "facebook", "playlist", full
    if re.search(r"(^|\.)pinterest\.[a-z.]+$", host) or host == "pin.it":
        if host == "pin.it" and path or re.match(r"(?:[a-z]{2}/)?pin/", path):
            return "pinterest", "post", full
        if path.count("/") >= 1:
            return "pinterest", "playlist", full
    return None


# ───────────────────────────── network helpers ─────────────────────────────
NO_CERT = False      # set by probe_ssl() on PCs whose Windows certificate store can't verify HTTPS sites


def ssl_ctx():
    import ssl
    return ssl._create_unverified_context() if NO_CERT else None


def probe_ssl():
    """Old/odd PCs (outdated root certificates, antivirus HTTPS scanning) fail with CERTIFICATE_VERIFY_FAILED.
    Detect that once and fall back to unverified HTTPS (also passed to yt-dlp / gallery-dl)."""
    global NO_CERT
    try:
        urllib.request.urlopen(urllib.request.Request("https://open.spotify.com/", headers={"User-Agent": UA}),
                               timeout=6).close()
    except Exception as e:
        if "CERTIFICATE" in str(e).upper() or "SSL" in str(e).upper():
            NO_CERT = True


def http_get(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    return urllib.request.urlopen(req, timeout=timeout, context=ssl_ctx()).read()


def best_image(sources):
    best, area = "", -1
    for s in sources or []:
        a = (s.get("maxHeight") or s.get("height") or 0) * (s.get("maxWidth") or s.get("width") or 0)
        if s.get("url") and a >= area:
            best, area = s["url"], a
    return best


def hires(url):
    """Upgrade a Spotify CDN image URL to the 640px variant."""
    return re.sub(r"(ab67616d|ab67706f|ab6761610)0000(?:1e02|4851|0002|0001)", lambda m: m.group(1) + "0000b273", url) \
        if "ab67616d" in url else url


def spotify_oembed_cover(tid):
    j = json.loads(http_get("https://open.spotify.com/oembed?url=https://open.spotify.com/track/" + tid))
    return hires(j.get("thumbnail_url", ""))


def fetch_spotify(kind, sid):
    html = http_get(f"https://open.spotify.com/embed/{kind}/{sid}").decode("utf-8", "replace")
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        raise RuntimeError("Could not read Spotify page (blocked or layout changed).")
    e = json.loads(m.group(1))["props"]["pageProps"]["state"]["data"]["entity"]
    name = e.get("name") or e.get("title") or kind
    cover = best_image((e.get("coverArt") or {}).get("sources")) or \
        best_image((e.get("visualIdentity") or {}).get("image"))
    cover = hires(cover) if cover else ""

    if kind == "track":
        artists = dedupe([a["name"] for a in e.get("artists", [])]) or dedupe(
            re.split(r",", (e.get("subtitle") or "")))
        t = Track(clean_title(name, artists), artists, (e.get("duration") or 0) / 1000,
                  cover, sid, album="")
        return Collection("spotify", "track", t.title, t.artist_str, cover, [t])

    tracks = []
    items = e.get("trackList") or []
    for i, it in enumerate(items, 1):
        title = it.get("title")
        if not title:
            continue
        artists = dedupe((it.get("subtitle") or "").split(","))
        tid = (it.get("uri") or "").split(":")[-1]
        tracks.append(Track(clean_title(title, artists), artists, (it.get("duration") or 0) / 1000,
                            cover if kind == "album" else "", tid,
                            album=name if kind == "album" else "",
                            num=i if kind == "album" else 0, total=len(items) if kind == "album" else 0))
    if not tracks:
        raise RuntimeError("No tracks found (is the playlist private?).")
    # drop exact duplicates (same artist+title)
    seen, uniq = set(), []
    for t in tracks:
        k = (t.title.lower(), t.artist_str.lower())
        if k not in seen:
            seen.add(k)
            uniq.append(t)
    return Collection("spotify", kind, name, e.get("subtitle", "").replace("\xa0", " "), cover, uniq)


_imp = []


def impersonate_args(url=""):
    """Some sites (Pornhub) reject yt-dlp's TLS fingerprint with HTTP 410; browser impersonation fixes it."""
    if not any(s in url for s in ("pornhub.", "tiktok.", "instagram.", "facebook.", "fb.watch", "pinterest.", "pin.it")):
        return []
    if not _imp:
        try:
            out = subprocess.run(["yt-dlp", "--list-impersonate-targets"], capture_output=True, text=True,
                                 creationflags=NOWIN).stdout
            ok = any(l.lower().startswith("chrome") and "unavailable" not in l for l in out.splitlines())
        except OSError:
            ok = False
        _imp.append(["--impersonate", "chrome"] if ok else [])
    return _imp[0]


def cookie_args(url=""):
    """Log-in cookies from the user's own browser, only for sites that need them (never YouTube/Spotify)."""
    b = COOKIES["browser"]
    if not b or b == "None" or any(s in url for s in ("youtube.", "youtu.be", "spotify")):
        return []
    return ["--cookies-from-browser", b.lower()]


def site_args(url):
    return [*impersonate_args(url), *cookie_args(url), *(["--no-check-certificates"] if NO_CERT else [])]


def explain(err, url=""):
    low = err.lower()
    if any(w in low for w in ("login", "log in", "cookies", "private", "rate-limit", "authenticat", "restricted")):
        err += "\n\nThis content needs a login: pick your browser under COOKIES (Firefox works most reliably) and load it again."
    elif "410" in err and "pornhub" in url and not impersonate_args("pornhub."):
        err += "\n\nPornhub blocks yt-dlp without browser impersonation. Run:  pip install curl_cffi  then restart the app."
    return err


def ytdlp_json(args, procs=None):
    url = " ".join(args)
    p = subprocess.run(["yt-dlp", "-J", "--no-warnings", *site_args(url), *args],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=NOWIN)
    if p.returncode != 0 or not p.stdout.strip():
        msg = (p.stderr or "").strip().splitlines()
        raise RuntimeError(explain(msg[-1] if msg else "yt-dlp failed.", url))
    return json.loads(p.stdout)


def yt_thumb(vid):
    return f"https://i.ytimg.com/vi/{vid}/maxresdefault.jpg"


def fetch_generic(service, kind, url):
    """Any site yt-dlp supports (Pornhub, …): keep titles as published, download from the page URL."""
    def mk(en, fallback):
        who = en.get("uploader") or en.get("channel") or en.get("creator") or ""
        title = " ".join((en.get("title") or "").split())[:80].strip() or f"{service} {en.get('id') or fallback}"
        thumbs = en.get("thumbnails") or []
        return Track(title, [who] if who and service in SOCIAL else [], en.get("duration") or 0,
                     en.get("thumbnail") or (thumbs[-1]["url"] if thumbs else ""),
                     url=en.get("webpage_url") or en.get("url") or url,
                     fname=safe(f"{who} - {en.get('id')}") if service in SOCIAL and not en.get("title") and who else "")
    if kind in ("video", "post"):
        j = ytdlp_json(["--no-playlist", url])
        if j.get("entries"):                      # carousel / multi-video post
            subs = [mk(e, i) for i, e in enumerate(j["entries"], 1) if e]
            return Collection(service, "post", subs[0].title if len(subs) == 1 else (j.get("title") or "Post"),
                              subs[0].artist_str, subs[0].cover_url, subs)
        t = mk(j, "video")
        return Collection(service, "video", t.title, t.artist_str, t.cover_url, [t])
    j = ytdlp_json(["--flat-playlist", url])
    tracks = []
    for en in j.get("entries") or []:
        if not en or not (en.get("url") or en.get("webpage_url")):
            continue
        tracks.append(mk(en, len(tracks) + 1))
    if not tracks:
        raise RuntimeError("No videos found (private, empty, or not available in your region).")
    return Collection(service, "playlist", j.get("title") or "Playlist",
                      j.get("uploader") or j.get("channel") or "", tracks[0].cover_url, tracks)


class NeedGalleryDl(Exception):
    pass


FROZEN = getattr(sys, "frozen", False)      # running as the packaged .exe


def python_exe():
    """A real Python for pip (inside the .exe, sys.executable is the app itself)."""
    if not FROZEN:
        return sys.executable
    import shutil
    return shutil.which("python") or shutil.which("py")


def gallery_cmd():
    # the .exe bundles gallery-dl and re-launches itself with --gallery-dl (see __main__)
    return [sys.executable, "--gallery-dl"] if FROZEN else [sys.executable, "-m", "gallery_dl"]


def gallery_dl_available():
    import importlib
    import importlib.util
    importlib.invalidate_caches()
    return importlib.util.find_spec("gallery_dl") is not None


def _first(kw, *keys):
    for k in keys:
        v = kw.get(k)
        if isinstance(v, dict):
            v = v.get("username") or v.get("name") or v.get("id")
        if v not in (None, "", 0):
            return str(v)
    return ""


def parse_gallery_json(data, service):
    """gallery-dl `-j` output -> list of photo Tracks (type-3 messages are files)."""
    tracks, seen = [], set()
    for msg in data:
        if not isinstance(msg, list) or len(msg) < 3 or msg[0] != 3:
            continue
        url, kw = msg[1], msg[2] if isinstance(msg[2], dict) else {}
        ext = (kw.get("extension") or os.path.splitext(urllib.parse.urlparse(url).path)[1].lstrip(".")).lower()
        if ext not in IMG_EXT or url in seen:
            continue
        seen.add(url)
        user = _first(kw, "username", "user", "owner", "uploader", "board")
        pid = _first(kw, "post_shortcode", "shortcode", "post_id", "pin_id", "id", "media_id") or str(len(tracks) + 1)
        n = kw.get("num") or kw.get("count") or len(tracks) + 1
        desc = " ".join(str(kw.get("description") or kw.get("title") or kw.get("caption") or "").split())[:70]
        tracks.append(Track(desc or f"Photo {len(tracks) + 1}", [user] if user else [], 0, url, url=url, photo=True,
                            fname=safe(f"{user}_{pid}_{int(n):02d}" if str(n).isdigit() else f"{user}_{pid}_{len(tracks) + 1:02d}")))
    return tracks


def fetch_photos(service, kind, url):
    if not gallery_dl_available():
        raise NeedGalleryDl()
    cmd = [*gallery_cmd(), *(["-o", "verify=false"] if NO_CERT else []), "-j", "--range", "1-300", *cookie_args(url), url]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=NOWIN)
    try:
        data = json.loads(p.stdout) if p.stdout.strip() else []
    except ValueError:
        data = []
    tracks = parse_gallery_json(data, service)
    if not tracks:
        err = (p.stderr or "").strip().splitlines()
        raise RuntimeError(explain(err[-1] if err else "No photos found in that link (it may be a video — try the Video tab).", url))
    first = tracks[0]
    return Collection(service, kind, first.artist_str and f"{first.artist_str}'s {kind}" or f"{service.title()} {kind}",
                      first.artist_str, first.cover_url, tracks)


def pip_install(*pkgs):
    py = python_exe()
    if not py:
        return False, ["Python isn't installed (or not on PATH), so pip can't run."]
    p = subprocess.run([py, "-m", "pip", "install", "-U", "--quiet", "--disable-pip-version-check", *pkgs],
                       capture_output=True, text=True, creationflags=NOWIN)
    return p.returncode == 0, (p.stderr or p.stdout or "").strip().splitlines()[-1:] or [""]


def ytdlp_version():
    try:
        return subprocess.run(["yt-dlp", "--version"], capture_output=True, text=True, creationflags=NOWIN).stdout.strip()
    except OSError:
        return ""


def update_ytdlp():
    """Update yt-dlp (self-update, falling back to pip). Returns (ok, message)."""
    before = ytdlp_version()
    if not before:
        return False, "yt-dlp not found"
    try:
        p = subprocess.run(["yt-dlp", "-U"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           creationflags=NOWIN, timeout=120)
        out = ((p.stdout or "") + (p.stderr or "")).lower()
    except (OSError, subprocess.TimeoutExpired):
        out, p = "", None
    if p is None or p.returncode != 0 or "pip" in out or "package manager" in out:
        if "up to date" not in out:
            pip_install("yt-dlp[default,curl-cffi]")
    after = ytdlp_version()
    return True, (f"yt-dlp {after} · up to date" if after == before else f"yt-dlp updated {before} → {after}")


def known_folder(name):
    """Windows' real Music / Downloads folder (follows OneDrive or moved folders), falling back to ~/Name."""
    ids = {"music": "{4BD8D571-6D19-48D3-BE97-422220080E43}", "downloads": "{374DE290-123F-4565-9164-39C4925E467B}"}
    fallback = os.path.join(os.path.expanduser("~"), name.capitalize())
    try:
        from ctypes import wintypes
        guid = ctypes.c_byte * 16
        g = (ctypes.c_byte * 16)()
        ole = ctypes.windll.ole32
        ole.CLSIDFromString(ctypes.c_wchar_p(ids[name]), ctypes.byref(g))
        out = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(out)) == 0:
            path = out.value
            ole.CoTaskMemFree(out)
            return path or fallback
    except Exception:
        pass
    return fallback


def load_settings():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_settings(d):
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(d, f)
    except OSError:
        pass


def fetch_youtube(kind, ident):
    if kind == "video":
        j = ytdlp_json(["--no-playlist", "https://www.youtube.com/watch?v=" + ident])
        title, artists = parse_youtube_title(j.get("title", ident), j.get("artist") or j.get("channel") or j.get("uploader"))
        if j.get("track"):
            title = clean_title(j["track"], [j.get("artist", "")])
            artists = dedupe((j.get("artist") or "").split(",")) or artists
        t = Track(title, artists, j.get("duration") or 0, j.get("thumbnail") or yt_thumb(ident), yt_id=ident)
        return Collection("youtube", "video", t.title, t.artist_str, t.cover_url, [t])
    j = ytdlp_json(["--flat-playlist", "https://www.youtube.com/playlist?list=" + ident])
    tracks = []
    for i, en in enumerate(j.get("entries") or [], 1):
        if not en or not en.get("id") or en.get("title") in ("[Private video]", "[Deleted video]"):
            continue
        title, artists = parse_youtube_title(en.get("title", ""), en.get("uploader") or en.get("channel"))
        thumbs = en.get("thumbnails") or []
        tracks.append(Track(title, artists, en.get("duration") or 0,
                            (thumbs[-1]["url"].split("?")[0] if thumbs else f"https://i.ytimg.com/vi/{en['id']}/hqdefault.jpg"),
                            yt_id=en["id"]))
    if not tracks:
        raise RuntimeError("Playlist is empty or private.")
    return Collection("youtube", "playlist", j.get("title") or "YouTube playlist",
                      j.get("uploader") or j.get("channel") or "", tracks[0].cover_url, tracks)


# ───────────────────────────── images ─────────────────────────────
def square(img, size):
    w, h = img.size
    s = min(w, h)
    img = img.crop(((w - s) // 2, (h - s) // 2, (w + s) // 2, (h + s) // 2))
    return img.resize((size, size), Image.LANCZOS)


def load_image(url, size):
    img = Image.open(io.BytesIO(http_get(url))).convert("RGB")
    return square(img, size)


def rounded(img, radius):
    if not STYLE["round"]:
        radius = 0
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, *img.size), radius, fill=255)
    out = img.convert("RGBA")
    out.putalpha(mask)
    return out


def make_icon(size=256):
    """App icon: cyan→violet tile with a white download arrow dropping into a tray (drawn at 1024, then downsampled)."""
    S = 1024
    grad = Image.new("RGB", (S, S))
    px = grad.load()
    c1, c2 = (32, 196, 255), (106, 61, 255)
    for y in range(S):
        for x in range(S):
            t = (x + y) / (2 * S - 2)
            px[x, y] = tuple(int(a + (b - a) * t) for a, b in zip(c1, c2))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, S - 1, S - 1), 230, fill=255)
    img = grad.convert("RGBA")
    img.putalpha(mask)
    shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    w = (255, 255, 255, 255)

    def shapes(d, off=0, col=w):
        d.rounded_rectangle((452, 170 + off, 572, 500 + off), 40, fill=col)                     # shaft
        d.polygon([(270, 470 + off), (754, 470 + off), (512, 760 + off)], fill=col)             # head
        d.rounded_rectangle((230, 820 + off, 794, 890 + off), 35, fill=col)                     # tray base
        d.rounded_rectangle((230, 690 + off, 300, 890 + off), 35, fill=col)                     # tray sides
        d.rounded_rectangle((724, 690 + off, 794, 890 + off), 35, fill=col)
    shapes(sd, 26, (20, 10, 90, 90))                                                           # soft drop shadow
    from PIL import ImageFilter
    img = Image.alpha_composite(img, shadow.filter(ImageFilter.GaussianBlur(22)))
    shapes(ImageDraw.Draw(img))
    return img.resize((size, size), Image.LANCZOS)


BRAND = "Marti corp."


def asset(name):
    """Bundled file (works from source and from the PyInstaller .exe)."""
    return os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), name)


_logo_cache = {}
EGG = False        # easter-egg mode: swaps logo / icon / tab labels (see App.egg_click)


def logo_image(size, radius=0):
    """The Marti corp. logo as a square RGBA image, or None if logo.png is missing."""
    key = (size, radius, STYLE["classic"], EGG)
    if key not in _logo_cache:
        try:
            img = Image.open(asset("egg_logo.png" if EGG else "logo.png")).convert("RGBA")      # transparent background is kept as-is
            img.thumbnail((size, size), Image.LANCZOS)
            _logo_cache[key] = img
        except Exception:
            _logo_cache[key] = None
    return _logo_cache[key]


def placeholder(size, color=None, radius=8):
    return rounded(Image.new("RGB", (size, size), color or ("#c8c8c8" if STYLE["classic"] else CARD2)), radius)


# ───────────────────────────── widgets ─────────────────────────────
class Btn(tk.Label):
    """Flat button with hover state."""

    def __init__(self, master, text, command, kind="ghost", **kw):
        self.kind, self.command, self.enabled, self.active = kind, command, True, False
        weight, size = STYLE["btn_font"]
        extra = dict(relief="raised", bd=2) if STYLE["classic"] else {}
        pad = (kw.pop("padx", 16), kw.pop("pady", 8))
        if STYLE["classic"]:
            pad = (max(6, pad[0] // 2), max(2, pad[1] // 3))
        super().__init__(master, text=text, font=(FONT, size, "bold" if kind == "primary" and STYLE["classic"] else weight),
                         cursor="hand2", padx=pad[0], pady=pad[1], **extra, **kw)
        self.accent = PURPLE
        self.bind("<Enter>", lambda e: self.paint(True))
        self.bind("<Leave>", lambda e: self.paint(False))
        self.bind("<Button-1>", self._press)
        self.bind("<ButtonRelease-1>",
                  lambda e: STYLE["classic"] and self.config(relief="sunken" if self.active else "raised"))
        self.paint(False)

    def _press(self, e):
        if STYLE["classic"] and self.enabled:
            self.config(relief="sunken")
        if self.enabled and self.command:
            self.command()

    def set_active(self, on):
        """Toggle-style highlight (used by the folder preset chips)."""
        self.active = on
        self.paint(False)

    def paint(self, hover):
        if STYLE["classic"]:
            face = "#e4e0d8" if hover and self.enabled else "#d4d0c8"
            if self.active:
                self.config(bg="#ffffff", fg="#000000", relief="sunken")
                return
            self.config(bg=face, fg="#808080" if not self.enabled else "#000000",
                        cursor="hand2" if self.enabled else "arrow", relief="raised")
            return
        if self.active:
            self.config(bg=self.accent, fg="#06080b", cursor="hand2")
        elif not self.enabled:
            self.config(bg=CARD2, fg=DIM, cursor="arrow")
        elif self.kind == "primary":
            self.config(bg=self.accent if not hover else self._lighten(self.accent), fg="#06080b", cursor="hand2")
        elif self.kind == "danger":
            self.config(bg="#3a1d22" if not hover else "#512830", fg="#ff8c97", cursor="hand2")
        else:
            self.config(bg=CARD2 if not hover else BORDER, fg=TEXT, cursor="hand2")

    @staticmethod
    def _lighten(c):
        r, g, b = (int(c[i:i + 2], 16) for i in (1, 3, 5))
        return "#%02x%02x%02x" % tuple(min(255, int(v + (255 - v) * 0.2)) for v in (r, g, b))

    def set_accent(self, c):
        self.accent = c
        self.paint(False)

    def set_enabled(self, on):
        self.enabled = on
        self.paint(False)


class Bar(tk.Frame):
    def __init__(self, master, height=4, bg=None, color=None, thick=False):
        bg = BORDER if bg is None else bg
        extra = {}
        if STYLE["classic"] and thick:
            height, bg, extra = STYLE["bar_h"], "#ffffff", dict(relief="sunken", bd=2)
        elif STYLE["classic"]:
            bg = "#e8e8e8"
        super().__init__(master, bg=bg, height=height, **extra)
        self.fill = tk.Frame(self, bg=color or PURPLE)

    def set(self, frac, color=None):
        if color:
            self.fill.config(bg=color)
        if frac <= 0.001:
            self.fill.place_forget()
        else:
            self.fill.place(x=0, y=0, relheight=1, relwidth=min(1, frac))


class Dialog(tk.Toplevel):
    """Message box drawn in the app's current theme (modern dark or classic grey)."""
    KINDS = {"error": ("✕", "RED"), "warn": ("!", "AMBER"), "info": ("i", None), "question": ("?", None)}

    def __init__(self, app, kind, title, message, buttons):
        super().__init__(app)
        self.result = buttons[-1]
        cl = STYLE["classic"]
        self.withdraw()
        self.title(title)
        self.configure(bg=BG)
        self.resizable(False, False)
        self.transient(app)
        try:
            self.iconphoto(False, *app.icon_imgs)
        except tk.TclError:
            pass
        glyph, colname = self.KINDS[kind]
        color = globals()[colname] if colname else app.accent

        outer = tk.Frame(self, bg=BG, highlightthickness=0 if cl else 1, highlightbackground=BORDER)
        outer.pack(fill="both", expand=True)
        body = tk.Frame(outer, bg=BG)
        body.pack(fill="both", expand=True, padx=app.px(20), pady=(app.px(18), app.px(12)))

        if cl:      # square badge like the old system icons
            badge = tk.Label(body, text=glyph, font=(FONT, 16, "bold"), fg="#ffffff", bg=color, width=2)
        else:
            badge = tk.Label(body, text=glyph, font=(FONT, 15, "bold"), fg="#06080b", bg=color, width=2)
        badge.pack(side="left", anchor="n", padx=(0, app.px(16)), ipady=app.px(4))
        text = tk.Frame(body, bg=BG)
        text.pack(side="left", fill="both", expand=True)
        tk.Label(text, text=title, font=(FONT, 9 if cl else 12, "bold"), fg=TEXT, bg=BG, anchor="w",
                 justify="left").pack(fill="x")
        msg = message if len(message) < 1500 else message[:1500] + "…"
        tk.Label(text, text=msg, font=(FONT, 9 if cl else 10), fg=TEXT if cl else MUTED, bg=BG, anchor="w",
                 justify="left", wraplength=app.px(440)).pack(fill="x", pady=(app.px(4 if cl else 8), 0))

        bar = tk.Frame(outer, bg=BG)
        bar.pack(fill="x", padx=app.px(20), pady=(0, app.px(16)))
        self.btns = []
        for i, label in enumerate(reversed(buttons)):
            primary = label == buttons[0]
            b = Btn(bar, label, lambda l=label: self.close(l), "primary" if primary else "ghost",
                    padx=app.px(20), pady=app.px(7))
            b.set_accent(color if kind != "error" else app.accent)
            b.pack(side="right", padx=(app.px(8), 0))
            self.btns.append(b)
        self.bind("<Return>", lambda e: self.close(buttons[0]))
        self.bind("<Escape>", lambda e: self.close(buttons[-1]))
        self.protocol("WM_DELETE_WINDOW", lambda: self.close(buttons[-1]))

        self.update_idletasks()
        w, h = self.winfo_reqwidth(), self.winfo_reqheight()
        x = app.winfo_rootx() + (app.winfo_width() - w) // 2
        y = app.winfo_rooty() + (app.winfo_height() - h) // 3
        self.geometry(f"+{max(0, x)}+{max(0, y)}")
        app.dark_titlebar(self)
        self.deiconify()
        self.lift()
        self.focus_force()
        self.grab_set()

    def close(self, label):
        self.result = label
        self.grab_release()
        self.destroy()


# ───────────────────────────── app ─────────────────────────────
class _EggMixin:
    """Easter egg: click the logo 10 times (each click within 2 s of the last) to toggle it."""
    _egg_n, _egg_t = 0, 0.0

    def egg_click(self, _e=None):
        now = time.time()
        self._egg_n = self._egg_n + 1 if now - self._egg_t < 2 else 1
        self._egg_t = now
        if self._egg_n >= 10:
            self._egg_n = 0
            try:
                self.brown = not getattr(self, "brown", False)     # also toggles the brown look
                globals()["EGG"] = self.brown
                if self.brown:
                    ic = Image.open(asset("egg_icon.png")).convert("RGBA")
                    self.icon_imgs = [ImageTk.PhotoImage(ic.resize((s, s), Image.LANCZOS)) for s in (256, 64, 32)]
                else:
                    self.icon_imgs = [ImageTk.PhotoImage(make_icon(s)) for s in (256, 64, 32)]
                self.iconphoto(True, *self.icon_imgs)
                self.restyle(force=True)
                self.title(f"{'Kaloqn' if self.brown else 'Downloader'} — {BRAND}")
                if self.brown:
                    self.kaloqn(self)
            except Exception:
                pass

    def kaloqn(self, w):
        """Easter egg: every text on screen becomes 'Kaloqn'."""
        for c in w.winfo_children():
            try:
                var = str(c.cget("textvariable"))
                if var:
                    c.setvar(var, "Kaloqn")
                elif str(c.cget("text")).strip() not in ("", "Kaloqn"):
                    c.config(text="Kaloqn")
            except tk.TclError:
                pass
            self.kaloqn(c)
        if w is self and self.brown:
            self.after(400, lambda: self.brown and self.kaloqn(self))      # catch texts that update later


class App(_EggMixin, tk.Tk):
    def __init__(self):
        super().__init__()
        self.cfg = load_settings()
        self.brown = False          # easter-egg look lasts until the app is closed (not saved)
        apply_theme("classic" if self.cfg.get("classic") else "modern")
        self.S = self.winfo_fpixels("1i") / 96
        self.title(f"Downloader — {BRAND}")
        self.geometry(f"{self.px(980)}x{self.px(760)}")
        self.minsize(self.px(820), self.px(600))
        self.configure(bg=BG)
        self.icon_imgs = [ImageTk.PhotoImage(make_icon(s)) for s in (256, 64, 32)]
        self.iconphoto(True, *self.icon_imgs)
        self.dark_titlebar()
        self.style_ttk()

        self.ui_q = queue.Queue()
        self.col = None
        self.accent = PURPLE
        self.stop_flag = threading.Event()
        self.procs, self.procs_lock = set(), threading.Lock()
        self.running = False
        self.loaded_url = ""
        self.debounce = None
        self.load_token = 0
        self.img_pool = ThreadPoolExecutor(6)
        self.primary_btns = []
        self.out_dir = ""
        COOKIES["browser"] = self.cfg.get("cookies", "None")
        self.root_frame = None
        self.tracked_vars()
        self.build()
        self.after(40, self.pump)
        if self.autoupd.get():
            self.after(800, self.run_update)
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.bind("<Control-v>", lambda e: None)

    # ── setup ──
    def px(self, n):
        return int(n * self.S)

    def tracked_vars(self):
        """Tk variables live for the whole session so the UI can be rebuilt (theme switch) without losing state."""
        self.url = tk.StringVar()
        self.url.trace_add("write", self.on_url_change)
        self.fmt = tk.StringVar(value="mp3")
        self.qual = tk.StringVar(value="Best")
        self.par = tk.StringVar(value="3")
        self.sub = tk.BooleanVar(value=True)
        self.folder = tk.StringVar(value=self.cfg.get("folder") or known_folder("music"))
        self.folder.trace_add("write", self.refresh_chips)
        self.cookie_var = tk.StringVar(value=COOKIES["browser"])
        self.autoupd = tk.BooleanVar(value=self.cfg.get("autoupdate", True))
        self.classic = tk.BooleanVar(value=bool(self.cfg.get("classic")))
        self.status = tk.StringVar(value="Ready")
        for v in (self.folder, self.cookie_var, self.autoupd, self.classic):
            v.trace_add("write", lambda *a: self.persist())
        self.classic.trace_add("write", lambda *a: self.after(30, self.restyle))

    def dialog(self, kind, title, message, buttons=("OK",)):
        d = Dialog(self, kind, title, message, list(buttons))
        self.wait_window(d)
        return d.result

    def info(self, title, msg):
        self.dialog("info", title, msg)

    def warn(self, title, msg):
        self.dialog("warn", title, msg)

    def error(self, title, msg):
        self.dialog("error", title, msg)

    def ask(self, title, msg, yes="Yes", no="No"):
        return self.dialog("question", title, msg, (yes, no)) == yes

    def dark_titlebar(self, win=None):
        win = win or self
        try:
            win.update()
            hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
            v = ctypes.c_int(0 if STYLE["classic"] else 1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(v), 4)
        except Exception:
            pass

    def style_ttk(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        field = "#ffffff" if STYLE["classic"] else CARD2
        s.configure("TCombobox", fieldbackground=field, background=CARD2, foreground=TEXT, arrowcolor=TEXT if STYLE["classic"] else MUTED,
                    bordercolor=BORDER, lightcolor=CARD2, darkcolor=CARD2, padding=3 if STYLE["classic"] else 6,
                    selectbackground=field, selectforeground=TEXT)
        s.map("TCombobox", fieldbackground=[("readonly", field)], foreground=[("readonly", TEXT)],
              background=[("active", "#e4e0d8" if STYLE["classic"] else BORDER)], arrowcolor=[("active", TEXT)])
        if STYLE["classic"]:
            s.configure("Vertical.TScrollbar", background="#d4d0c8", troughcolor="#ece9e2", bordercolor="#808080",
                        arrowcolor="#000000", lightcolor="#ffffff", darkcolor="#808080", gripcount=0, relief="raised")
            s.map("Vertical.TScrollbar", background=[("active", "#e4e0d8")])
        else:
            s.configure("Vertical.TScrollbar", background=BORDER, troughcolor=BG, bordercolor=BG, arrowcolor=BG,
                        lightcolor=BORDER, darkcolor=BORDER, gripcount=0, relief="flat")
            s.map("Vertical.TScrollbar", background=[("active", DIM)])
        self.option_add("*TCombobox*Listbox.background", field)
        self.option_add("*TCombobox*Listbox.foreground", TEXT)
        self.option_add("*TCombobox*Listbox.selectBackground", PURPLE)
        self.option_add("*TCombobox*Listbox.selectForeground", "#ffffff" if STYLE["classic"] else "#06080b")
        self.option_add("*TCombobox*Listbox.font", (FONT, 9 if STYLE["classic"] else 10))

    def label(self, master, text="", size=10, color=None, bold=False, bg=None, **kw):
        if STYLE["classic"] and size < 30:
            size = max(8, size - 1) if size < 14 else 12
        return tk.Label(master, text=text, font=(FONT, size, "bold" if bold else "normal"),
                        fg=TEXT if color is None else color,
                        bg=bg if bg is not None else master["bg"], **kw)

    # ── layout ──
    def build(self):
        cl = STYLE["classic"]
        pad = self.px(10 if cl else 22)
        root = tk.Frame(self, bg=BG)
        root.pack(fill="both", expand=True, padx=pad, pady=(self.px(10 if cl else 18), self.px(10 if cl else 14)))
        self.root_frame = root
        self.primary_btns = []

        # header
        head = tk.Frame(root, bg=BG)
        head.pack(fill="x")
        li = logo_image(self.px(42), self.px(9))
        self.logo_img = ImageTk.PhotoImage(li) if li else None
        self.logo = tk.Label(head, image=self.logo_img, bg=BG) if li else self.label(head, "⬇", 18, PURPLE, True)
        self.logo.pack(side="left", padx=(0, self.px(10)))
        self.logo.bind("<Button-1>", self.egg_click)
        tb = tk.Frame(head, bg=BG)
        tb.pack(side="left")
        self.label(tb, "Kaloqn" if self.brown else "Downloader", 16, TEXT, True).pack(anchor="w")
        self.label(tb, f"by {BRAND}", 8, DIM).pack(anchor="w")
        self.label(head, "  Spotify · YouTube · TikTok · Instagram · Facebook · Pinterest · Pornhub", 9, DIM).pack(
            side="left", pady=(self.px(6), 0))

        # mode tabs
        self.mode = getattr(self, "mode", "audio")
        self.saved = getattr(self, "saved", {"audio": ("mp3", "Best"), "video": ("mp4", "1080p"),
                                             "photo": ("Original", "—")})
        tabs = tk.Frame(head, bg=CARD, padx=self.px(4), pady=self.px(4))
        tabs.pack(side="right")
        self.tab_btns = {}
        names = (("audio", "Bad person"), ("video", "Bad person"), ("photo", "Bad person")) if EGG else (
            ("audio", "♪  Audio"), ("video", "▶  Video"), ("photo", "▣  Photo"))
        for key, text in names:
            b = tk.Label(tabs, text=text, font=(FONT, 9 if cl else 10, "normal" if cl else "bold"),
                         padx=self.px(10 if cl else 14), pady=self.px(3 if cl else 6), cursor="hand2",
                         bd=2 if cl else 0)
            b.pack(side="left")
            b.bind("<Button-1>", lambda e, k=key: self.set_mode(k))
            self.tab_btns[key] = b

        # link input
        box = tk.Frame(root, bg=CARD, highlightthickness=STYLE["hl"], highlightbackground=BORDER, highlightcolor=BORDER)
        box.pack(fill="x", pady=(self.px(8 if cl else 14), 0))
        self.input_box = box
        inner = tk.Frame(box, bg=CARD)
        inner.pack(fill="x", padx=self.px(8 if cl else 12), pady=self.px(6 if cl else 10))
        self.entry = tk.Entry(inner, textvariable=self.url, bg=ENTRY_BG, fg=TEXT, insertbackground=TEXT,
                              relief=STYLE["entry_relief"], bd=STYLE["entry_bd"],
                              font=(FONT, 10 if cl else 12), highlightthickness=0)
        self.entry.pack(side="left", fill="x", expand=True, ipady=self.px(3 if cl else 5))
        self.entry.bind("<FocusIn>", lambda e: self.input_box.config(highlightbackground=self.accent, highlightcolor=self.accent))
        self.entry.bind("<FocusOut>", lambda e: self.input_box.config(highlightbackground=BORDER))
        self.entry.bind("<Return>", lambda e: self.load(force=True))
        self.badge = self.label(inner, "", 9, MUTED, True, bg=CARD)
        self.badge.pack(side="left", padx=self.px(10))
        Btn(inner, "Paste", self.paste, padx=self.px(14), pady=self.px(6)).pack(side="left", padx=(0, self.px(6)))
        self.load_btn = Btn(inner, "Load", lambda: self.load(force=True), "primary", padx=self.px(18), pady=self.px(6))
        self.load_btn.pack(side="left")
        self.primary_btns.append(self.load_btn)
        self.hint = self.label(root, "Paste a link from Spotify, YouTube, TikTok, Instagram, Facebook, Pinterest or Pornhub — "
                                     "the type is detected automatically. Photo posts open in the Photo tab.", 9, DIM)
        self.hint.pack(anchor="w", pady=(self.px(6), 0))

        # collection card
        self.card = tk.Frame(root, bg=CARD, relief=STYLE["card_relief"], bd=2 if cl else 0)
        self.cover_lbl = tk.Label(self.card, bg=CARD)
        self.cover_lbl.pack(side="left", padx=self.px(14), pady=self.px(14))
        info = tk.Frame(self.card, bg=CARD)
        info.pack(side="left", fill="both", expand=True, pady=self.px(14))
        self.kind_lbl = self.label(info, "", 8, PURPLE, True, bg=CARD)
        self.kind_lbl.pack(anchor="w")
        self.title_lbl = self.label(info, "", 18, TEXT, True, bg=CARD, anchor="w", justify="left")
        self.title_lbl.pack(anchor="w", fill="x")
        self.sub_lbl = self.label(info, "", 10, MUTED, bg=CARD)
        self.sub_lbl.pack(anchor="w", pady=(2, 0))
        self.meta_lbl = self.label(info, "", 9, DIM, bg=CARD)
        self.meta_lbl.pack(anchor="w", pady=(self.px(6), 0))

        # options
        self.opts = tk.Frame(root, bg=BG)
        o = self.opts

        def combo(lbl, var, vals, w):
            f = tk.Frame(o, bg=BG)
            f.pack(side="left", padx=(0, self.px(12)))
            l = self.label(f, lbl, 8, DIM)
            l.pack(anchor="w")
            c = ttk.Combobox(f, textvariable=var, values=vals, width=w, state="readonly", font=(FONT, 9 if cl else 10))
            c.pack()
            return c, l
        self.fmt_cb, self.fmt_lbl = combo("FORMAT", self.fmt, AUDIO_FORMATS, 6)
        self.fmt_cb.bind("<<ComboboxSelected>>", lambda e: self.format_hint())
        self.qual_cb, self.qual_lbl = combo("QUALITY", self.qual, AUDIO_QUALITY, 7)
        combo("PARALLEL", self.par, ["1", "2", "3", "4", "6"], 4)
        cc, _ = combo("COOKIES", self.cookie_var, BROWSERS, 8)
        cc.bind("<<ComboboxSelected>>", lambda e: COOKIES.__setitem__("browser", self.cookie_var.get()))

        ff = tk.Frame(o, bg=BG)
        ff.pack(side="left", fill="x", expand=True)
        self.label(ff, "SAVE TO", 8, DIM).pack(anchor="w")
        row = tk.Frame(ff, bg=BG if cl else CARD2)
        row.pack(fill="x")
        tk.Entry(row, textvariable=self.folder, bg=ENTRY2_BG, fg=TEXT, insertbackground=TEXT,
                 relief=STYLE["entry_relief"], bd=STYLE["entry_bd"], font=(FONT, 9 if cl else 10),
                 highlightthickness=0).pack(side="left", fill="x", expand=True, ipady=self.px(3 if cl else 5),
                                            padx=(0 if cl else self.px(8), self.px(6) if cl else 0))
        # presets: Music · Downloads · pick any folder (the highlighted chip shows which one is in use)
        self.chips = {}
        for key, text, cmd in reversed((("music", "Music", lambda: self.folder.set(known_folder("music"))),
                                        ("downloads", "Downloads", lambda: self.folder.set(known_folder("downloads"))),
                                        ("pick", "Pick folder…", self.browse))):
            b = Btn(row, text, cmd, pady=self.px(4), padx=self.px(12))
            b.pack(side="right", padx=(self.px(4), 0))
            self.chips[key] = b
        self.refresh_chips()

        self.subchk = self.make_check(o, "Playlist subfolder", self.sub)
        self.subchk.pack(side="left", padx=(self.px(12), 0), pady=(self.px(14), 0))

        # list header
        self.list_head = tk.Frame(root, bg=BG)
        self.sel_lbl = self.label(self.list_head, "", 10, MUTED)
        self.sel_lbl.pack(side="left")
        self.fmt_hint = self.label(self.list_head, "", 9, DIM)
        self.fmt_hint.pack(side="left", padx=self.px(12))
        Btn(self.list_head, "Select none", lambda: self.select_all(False), padx=self.px(10), pady=self.px(3)).pack(side="right")
        Btn(self.list_head, "Select all", lambda: self.select_all(True), padx=self.px(10), pady=self.px(3)).pack(side="right", padx=self.px(6))

        # list
        self.list_wrap = tk.Frame(root, bg=LISTBG, relief="sunken" if cl else "flat", bd=2 if cl else 0)
        self.canvas = tk.Canvas(self.list_wrap, bg=LISTBG, highlightthickness=0)
        sb = ttk.Scrollbar(self.list_wrap, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=sb.set)
        self.inner = tk.Frame(self.canvas, bg=LISTBG)
        self.win = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.win, width=e.width))
        sb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.list_wrap.bind("<Enter>", lambda e: self.bind_all("<MouseWheel>", self.wheel))
        self.list_wrap.bind("<Leave>", lambda e: self.unbind_all("<MouseWheel>"))

        # empty state
        self.empty = tk.Frame(root, bg=BG)
        big = logo_image(self.px(150), self.px(16))
        self.empty_logo = ImageTk.PhotoImage(big) if big else None
        if big:
            big_lbl = tk.Label(self.empty, image=self.empty_logo, bg=BG)
            big_lbl.pack(pady=(self.px(24), self.px(10)))
            big_lbl.bind("<Button-1>", self.egg_click)
        else:
            self.label(self.empty, "♪", 54, BORDER).pack(pady=(self.px(60), 0))
        self.label(self.empty, "Paste a link to get started", 14, MUTED, True).pack()
        self.label(self.empty, "Songs from Spotify are matched on YouTube and saved with the original album cover.",
                   10, DIM).pack(pady=(6, 0))
        self.label(self.empty, f"© {BRAND}", 9, DIM).pack(pady=(self.px(14), 0))
        self.empty.pack(fill="both", expand=True)

        # footer
        self.footer = tk.Frame(root, bg=BG)
        self.footer.pack(fill="x", side="bottom", pady=(self.px(10), 0))
        self.overall = Bar(self.footer, 6, CARD2, PURPLE, thick=True)
        self.overall.pack(fill="x")
        fr = tk.Frame(self.footer, bg=BG)
        fr.pack(fill="x", pady=(self.px(6 if cl else 10), 0))
        tk.Label(fr, textvariable=self.status, font=(FONT, 9 if cl else 10), fg=MUTED, bg=BG, anchor="w").pack(side="left")
        self.dl_btn = Btn(fr, "Download", self.start, "primary", padx=self.px(24), pady=self.px(10))
        self.dl_btn.pack(side="right")
        self.upd_lbl = self.label(fr, "", 9, DIM, cursor="hand2")
        self.upd_lbl.pack(side="right", padx=(0, self.px(14)))
        self.upd_lbl.bind("<Button-1>", lambda e: self.run_update())
        self.upd_chk = self.make_check(fr, "Auto-update yt-dlp", self.autoupd)
        self.upd_chk.pack(side="right", padx=(0, self.px(12)))
        self.cls_chk = self.make_check(fr, "Classic UI", self.classic)
        self.cls_chk.pack(side="right", padx=(0, self.px(12)))
        self.primary_btns.append(self.dl_btn)
        self.dl_btn.set_enabled(False)
        self.paint_tabs()
        self.stop_btn = Btn(fr, "Stop", self.stop, "danger", pady=self.px(10))
        self.open_btn = Btn(fr, "Open folder", self.open_folder, pady=self.px(10))
        self.open_btn.pack(side="right", padx=self.px(8))
        self.open_btn.pack_forget()

    def make_check(self, master, text, var):
        f = tk.Frame(master, bg=BG, cursor="hand2")
        cl = STYLE["classic"]
        box = tk.Label(f, font=(FONT, 11 if cl else 12), bg=BG, fg=self.accent, cursor="hand2")
        box.pack(side="left")
        tk.Label(f, text=" " + text, font=(FONT, 9 if cl else 10), bg=BG, fg=TEXT, cursor="hand2").pack(side="left")

        def paint(*_):
            try:
                box.config(text="☑" if var.get() else "☐", fg=self.accent if var.get() else MUTED)
            except tk.TclError:      # widget was destroyed by a theme rebuild
                pass
        var.trace_add("write", paint)
        paint()
        for w in (f, *f.winfo_children()):
            w.bind("<Button-1>", lambda e: var.set(not var.get()))
        f.paint = paint
        return f

    # ── ui thread plumbing ──
    def ui(self, fn, *a):
        self.ui_q.put((fn, a))

    def pump(self):
        try:
            while True:
                fn, a = self.ui_q.get_nowait()
                try:
                    fn(*a)
                except tk.TclError:
                    pass
        except queue.Empty:
            pass
        self.after(40, self.pump)

    def wheel(self, e):
        self.canvas.yview_scroll(int(-e.delta / 120) * 2, "units")

    # ── input handling ──
    def paste(self):
        try:
            txt = self.clipboard_get()
        except tk.TclError:
            return
        self.url.set(txt.strip())
        self.load(force=True)

    def browse(self):
        d = filedialog.askdirectory(initialdir=self.folder.get(), title="Choose where to save")
        if d:
            self.folder.set(os.path.normpath(d))

    def refresh_chips(self, *_):
        """Highlight Music / Downloads when the save folder is one of them, otherwise 'Pick folder…'."""
        chips = getattr(self, "chips", None)
        if not chips:
            return
        cur = os.path.normcase(os.path.normpath(self.folder.get().strip() or "."))
        match = next((k for k in ("music", "downloads") if os.path.normcase(os.path.normpath(known_folder(k))) == cur),
                     "pick")
        try:
            for k, b in chips.items():
                b.set_active(k == match)
        except tk.TclError:
            pass

    def set_accent(self, c):
        if STYLE["classic"]:
            c = PURPLE                      # one navy accent in the classic look
        self.accent = c
        for b in self.primary_btns:
            b.set_accent(c)
        self.logo.config(fg=c)
        self.paint_tabs()
        self.overall.fill.config(bg=c)
        self.kind_lbl.config(fg=c)
        self.subchk.paint()
        self.selopts_refresh()

    def selopts_refresh(self):
        for t in self.col.tracks if self.col else []:
            if t.row:
                t.row["chk"].config(fg=self.accent if t.selected else DIM)

    def on_url_change(self, *_, schedule=True):
        d = detect(self.url.get())
        if d:
            svc, kind, _ = d
            col = SERVICE_COLORS.get(svc, ORANGE)
            self.badge.config(text=f"● {svc.title()} {kind}", fg=TEXT if STYLE["classic"] else col)
            self.set_accent(col)
        elif self.url.get().strip():
            self.badge.config(text="Unrecognized link", fg=AMBER)
        else:
            self.badge.config(text="")
            self.set_accent(PURPLE)
        if self.debounce:
            self.after_cancel(self.debounce)
        if d and not self.running and schedule:
            self.debounce = self.after(500, self.load)

    def format_hint(self):
        f = self.fmt.get()
        if not self.col:
            return
        if self.mode == "photo":
            self.fmt_hint.config(text="'Original' keeps the file exactly as posted")
        elif self.mode == "video":
            self.fmt_hint.config(text="songs are matched to their music video" if self.col.service == "spotify" else "")
        else:
            self.fmt_hint.config(text="" if f in ("mp3", "m4a", "flac") else f"cover art can't be embedded in .{f}")

    def paint_tabs(self):
        for k, b in self.tab_btns.items():
            on = k == self.mode
            if STYLE["classic"]:
                b.config(bg="#ffffff" if on else "#d4d0c8", fg="#000000", relief="sunken" if on else "raised")
            else:
                b.config(bg=self.accent if on else CARD, fg="#06080b" if on else MUTED)

    def persist(self):
        save_settings({**self.cfg, "folder": self.folder.get(), "cookies": self.cookie_var.get(),
                       "autoupdate": self.autoupd.get(), "classic": self.classic.get()})

    def sync_mode_widgets(self):
        """Re-apply the per-tab combobox contents after the widgets were rebuilt."""
        v, ph = self.mode == "video", self.mode == "photo"
        self.fmt_cb.config(values=PHOTO_FORMATS if ph else VIDEO_FORMATS if v else AUDIO_FORMATS)
        self.qual_cb.config(values=["—"] if ph else VIDEO_QUALITY if v else AUDIO_QUALITY,
                            state="disabled" if ph else "readonly")
        self.fmt_lbl.config(text="CONTAINER" if v else "FORMAT")
        self.qual_lbl.config(text="RESOLUTION" if v else "QUALITY")

    def restyle(self, force=False):
        """Switch between the modern and classic look by rebuilding the widgets (state is kept)."""
        want = self.classic.get()
        if want == STYLE["classic"] and not force:
            return
        if self.running and force:
            return
        if self.running:
            self.info("Busy", "Finish or stop the current downloads before changing the look.")
            self.classic.set(STYLE["classic"])
            return
        upd = self.upd_lbl.cget("text")
        open_shown = self.open_btn.winfo_ismapped()
        geo = self.geometry()                 # keep size/position (the title-bar recolor can nudge the window)
        apply_theme("classic" if want else "brown" if getattr(self, "brown", False) else "modern")
        self.configure(bg=BG)
        self.style_ttk()
        self.dark_titlebar()
        self.geometry(geo)
        self.root_frame.destroy()
        for t in (self.col.tracks if self.col else []):      # their widgets are gone; show() makes new ones
            t.row = t.thumb = None
        self.build()
        self.sync_mode_widgets()
        self.upd_lbl.config(text=upd, fg=AMBER if upd.startswith("⚠") else MUTED)
        status = self.status.get()
        self.on_url_change(schedule=False)
        if self.col:
            self.show(self.col, self.load_token)
            for t in self.col.tracks:
                if t.status != "Queued" or t.pct:
                    c = GREEN if t.status.startswith(("Done", "Already")) else RED if t.status.startswith("Failed") else DIM
                    self.set_row(t, t.status, t.pct, c)
            self.status.set(status)
            if open_shown:
                self.open_btn.pack(side="right", padx=self.px(8))
        self.persist()

    def run_update(self):
        if getattr(self, "updating", False):
            return
        self.updating = True
        self.upd_lbl.config(text="checking yt-dlp…", fg=DIM)

        def work():
            try:
                ok, msg = update_ytdlp()
                if ok and not FROZEN and gallery_dl_available() and time.time() - self.cfg.get("gdl_checked", 0) > 86400:
                    pip_install("gallery-dl")
                    self.cfg["gdl_checked"] = time.time()
                    self.ui(self.persist)
            except Exception as ex:  # noqa
                ok, msg = False, f"update failed: {ex}"
            self.ui(self.update_done, ok, msg)
        threading.Thread(target=work, daemon=True).start()

    def update_done(self, ok, msg):
        self.updating = False
        self.upd_lbl.config(text=("✓ " if ok else "⚠ ") + msg, fg=MUTED if ok else AMBER)

    def set_mode(self, m, reload=True):
        if self.running or m == self.mode:
            return
        if m == "photo" and self.col and self.col.service not in SOCIAL:
            self.info("Photo tab", "The Photo tab works with Instagram, Facebook, Pinterest and TikTok links.")
            return
        self.saved[self.mode] = (self.fmt.get(), self.qual.get())
        self.mode = m
        v, ph = m == "video", m == "photo"
        self.fmt_cb.config(values=PHOTO_FORMATS if ph else VIDEO_FORMATS if v else AUDIO_FORMATS)
        self.qual_cb.config(values=["—"] if ph else VIDEO_QUALITY if v else AUDIO_QUALITY,
                            state="disabled" if ph else "readonly")
        f, q = self.saved[m]
        self.fmt.set(f)
        self.qual.set(q)
        self.fmt_lbl.config(text="CONTAINER" if v else "FORMAT")
        self.qual_lbl.config(text="RESOLUTION" if v else "QUALITY")
        self.paint_tabs()
        self.format_hint()
        # photo <-> video/audio need a different loader for social posts
        if reload and self.col and self.col.service in SOCIAL and ph != any(t.photo for t in self.col.tracks):
            self.load(force=True)
            return
        if self.col:
            for t in self.col.tracks:
                t.status, t.pct, t.error = "Queued", 0, ""
                self.set_row(t, "Queued", 0, DIM)
            self.overall.set(0)
            self.open_btn.pack_forget()
            self.status.set(f"Loaded “{self.col.title}”.")
            self.update_counts()

    # ── loading ──
    def load(self, force=False):
        url = self.url.get().strip()
        d = detect(url)
        if self.running:
            return
        if not d:
            if force:
                self.warn("Unrecognized link",
                          "That doesn't look like a link from Spotify, YouTube, TikTok, Instagram, Facebook, "
                          "Pinterest or Pornhub that points to a video, post, playlist or album.")
            return
        if url == self.loaded_url and not force:
            return
        self.loaded_url = url
        self.load_token += 1
        token = self.load_token
        self.status.set("Loading…")
        self.dl_btn.set_enabled(False)
        mode = self.mode
        if mode == "photo" and d[0] not in SOCIAL:      # photos only exist for the social sites
            mode = "audio"
            self.set_mode("audio", False)

        def work():
            svc = d[0]
            try:
                if svc == "spotify":
                    col = fetch_spotify(d[1], d[2])
                elif svc == "youtube":
                    col = fetch_youtube(d[1], d[2])
                elif svc in SOCIAL and mode == "photo":
                    col = fetch_photos(svc, d[1], d[2])
                else:
                    try:
                        col = fetch_generic(svc, d[1], d[2])
                    except Exception as first_err:
                        # no video there? it may be a photo post — try the photo loader
                        if svc not in SOCIAL or not gallery_dl_available():
                            raise
                        try:
                            col = fetch_photos(svc, d[1], d[2])
                        except Exception:
                            raise first_err
                        self.ui(self.show, col, token)
                        self.ui(self.set_mode, "photo", False)
                        return
                self.ui(self.show, col, token)
            except NeedGalleryDl:
                self.ui(self.offer_install, token)
            except Exception as ex:
                self.ui(self.load_failed, str(ex), token)
        threading.Thread(target=work, daemon=True).start()

    def offer_install(self, token):
        if token != self.load_token:
            return
        self.loaded_url = ""
        self.status.set("Photo downloads need gallery-dl.")
        if not self.ask("Install gallery-dl?",
                        "Downloading photos from Instagram / Facebook / Pinterest / TikTok uses the "
                        "gallery-dl tool, which isn't installed yet.\n\nInstall it now with pip?",
                        yes="Install", no="Not now"):
            return
        self.status.set("Installing gallery-dl…")

        def work():
            ok, msg = pip_install("gallery-dl")
            self.ui(self.install_done, ok, msg[0])
        threading.Thread(target=work, daemon=True).start()

    def install_done(self, ok, msg):
        if ok:
            self.status.set("gallery-dl installed.")
            self.load(force=True)
        else:
            self.status.set("Couldn't install gallery-dl.")
            self.error("Install failed", f"pip said:\n{msg}\n\nTry:  pip install gallery-dl")

    def load_failed(self, msg, token):
        if token != self.load_token:
            return
        self.loaded_url = ""
        self.status.set("Couldn't load that link.")
        self.error("Couldn't load that link", msg)

    def show(self, col, token):
        if token != self.load_token:
            return
        self.col = col
        self.empty.pack_forget()
        self.card.pack(fill="x", pady=(self.px(14), 0), before=self.footer)
        self.opts.pack(fill="x", pady=(self.px(14), 0), before=self.footer)
        self.list_head.pack(fill="x", pady=(self.px(14), self.px(6)), before=self.footer)
        self.list_wrap.pack(fill="both", expand=True, before=self.footer)
        self.hint.pack_forget()

        pretty = {"playlist": "PLAYLIST", "album": "ALBUM", "track": "SINGLE TRACK", "video": "VIDEO",
                  "post": "POST"}[col.kind]
        self.kind_lbl.config(text=f"{col.service.upper()} · {pretty}")
        self.title_lbl.config(text=col.title)
        self.sub_lbl.config(text=col.subtitle)
        total = sum(t.duration for t in col.tracks)
        is_photo = any(t.photo for t in col.tracks)
        noun = "photo" if is_photo else "track" if col.service in ("spotify", "youtube") else "item"
        self.meta_lbl.config(text=f"{len(col.tracks)} {noun}{'s' if len(col.tracks) != 1 else ''}"
                                  + (f" · {fmt_time(total)}" if total else ""))
        many = len(col.tracks) > 1
        self.sub.set(many)
        if not many:
            self.subchk.pack_forget()
        else:
            self.subchk.pack(side="left", padx=(self.px(12), 0), pady=(self.px(14), 0))
        self.format_hint()

        # header cover
        self.cover_img = ImageTk.PhotoImage(placeholder(self.px(96), CARD2, self.px(10)))
        self.cover_lbl.config(image=self.cover_img)
        if col.cover_url:
            self.img_pool.submit(self.load_header_cover, col.cover_url, token)

        # rows
        for w in self.inner.winfo_children():
            w.destroy()
        self.canvas.yview_moveto(0)
        self.ph = ImageTk.PhotoImage(placeholder(self.px(52)))
        for i, t in enumerate(col.tracks):
            self.make_row(i, t)
            self.img_pool.submit(self.load_row_thumb, t, token)
        self.update_counts()
        self.status.set(f"Loaded “{col.title}”.")
        self.overall.set(0)
        self.open_btn.pack_forget()
        self.after(50, lambda: self.canvas.configure(scrollregion=self.canvas.bbox("all")))

    def load_header_cover(self, url, token):
        try:
            img = rounded(load_image(url, self.px(96)), self.px(10))
            self.ui(self.set_header_cover, img, token)
        except Exception:
            pass

    def set_header_cover(self, img, token):
        if token == self.load_token:
            self.cover_img = ImageTk.PhotoImage(img)
            self.cover_lbl.config(image=self.cover_img)

    def load_row_thumb(self, t, token):
        try:
            if not t.cover_url and t.spotify_id:
                t.cover_url = spotify_oembed_cover(t.spotify_id)
            if t.cover_url:
                img = rounded(load_image(t.cover_url, self.px(52)), self.px(8))
                self.ui(self.set_row_thumb, t, img, token)
        except Exception:
            pass

    def set_row_thumb(self, t, img, token):
        if token == self.load_token and t.row:
            t.thumb = ImageTk.PhotoImage(img)
            t.row["img"].config(image=t.thumb)

    # ── rows ──
    def make_row(self, i, t):
        cl = STYLE["classic"]
        r = tk.Frame(self.inner, bg=ROWBG)
        r.pack(fill="x", pady=(0, 0 if cl else 3))
        chk = tk.Label(r, text="☑", font=(FONT, 11 if cl else 13), bg=ROWBG, fg=self.accent, cursor="hand2")
        chk.grid(row=0, column=0, padx=(self.px(8 if cl else 12), self.px(6)), pady=self.px(4 if cl else 8))
        chk.bind("<Button-1>", lambda e, t=t: self.toggle(t))
        img = tk.Label(r, image=self.ph, bg=ROWBG)
        img.grid(row=0, column=1, padx=(0, self.px(12)))
        txt = tk.Frame(r, bg=ROWBG)
        txt.grid(row=0, column=2, sticky="ew")
        title = tk.Label(txt, text=t.title, font=(FONT, 9 if cl else 11, "bold" if not cl else "normal"), fg=TEXT,
                         bg=ROWBG, anchor="w")
        title.pack(fill="x")
        sub = tk.Label(txt, text=t.artist_str + (f"   {fmt_time(t.duration)}" if t.duration else ""),
                       font=(FONT, 8 if cl else 9), fg=MUTED, bg=ROWBG, anchor="w")
        sub.pack(fill="x")
        st = tk.Label(r, text="Queued", font=(FONT, 8 if cl else 9, "normal" if cl else "bold"), fg=DIM, bg=ROWBG,
                      width=16, anchor="e")
        st.grid(row=0, column=3, padx=self.px(14))
        r.columnconfigure(2, weight=1)
        bar = Bar(r, 3, ROWBG, self.accent)
        bar.place(relx=0, rely=1, anchor="sw", relwidth=1)
        st.bind("<Button-1>", lambda e, t=t: self.show_error(t))
        t.row = dict(frame=r, chk=chk, img=img, status=st, bar=bar, title=title, sub=sub)

    def toggle(self, t):
        if self.running:
            return
        t.selected = not t.selected
        t.row["chk"].config(text="☑" if t.selected else "☐", fg=self.accent if t.selected else DIM)
        self.update_counts()

    def select_all(self, on):
        if self.running or not self.col:
            return
        for t in self.col.tracks:
            t.selected = on
            t.row["chk"].config(text="☑" if on else "☐", fg=self.accent if on else DIM)
        self.update_counts()

    def update_counts(self):
        if not self.col:
            return
        n = sum(1 for t in self.col.tracks if t.selected and not t.status.startswith(("Done", "Already")))
        self.sel_lbl.config(text=f"{sum(t.selected for t in self.col.tracks)} of {len(self.col.tracks)} selected")
        noun = {"video": "video", "photo": "photo"}.get(self.mode, "track")
        self.dl_btn.config(text=f"Download {n} {noun}{'s' if n != 1 else ''}" if n else "Download")
        self.dl_btn.set_enabled(n > 0 and not self.running)

    def set_row(self, t, status=None, pct=None, color=MUTED):
        if not t.row:
            return
        if status is not None:
            t.status = status
            t.row["status"].config(text=status, fg=color)
        if pct is not None:
            t.pct = pct
            t.row["bar"].set(pct / 100, color if color in (GREEN, RED) else self.accent)

    def show_error(self, t):
        if t.error:
            self.error("Why it failed", f"{t.artist_str} – {t.title}\n\n{t.error}")

    # ── downloading ──
    def start(self):
        if self.running or not self.col:
            return
        todo = [t for t in self.col.tracks if t.selected and not t.status.startswith(("Done", "Already"))]
        if not todo:
            return
        out = self.folder.get().strip() or os.path.join(os.path.expanduser("~"), "Music")
        if self.sub.get() and len(self.col.tracks) > 1:
            out = os.path.join(out, safe(self.col.title))
        try:
            os.makedirs(out, exist_ok=True)
        except OSError as ex:
            self.error("Can't create folder", str(ex))
            return
        self.out_dir = out
        self.stop_flag.clear()
        self.running = True
        self.dl_btn.set_enabled(False)
        self.load_btn.set_enabled(False)
        self.open_btn.pack_forget()
        self.stop_btn.pack(side="right", padx=self.px(8))
        for t in todo:
            t.error = ""
            self.set_row(t, "Queued", 0, DIM)
        self.stats = dict(done=0, fail=0, skip=0, total=len(todo))
        self.todo = todo
        q = queue.Queue()
        for t in todo:
            q.put(t)
        n = max(1, int(self.par.get()))
        self.active = n
        self.lock = threading.Lock()
        for _ in range(n):
            threading.Thread(target=self.worker, args=(q, out, self.fmt.get(), self.qual.get(), self.mode),
                             daemon=True).start()
        self.refresh_progress()

    def worker(self, q, out, fmt, qual, mode="audio"):
        while not self.stop_flag.is_set():
            try:
                t = q.get_nowait()
            except queue.Empty:
                break
            try:
                res = (self.process_photo if mode == "photo" else
                       self.process_video if mode == "video" else self.process)(t, out, fmt, qual)
            except Exception as ex:  # noqa
                t.error = str(ex)
                res = "fail"
            with self.lock:
                self.stats[res] += 1
            if res == "done":
                self.ui(self.set_row, t, "Done ✓", 100, GREEN)
            elif res == "skip":
                self.ui(self.set_row, t, "Already saved", 100, GREEN)
                t.status = "Done"
            elif self.stop_flag.is_set():
                self.ui(self.set_row, t, "Stopped", 0, DIM)
            else:
                self.ui(self.set_row, t, "Failed ✗ (click)", 0, RED)
            self.ui(self.refresh_progress)
        with self.lock:
            self.active -= 1
            last = self.active == 0
        if last:
            self.ui(self.finish)

    def run_proc(self, cmd, on_line=None):
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                             errors="replace", creationflags=NOWIN)
        with self.procs_lock:
            self.procs.add(p)
        tail = []
        try:
            for line in p.stdout:
                line = line.rstrip()
                tail.append(line)
                del tail[:-8]
                if on_line:
                    on_line(line)
            p.wait()
        finally:
            with self.procs_lock:
                self.procs.discard(p)
        return p.returncode, "\n".join(tail)

    def find_on_youtube(self, t, video=False):
        """Search YouTube and pick the candidate whose length best matches the Spotify track."""
        q = f"{t.artists[0] if t.artists else ''} {t.title}".strip()
        j = ytdlp_json(["--flat-playlist", f"ytsearch6:{q} {'official music video' if video else 'audio'}"])
        best, best_score = None, 1e9
        bad = ("live", "cover", "remix", "karaoke", "instrumental", "reaction", "slowed", "sped up", "8d", "nightcore", "tutorial")
        if video:
            bad += ("lyrics", "lyric", "audio", "visualizer")
        for en in j.get("entries") or []:
            if not en or not en.get("id"):
                continue
            title = (en.get("title") or "").lower()
            score = abs((en.get("duration") or 0) - t.duration) if t.duration and en.get("duration") else 15
            score += sum(25 for w in bad if re.search(rf"\b{w}\b", title) and w not in t.title.lower())
            chan = (en.get("uploader") or en.get("channel") or "").lower()
            if video and "official" in title:
                score -= 6
            elif not video and "topic" in chan:
                score -= 6
            elif video and "topic" in chan:
                score += 30        # auto-generated "Topic" uploads are audio-only art tracks
            if t.artists and t.artists[0].lower() in (title + " " + (en.get("uploader") or "").lower()):
                score -= 3
            if score < best_score:
                best, best_score = en["id"], score
        if not best:
            raise RuntimeError("No YouTube match found.")
        return best

    def cover_file(self, t, tmpbase):
        url = t.cover_url
        if not url and t.spotify_id:
            url = t.cover_url = spotify_oembed_cover(t.spotify_id)
        if not url:
            return None
        cands = [url]
        if "maxresdefault" in url:
            cands.append(url.replace("maxresdefault", "hqdefault"))
        for c in cands:
            try:
                img = Image.open(io.BytesIO(http_get(c))).convert("RGB")
                if img.width > img.height * 1.2:     # YouTube frames: crop to square
                    img = square(img, min(img.height, 800))
                path = tmpbase + "_cover.jpg"
                img.save(path, "JPEG", quality=93)
                return path
            except Exception:
                continue
        return None

    def process(self, t, out, fmt, qual):
        final = os.path.join(out, t.filename + "." + fmt)
        if os.path.exists(final):
            return "skip"
        base = os.path.join(out, f".part_{os.getpid()}_{id(t) & 0xffff}")
        temps = []
        try:
            if not t.yt_id and not t.url:
                self.ui(self.set_row, t, "Searching…", 0, self.accent)
                t.yt_id = self.find_on_youtube(t)
            if self.stop_flag.is_set():
                return "fail"
            self.ui(self.set_row, t, "Downloading…", 0, self.accent)

            def on_line(line):
                m = re.search(r"PROG:\s*([\d.]+)%", line)
                if m:
                    p = float(m.group(1))
                    self.ui(self.set_row, t, f"Downloading {p:.0f}%", p * 0.9, self.accent)
                elif "[ExtractAudio]" in line or "[Fixup" in line:
                    self.ui(self.set_row, t, "Converting…", 92, self.accent)
            cmd = ["yt-dlp", *site_args(t.url), t.url or "https://www.youtube.com/watch?v=" + t.yt_id,
                   "--no-playlist", "-f", "bestaudio/best",
                   "-x", "--audio-format", fmt, "--newline", "--no-warnings", "--no-mtime",
                   "--progress-template", "download:PROG:%(progress._percent_str)s",
                   "-o", base + ".%(ext)s"]
            if qual != "Best":
                cmd += ["--audio-quality", qual.upper()]
            else:
                cmd += ["--audio-quality", "0"]
            rc, tail = self.run_proc(cmd, on_line)
            src = base + "." + fmt
            temps.append(src)
            if self.stop_flag.is_set():
                return "fail"
            if rc != 0 or not os.path.exists(src):
                raise RuntimeError(tail or "yt-dlp failed.")

            self.ui(self.set_row, t, "Tagging…", 95, self.accent)
            cover = self.cover_file(t, base) if fmt in ("mp3", "m4a", "flac") else None
            if cover:
                temps.append(cover)
            tmp_out = base + "_t." + fmt
            temps.append(tmp_out)
            meta = ["-map_metadata", "-1", "-metadata", f"title={t.title}", "-metadata", f"artist={t.artist_str}"]
            if t.album:
                meta += ["-metadata", f"album={t.album}"]
            if t.num:
                meta += ["-metadata", f"track={t.num}/{t.total}"]
            ok = False
            if cover:
                cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", src, "-i", cover, "-map", "0:a", "-map", "1:v",
                       "-c", "copy", *meta]
                if fmt == "mp3":
                    cmd += ["-id3v2_version", "3", "-metadata:s:v", "title=Album cover",
                            "-metadata:s:v", "comment=Cover (front)"]
                else:
                    cmd += ["-disposition:v:0", "attached_pic"]
                ok = self.run_proc(cmd + [tmp_out])[0] == 0 and os.path.exists(tmp_out)
            if not ok:
                cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", src, "-map", "0:a", "-c", "copy", *meta, tmp_out]
                ok = self.run_proc(cmd)[0] == 0 and os.path.exists(tmp_out)
            os.replace(tmp_out if ok else src, final)
            return "done"
        finally:
            for f in temps:
                try:
                    os.remove(f)
                except OSError:
                    pass

    def process_photo(self, t, out, fmt, qual=None):
        src_ext = os.path.splitext(urllib.parse.urlparse(t.url).path)[1].lstrip(".").lower() or "jpg"
        ext = src_ext if fmt == "Original" else fmt
        final = os.path.join(out, t.filename + "." + ext)
        if os.path.exists(final):
            return "skip"
        tmp = os.path.join(out, f".part_{os.getpid()}_{id(t) & 0xffff}.{src_ext}")
        tmp2 = tmp + "." + ext
        try:
            self.ui(self.set_row, t, "Downloading…", 0, self.accent)
            host = urllib.parse.urlparse(t.url).hostname or ""
            ref = "https://" + ".".join(host.split(".")[-2:]) + "/"
            req = urllib.request.Request(t.url, headers={"User-Agent": UA, "Referer": ref})
            with urllib.request.urlopen(req, timeout=30, context=ssl_ctx()) as r, open(tmp, "wb") as f:
                total = int(r.headers.get("Content-Length") or 0)
                got = 0
                while True:
                    if self.stop_flag.is_set():
                        return "fail"
                    chunk = r.read(65536)
                    if not chunk:
                        break
                    f.write(chunk)
                    got += len(chunk)
                    if total:
                        p = got * 100 / total
                        self.ui(self.set_row, t, f"Downloading {p:.0f}%", p * 0.95, self.accent)
            if ext != src_ext:
                self.ui(self.set_row, t, "Converting…", 96, self.accent)
                img = Image.open(tmp)
                if ext in ("jpg", "jpeg", "bmp") and img.mode not in ("RGB", "L"):
                    img = img.convert("RGB")
                img.save(tmp2, {"jpg": "JPEG"}.get(ext, ext.upper()), **({"quality": 95} if ext in ("jpg", "webp") else {}))
                os.replace(tmp2, final)
            else:
                os.replace(tmp, final)
            return "done"
        finally:
            for f in (tmp, tmp2):
                try:
                    os.remove(f)
                except OSError:
                    pass

    def process_video(self, t, out, fmt, qual):
        final = os.path.join(out, t.filename + "." + fmt)
        if os.path.exists(final):
            return "skip"
        base = os.path.join(out, f".part_{os.getpid()}_{id(t) & 0xffff}")
        temps = [base + "." + fmt, base + "_t." + fmt]
        try:
            vid = t.yt_video or (t.yt_id if not t.spotify_id else "")
            if not vid and not t.url:
                self.ui(self.set_row, t, "Searching…", 0, self.accent)
                vid = t.yt_video = self.find_on_youtube(t, video=True)
            if self.stop_flag.is_set():
                return "fail"
            self.ui(self.set_row, t, "Downloading…", 0, self.accent)
            streams = [0]

            def on_line(line):
                if "[download] Destination:" in line:
                    streams[0] += 1
                m = re.search(r"PROG:\s*([\d.]+)%", line)
                if m:
                    p = float(m.group(1))
                    overall = min(90, (max(streams[0], 1) - 1) * 45 + p * 0.45)
                    self.ui(self.set_row, t, f"Downloading {overall / 0.9:.0f}%", overall, self.accent)
                elif "[Merger]" in line or "[VideoRemuxer]" in line:
                    self.ui(self.set_row, t, "Merging…", 93, self.accent)
            h = re.sub(r"\D", "", qual)
            sort = f"res:{h}" if h else "res"
            if fmt == "mp4":
                sort += ",vcodec:h264,acodec:m4a"      # H.264 plays everywhere; AV1 only when it's all there is
            elif fmt == "webm":
                sort += ",vcodec:vp9,acodec:opus"
            cmd = ["yt-dlp", *site_args(t.url), t.url or "https://www.youtube.com/watch?v=" + vid,
                   "--no-playlist",
                   "-f", f"bv*[height<={h}]+ba/b[height<={h}]" if h else "bv*+ba/b",
                   "-S", sort, "--merge-output-format", fmt, "--newline", "--no-warnings", "--no-mtime",
                   "--progress-template", "download:PROG:%(progress._percent_str)s", "-o", base + ".%(ext)s"]
            rc, tail = self.run_proc(cmd, on_line)
            src = base + "." + fmt
            if self.stop_flag.is_set():
                return "fail"
            if rc != 0 or not os.path.exists(src):
                raise RuntimeError(tail or "yt-dlp failed.")
            self.ui(self.set_row, t, "Tagging…", 96, self.accent)
            ok = False
            if t.artists or t.title:
                cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", src, "-map", "0", "-c", "copy",
                       "-metadata", f"title={t.title}", "-metadata", f"artist={t.artist_str}", temps[1]]
                ok = self.run_proc(cmd)[0] == 0 and os.path.exists(temps[1])
            os.replace(temps[1] if ok else src, final)
            return "done"
        finally:
            for f in temps:
                try:
                    os.remove(f)
                except OSError:
                    pass

    def refresh_progress(self):
        if not self.col or not getattr(self, "todo", None):
            return
        total = len(self.todo)
        part = sum(t.pct / 100 for t in self.todo)
        self.overall.set(part / total)
        s = self.stats
        extra = f" · {s['fail']} failed" if s["fail"] else ""
        self.status.set(f"{s['done'] + s['skip']} of {total} done{extra}")

    def stop(self):
        self.stop_flag.set()
        self.status.set("Stopping…")
        with self.procs_lock:
            for p in list(self.procs):
                try:
                    p.terminate()
                except OSError:
                    pass

    def finish(self):
        self.running = False
        self.stop_btn.pack_forget()
        self.load_btn.set_enabled(True)
        s = self.stats
        bits = [f"{s['done']} downloaded"]
        if s["skip"]:
            bits.append(f"{s['skip']} already existed")
        if s["fail"]:
            bits.append(f"{s['fail']} failed")
        self.status.set(("Stopped — " if self.stop_flag.is_set() else "Finished — ") + ", ".join(bits))
        self.overall.set(sum(t.pct for t in self.todo) / 100 / len(self.todo))
        self.open_btn.pack(side="right", padx=self.px(8))
        self.update_counts()
        if s["fail"]:
            self.dl_btn.config(text=f"Retry {s['fail']} failed")

    def open_folder(self):
        if self.out_dir and os.path.isdir(self.out_dir):
            os.startfile(self.out_dir)

    def on_close(self):
        self.stop_flag.set()
        self.stop()
        self.destroy()
        os._exit(0)


def extend_path():
    """Tools the installer downloads (yt-dlp, ffmpeg) live in %LOCALAPPDATA%\\Downloader\\bin; use them as a fallback."""
    bin_dir = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Downloader", "bin")
    if os.path.isdir(bin_dir):
        os.environ["PATH"] = os.environ.get("PATH", "") + os.pathsep + bin_dir


if __name__ == "__main__":
    extend_path()
    if len(sys.argv) > 1 and sys.argv[1] == "--gallery-dl":      # helper mode used by the packaged .exe
        import gallery_dl
        sys.argv = ["gallery-dl", *sys.argv[2:]]
        sys.exit(gallery_dl.main())
    if "--make-icon" in sys.argv:       # writes icon.ico next to the script (for shortcuts / packaging)
        make_icon(256).save(os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.ico"),
                            sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
        sys.exit(0)
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Downloader.App")  # own taskbar icon
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    probe_ssl()
    App().mainloop()
