"""Background jobs: a yt-dlp download (DownloadJob) and an ffmpeg conversion (ConvertJob).

Each job runs its tool with QProcess, reads its output line by line and reports progress
through signals, so the window never freezes.
"""
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import uuid

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal

import components

WINDOWS = sys.platform == "win32"

VIDEO_FORMATS = ["mp4", "mkv", "webm"]
VIDEO_QUALITY = ["Best", "2160p (4K)", "1440p", "1080p", "720p", "480p", "360p"]
AUDIO_FORMATS = ["mp3", "m4a", "opus", "flac", "wav", "ogg", "aac"]
AUDIO_QUALITY = ["Best", "320 kbps", "256 kbps", "192 kbps", "128 kbps", "96 kbps"]
CONVERT_VIDEO_FORMATS = ["mp4", "mkv", "webm", "mov", "avi", "gif"]
CONVERT_VIDEO_QUALITY = ["Same as original", "1080p", "720p", "480p", "360p"]
NAME_TEMPLATES = {
    "Title": "%(title)s.%(ext)s",
    "Title [video id]": "%(title)s [%(id)s].%(ext)s",
    "Channel - Title": "%(uploader|Unknown)s - %(title)s.%(ext)s",
    "Upload date - Title": "%(upload_date>%Y-%m-%d|)s - %(title)s.%(ext)s",
}
BROWSERS = ["None", "firefox", "chrome", "chromium", "edge", "brave", "opera", "vivaldi"]
LOSSLESS = {"flac", "wav"}


def height_of(quality):
    """'1080p' -> 1080; 'Best' / 'Same as original' -> None."""
    m = re.match(r"(\d+)p", quality)
    return int(m.group(1)) if m else None


def kbps_of(quality):
    m = re.match(r"(\d+) kbps", quality)
    return int(m.group(1)) if m else None


def _env():
    env = QProcessEnvironment.systemEnvironment()
    env.insert("PYTHONIOENCODING", "utf-8")     # yt-dlp is a Python program: UTF-8 titles on Windows too
    env.insert("PYTHONUTF8", "1")
    return env


class _Job(QObject):
    """Shared QProcess handling: line reading, cancel (with the tool's child processes), finish."""
    log = Signal(str)
    finished = Signal(bool, str)        # ok, message

    def __init__(self, parent=None):
        super().__init__(parent)
        self.proc = None
        self.canceled = False
        self._buf = {"out": b"", "err": b""}

    def _start(self, program, args):
        self.log.emit("> " + " ".join(shlex.quote(a) for a in [program] + args))
        p = QProcess(self)
        p.setProcessEnvironment(_env())
        if not WINDOWS and hasattr(p, "setUnixProcessParameters"):
            # its own process group, so Cancel also stops the ffmpeg that yt-dlp starts
            p.setUnixProcessParameters(QProcess.UnixProcessFlag.CreateNewSession)
        p.readyReadStandardOutput.connect(lambda: self._read("out"))
        p.readyReadStandardError.connect(lambda: self._read("err"))
        p.finished.connect(self._finished)
        p.errorOccurred.connect(self._error)
        self.proc = p
        p.start(program, args)

    def _read(self, which):
        data = (self.proc.readAllStandardOutput() if which == "out" else self.proc.readAllStandardError()).data()
        buf = self._buf[which] + data
        lines = re.split(rb"\r\n|\n|\r", buf)
        self._buf[which] = lines.pop()
        for raw in lines:
            line = raw.decode("utf-8", "replace").strip()
            if line:
                self.line(line, which)

    def line(self, text, which):
        """One line of the tool's output (override)."""

    def _error(self, err):
        if err == QProcess.FailedToStart:
            self.finished.emit(False, f"Couldn't start {self.proc.program()}")

    def _finished(self, code, _status):
        for which in ("out", "err"):
            rest = self._buf[which].decode("utf-8", "replace").strip()
            self._buf[which] = b""
            if rest:
                self.line(rest, which)
        if self.canceled:
            self.done(False, "Canceled")
        else:
            self.done(code == 0, "")

    def done(self, ok, msg):
        self.finished.emit(ok, msg)

    def running(self):
        return self.proc is not None and self.proc.state() != QProcess.NotRunning

    def cancel(self):
        if not self.running():
            return
        self.canceled = True
        pid = self.proc.processId()
        if WINDOWS:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True,
                           creationflags=0x08000000)
        else:
            try:
                os.killpg(pid, signal.SIGTERM)
            except (OSError, PermissionError):
                self.proc.terminate()
            QTimer.singleShot(3000, self._force_kill)

    def _force_kill(self):
        if self.running():
            try:
                os.killpg(self.proc.processId(), signal.SIGKILL)
            except OSError:
                self.proc.kill()


