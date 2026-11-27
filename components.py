"""The outside tools the app runs: yt-dlp (downloads), ffmpeg (converts) and deno (lets yt-dlp
solve YouTube's JavaScript checks).

The app keeps its own copies in a tools folder so the same build works on any Linux or Windows
PC, and so Update can replace them without admin rights. If a tool isn't in that folder, a copy
installed on the system (on PATH, e.g. `sudo apt install ffmpeg`) is used instead.
"""
import os
import platform
import shutil
import ssl
import stat
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile

from PySide6.QtCore import QThread, Signal

WINDOWS = sys.platform == "win32"
EXE = ".exe" if WINDOWS else ""
ARM = platform.machine().lower() in ("aarch64", "arm64")

GH = "https://github.com"
if WINDOWS:
    URLS = {
        "yt-dlp": f"{GH}/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe",
        "ffmpeg": f"{GH}/yt-dlp/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip",
        "deno": f"{GH}/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip",
    }
else:
    URLS = {
        "yt-dlp": f"{GH}/yt-dlp/yt-dlp/releases/latest/download/yt-dlp_linux" + ("_aarch64" if ARM else ""),
        "ffmpeg": f"{GH}/yt-dlp/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-"
                  + ("linuxarm64" if ARM else "linux64") + "-gpl.tar.xz",
        "deno": f"{GH}/denoland/deno/releases/latest/download/deno-"
                + ("aarch64" if ARM else "x86_64") + "-unknown-linux-gnu.zip",
    }

NAMES = ["yt-dlp", "ffmpeg", "deno"]
PURPOSE = {"yt-dlp": "Downloads the videos", "ffmpeg": "Merges, converts and tags files",
           "deno": "Needed by yt-dlp for YouTube"}
# the programs each download provides
PROGRAMS = {"yt-dlp": ["yt-dlp"], "ffmpeg": ["ffmpeg", "ffprobe"], "deno": ["deno"]}


def tools_dir():
    if WINDOWS:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        path = os.path.join(base, "VideoDownloader", "tools")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
        path = os.path.join(base, "VideoDownloader", "tools")
    os.makedirs(path, exist_ok=True)
    return path


def find(program):
    """(path, where) for a program: the app's own copy first, then the system's. ("", "") if neither."""
    own = os.path.join(tools_dir(), program + EXE)
    if os.path.isfile(own):
        return own, "app"
    found = shutil.which(program)
    return (found, "system") if found else ("", "")


def _hidden():
    """subprocess options that keep a console window from flashing up on Windows."""
    if WINDOWS:
        return {"creationflags": 0x08000000}       # CREATE_NO_WINDOW
    return {}


def version(program):
    path, _where = find(program)
    if not path:
        return ""
    arg = "-version" if program in ("ffmpeg", "ffprobe") else "--version"
    try:
        out = subprocess.run([path, arg], capture_output=True, text=True, timeout=20,
                             encoding="utf-8", errors="replace", **_hidden()).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "?"
    first = out.splitlines()[0] if out else "?"
    if program in ("ffmpeg", "ffprobe"):        # "ffmpeg version 6.1.1-3ubuntu5 Copyright ..."
        parts = first.split()
        return parts[2] if len(parts) > 2 else first
    if program == "deno":                        # "deno 2.5.6 (stable, release, ...)"
        parts = first.split()
        return parts[1] if len(parts) > 1 else first
    return first


def status():
    """[(name, purpose, where, version, path)] for the Components tab."""
    rows = []
    for name in NAMES:
        path, where = find(name)
        rows.append((name, PURPOSE[name], where, version(name) if path else "", path))
    return rows


def ssl_context():
    cafile = os.environ.get("SSL_CERT_FILE")
    if not cafile:
        try:
            import certifi                      # bundled in the published app
            cafile = certifi.where()
        except ImportError:
            cafile = None
    return ssl.create_default_context(cafile=cafile)


class Installer(QThread):
    """Downloads and unpacks components one after another (in the background)."""
    progress = Signal(str, int, str)        # name, percent (-1 = unknown), text
    done = Signal(str, bool, str)           # name, ok, message
    log = Signal(str)

    def __init__(self, names, parent=None):
        super().__init__(parent)
        self.names = list(names)
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        for name in self.names:
            if self._stop:
                break
            try:
                self._install(name)
                self.done.emit(name, True, f"{name} {version(name)} installed")
            except Exception as e:              # report every failure; keep going with the rest
                self.done.emit(name, False, f"{name}: {e}")

    def _download(self, name, url, dest):
        self.log.emit(f"Downloading {url}")
        req = urllib.request.Request(url, headers={"User-Agent": "VideoDownloader"})
        with urllib.request.urlopen(req, context=ssl_context(), timeout=60) as r, open(dest, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            got = 0
            while True:
                if self._stop:
                    raise RuntimeError("canceled")
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                got += len(chunk)
                pct = int(got * 100 / total) if total else -1
                self.progress.emit(name, pct, f"Downloading {name}: {got / 1048576:.1f} MB"
                                   + (f" of {total / 1048576:.1f} MB" if total else ""))

    def _install(self, name):
        url = URLS[name]
        target_dir = tools_dir()
        with tempfile.TemporaryDirectory(prefix="vd-", dir=target_dir) as tmp:
            archive = os.path.join(tmp, os.path.basename(url))
            self._download(name, url, archive)
            self.progress.emit(name, -1, f"Unpacking {name}...")
            if name == "yt-dlp":
                files = {"yt-dlp" + EXE: archive}
            else:
                unpacked = os.path.join(tmp, "x")
                os.makedirs(unpacked)
                if archive.endswith(".zip"):
                    with zipfile.ZipFile(archive) as z:
                        z.extractall(unpacked)
                else:
                    with tarfile.open(archive) as t:
                        if hasattr(tarfile, "data_filter"):     # Python 3.12+: safe extraction
                            t.extractall(unpacked, filter="data")
                        else:
                            t.extractall(unpacked)
                files = {}
                wanted = {p + EXE for p in PROGRAMS[name]}
                for dirpath, _dirs, names in os.walk(unpacked):
                    for n in names:
                        if n in wanted:
                            files[n] = os.path.join(dirpath, n)
                missing = wanted - set(files)
                if missing:
                    raise RuntimeError("the download didn't contain " + ", ".join(sorted(missing)))
            for fname, src in files.items():
                dest = os.path.join(target_dir, fname)
                tmp_dest = dest + ".new"
                shutil.copyfile(src, tmp_dest)
                if not WINDOWS:
                    os.chmod(tmp_dest, os.stat(tmp_dest).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
                os.replace(tmp_dest, dest)       # fails on Windows only if the program is running
                self.log.emit(f"Installed {dest}")