# ===================================================================== download
STAGES = [("[Merger]", "Merging video and audio..."), ("[ExtractAudio]", "Converting audio..."),
          ("[VideoRemuxer]", "Changing container..."), ("[VideoConvertor]", "Converting video..."),
          ("[EmbedThumbnail]", "Adding thumbnail..."), ("[Metadata]", "Adding tags..."),
          ("[EmbedSubtitle]", "Adding subtitles..."), ("[FixupM3u8]", "Fixing file..."),
          ("[SponsorBlock]", "SponsorBlock..."), ("[ModifyChapters]", "Removing segments...")]


def ytdlp_args(url, o, files_list, temp_dir):
    """yt-dlp command line for one link. o: dict of the form's options. Each job keeps its
    unfinished files in its own temp_dir, so two jobs for the same video can't collide."""
    a = ["--newline", "--color", "never", "--ignore-config", "--no-mtime",
         "--progress-template",
         "download:[VD]%(progress._percent_str)s|%(progress._total_bytes_str)s|"
         "%(progress._total_bytes_estimate_str)s|%(progress._speed_str)s|%(progress._eta_str)s|"
         "%(info.title)s|%(info.playlist_index)s|%(info.n_entries)s",
         "--print-to-file", "after_move:%(filepath)s", files_list,
         "-P", o["folder"], "-P", f"temp:{temp_dir}"]
    name = NAME_TEMPLATES.get(o["name"], NAME_TEMPLATES["Title"])
    if o["playlist"]:
        a.append("--yes-playlist")
        if o["playlist_folder"]:
            name = "%(playlist_title&{}/|)s%(playlist_index&{:03d} - |)s" + name
    else:
        a.append("--no-playlist")
    a += ["-o", name]

    fmt = o["format"]
    if o["audio"]:
        a += ["-f", "ba/b", "-x", "--audio-format", "vorbis" if fmt == "ogg" else fmt]
        kb = kbps_of(o["quality"])
        a += ["--audio-quality", f"{kb}K" if kb and fmt not in LOSSLESS else "0"]
    else:
        h = height_of(o["quality"])
        sort = [f"res:{h}"] if h else ["res"]
        if fmt == "mp4":
            if o["h264"]:
                sort.append("vcodec:h264")
            sort.append("ext:mp4:m4a")
        elif fmt == "webm":
            sort.append("ext:webm:webm")
        a += ["-f", "bv*+ba/b", "-S", ",".join(sort), "--merge-output-format", fmt]
        a += ["--recode-video" if fmt == "webm" else "--remux-video", fmt]
        if o["subs"]:
            a += ["--write-subs", "--sub-langs", "en.*,en", "--embed-subs"]
    if o["thumbnail"] and fmt not in ("wav", "webm", "aac"):
        a.append("--embed-thumbnail")
    if o["metadata"]:
        a.append("--embed-metadata")
    if o["keep"]:
        a.append("-k")

    ffmpeg, _w = components.find("ffmpeg")
    if ffmpeg:                             # the folder, so yt-dlp also finds ffprobe there
        a += ["--ffmpeg-location", os.path.dirname(ffmpeg)]
    deno, where = components.find("deno")
    if deno and where == "app":            # yt-dlp finds a system deno by itself
        a += ["--js-runtimes", f"deno:{deno}"]
    if o["cookies"] and o["cookies"] != "None":
        a += ["--cookies-from-browser", o["cookies"]]
    if o["rate"]:
        a += ["--limit-rate", f"{o['rate']}K"]
    if o["extra"].strip():
        a += shlex.split(o["extra"], posix=not WINDOWS)
    a += ["--", url]
    return a


class DownloadJob(_Job):
    title = Signal(str)
    progress = Signal(float, str, str, str)     # percent, size, speed, eta
    status = Signal(str)

    def __init__(self, url, options, parent=None):
        super().__init__(parent)
        self.url = url
        self.options = dict(options)
        self.files = []
        self.errors = []
        self.items_done = 0
        fd, self._files_list = tempfile.mkstemp(prefix="vd-files-", suffix=".txt")
        os.close(fd)
        self.temp_dir = os.path.join(self.options["folder"], ".videodownloader-" + uuid.uuid4().hex[:8])

    def start(self):
        exe, _where = components.find("yt-dlp")
        if not exe:
            self.finished.emit(False, "yt-dlp isn't installed (see the Components tab)")
            return
        os.makedirs(self.options["folder"], exist_ok=True)
        self.status.emit("Getting info...")
        self._start(exe, ytdlp_args(self.url, self.options, self._files_list, self.temp_dir))

    def line(self, text, which):
        if text.startswith("[VD]"):
            parts = [p.strip() for p in text[4:].split("|")]
            parts += [""] * (8 - len(parts))
            pct, total, est, speed, eta, title, idx, count = parts[:8]
            try:
                value = float(pct.rstrip("%"))
            except ValueError:
                value = -1.0
            size = total if total not in ("", "N/A", "NA") else (est if est not in ("", "N/A", "NA") else "")
            if title and title != "NA":
                self.title.emit(title if idx in ("", "NA") else f"{title}  ({idx} of {count})")
            self.progress.emit(value, size, "" if speed in ("N/A", "Unknown B/s") else speed,
                               "" if eta in ("N/A", "Unknown") else eta)
            self.status.emit("Downloading")
            return
        self.log.emit(text)
        if text.startswith("ERROR:"):
            msg = re.sub(r"^\[[\w:]+\] [^:]+: ", "", text[6:].strip())      # "[youtube] abc123: ..."
            self.errors.append(re.sub(r"\s*\(caused by .*\)$", "", msg))
            self.status.emit("Error")
            return
        for tag, msg in STAGES:
            if text.startswith(tag):
                self.status.emit(msg)
                return
        m = re.match(r"\[download\] Downloading (?:item|video) (\d+) of (\d+)", text)
        if m:
            self.status.emit(f"Item {m.group(1)} of {m.group(2)}")

    def done(self, ok, msg):
        try:
            with open(self._files_list, encoding="utf-8", errors="replace") as f:
                self.files = [ln.strip() for ln in f if ln.strip()]
            os.remove(self._files_list)
        except OSError:
            pass
        shutil.rmtree(self.temp_dir, ignore_errors=True)     # unfinished pieces (.part, fragments)
        if self.canceled:
            ok, msg = False, "Canceled"
        elif not ok or (self.errors and not self.files):
            ok = False
            msg = self.errors[-1] if self.errors else "yt-dlp stopped with an error (see the Log tab)"
        elif self.errors:
            msg = f"{len(self.files)} saved, {len(self.errors)} failed (see the Log tab)"
        self.finished.emit(ok, msg)


# ===================================================================== convert
def output_path(src, fmt, folder):
    base = os.path.splitext(os.path.basename(src))[0]
    folder = folder or os.path.dirname(src)
    out = os.path.join(folder, f"{base}.{fmt}")
    n = 1
    while os.path.exists(out) or os.path.abspath(out) == os.path.abspath(src):
        out = os.path.join(folder, f"{base} ({n}).{fmt}")
        n += 1
    return out


def ffmpeg_args(src, dst, audio, fmt, quality, copy):
    a = ["-hide_banner", "-nostdin", "-y", "-i", src, "-progress", "pipe:1", "-nostats"]
    if audio:
        kb = kbps_of(quality)
        a.append("-vn")
        if fmt == "mp3":
            a += ["-c:a", "libmp3lame"] + (["-b:a", f"{kb}k"] if kb else ["-q:a", "0"])
        elif fmt in ("m4a", "aac"):
            a += ["-c:a", "aac", "-b:a", f"{kb or 256}k"] + (["-f", "adts"] if fmt == "aac" else [])
        elif fmt == "opus":
            a += ["-c:a", "libopus", "-b:a", f"{min(kb or 192, 256)}k"]
        elif fmt == "ogg":
            a += ["-c:a", "libvorbis"] + (["-b:a", f"{kb}k"] if kb else ["-q:a", "8"])
        elif fmt == "flac":
            a += ["-c:a", "flac"]
        elif fmt == "wav":
            a += ["-c:a", "pcm_s16le"]
    else:
        h = height_of(quality)
        if fmt == "gif":
            a += ["-an", "-vf", f"fps=12,scale=-2:{h or 360}:flags=lanczos,split[a][b];[a]palettegen[p];[b][p]paletteuse",
                  "-loop", "0"]
        elif copy:
            a += ["-map", "0:v:0?", "-map", "0:a?", "-c", "copy"]
        else:
            if h:
                a += ["-vf", f"scale=-2:{h}"]
            if fmt == "webm":
                a += ["-c:v", "libvpx-vp9", "-crf", "32", "-b:v", "0", "-row-mt", "1", "-deadline", "good",
                      "-cpu-used", "4", "-c:a", "libopus", "-b:a", "160k"]
            elif fmt == "avi":
                a += ["-c:v", "mpeg4", "-q:v", "3", "-c:a", "libmp3lame", "-b:a", "192k"]
            else:                                   # mp4, mkv, mov
                a += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                      "-c:a", "aac", "-b:a", "192k"]
        if fmt in ("mp4", "mov"):
            a += ["-movflags", "+faststart"]
    return a + [dst]


def parse_time(text):
    m = re.match(r"(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 0.0


def fmt_time(seconds):
    s = int(round(seconds))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


class ConvertJob(_Job):
    progress = Signal(float)          # percent
    duration = Signal(float)          # seconds

    def __init__(self, src, dst, audio, fmt, quality, copy, parent=None):
        super().__init__(parent)
        self.src, self.dst = src, dst
        self.args = ffmpeg_args(src, dst, audio, fmt, quality, copy)
        self.length = 0.0
        self.last_err = ""

    def start(self):
        exe, _where = components.find("ffmpeg")
        if not exe:
            self.finished.emit(False, "ffmpeg isn't installed (see the Components tab)")
            return
        self._start(exe, self.args)

    def line(self, text, which):
        if which == "out":
            if text.startswith("out_time_us=") and self.length:
                try:
                    pos = int(text.split("=", 1)[1]) / 1e6
                except ValueError:
                    return
                self.progress.emit(max(0.0, min(100.0, pos * 100 / self.length)))
            return
        self.log.emit(text)
        m = re.search(r"Duration: (\d+:\d+:\d+(?:\.\d+)?)", text)
        if m and not self.length:
            self.length = parse_time(m.group(1))
            self.duration.emit(self.length)
        self.last_err = text            # when ffmpeg fails, its last line says why

    def done(self, ok, msg):
        if not ok and not self.canceled:
            msg = self.last_err or "ffmpeg stopped with an error (see the Log tab)"
        if not ok:
            try:
                os.remove(self.dst)          # no half-written files
            except OSError:
                pass
        self.finished.emit(ok, msg)


def probe_length(path, callback, parent):
    """Ask ffprobe for a file's length in the background; callback(seconds or 0)."""
    exe, _w = components.find("ffprobe")
    if not exe:
        callback(0.0)
        return
    p = QProcess(parent)

    def fin(_code, _st):
        try:
            callback(float(bytes(p.readAllStandardOutput().data()).decode().strip() or 0))
        except ValueError:
            callback(0.0)
        p.deleteLater()
    p.finished.connect(fin)
    p.start(exe, ["-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path])
