"""
player_engine.py - KADRAJ oynatma motoru (doğrudan libmpv)

Tasarım
  * Bütün libmpv çağrıları tek bir iş parçacığında ("mpv-engine") yapılır; arayüz yalnızca
    kuyruğa komut bırakır ve sinyal dinler. Kanal geçişinde arayüz bu yüzden donmaz.
  * Art arda gelen oynatma isteklerinden yalnızca sonuncusu yüklenir.
  * Yayın düşerse (hata, erken EOF veya donma) artan aralıklarla yeniden bağlanılır.

Windows'ta libmpv
  mpv-2.dll ya da libmpv-2.dll dosyasını main.py ile AYNI klasöre koyun.
"""

from __future__ import annotations

import importlib
import logging
import os
import queue
import struct
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from PyQt6.QtCore import QObject, pyqtSignal

from api_client import APP_NAME, DEFAULT_USER_AGENT, data_dir, redact

log = logging.getLogger("kadraj.player")

DLL_NAMES = ("mpv-2.dll", "libmpv-2.dll")
DLL_DOWNLOAD_URL = "https://github.com/shinchiro/mpv-winbuild-cmake/releases"

IDLE, OPENING, BUFFERING, PLAYING, PAUSED, RECONNECTING, FAILED, ENDED = (
    "idle", "opening", "buffering", "playing", "paused", "reconnecting", "failed", "ended")

ASPECT_MODES = ("original", "16:9", "fill")
ASPECT_LABELS = {"original": "Orijinal", "16:9": "16:9", "fill": "Doldur"}

HWDEC_MODES = {                 # ayar değeri -> mpv hwdec listesi
    "auto-safe": "auto-safe",
    "d3d11va": "d3d11va,d3d11va-copy",
    "dxva2": "dxva2-copy",      # doğrudan "dxva2" renkleri bozabildiği için kopyalı kip
    "no": "no",
}

QUALITY_PRESETS: dict[str, dict[str, str]] = {
    "fast": {"scale": "bilinear", "cscale": "bilinear", "dscale": "bilinear", "dither-depth": "no",
             "correct-downscaling": "no", "linear-downscaling": "no", "sigmoid-upscaling": "no",
             "deband": "no", "hdr-compute-peak": "no"},
    "balanced": {"scale": "spline36", "cscale": "bilinear", "dscale": "mitchell", "dither-depth": "auto",
                 "correct-downscaling": "yes", "linear-downscaling": "no", "sigmoid-upscaling": "no",
                 "deband": "no", "hdr-compute-peak": "auto"},
    "high": {"scale": "ewa_lanczossharp", "cscale": "spline36", "dscale": "mitchell", "dither-depth": "auto",
             "correct-downscaling": "yes", "linear-downscaling": "yes", "sigmoid-upscaling": "yes",
             "deband": "yes", "hdr-compute-peak": "auto"},
}


class EngineError(Exception):
    """Kullanıcıya gösterilebilen motor hatası."""


# --------------------------------------------------------------------------- #
#  libmpv bulma ve yükleme
# --------------------------------------------------------------------------- #

def app_dir() -> Path:
    """main.py'nin (veya PyInstaller .exe'sinin) bulunduğu klasör."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def dll_search_dirs() -> list[Path]:
    dirs = [app_dir(), app_dir() / "lib", app_dir() / "mpv", data_dir()]
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        dirs.insert(1, Path(bundle))
    if os.environ.get("MPV_DLL_DIR"):
        dirs.insert(0, Path(os.environ["MPV_DLL_DIR"]).resolve())
    return dirs


def find_dll() -> Optional[Path]:
    for folder in dll_search_dirs():
        for name in DLL_NAMES:
            if (folder / name).is_file():
                return folder / name
    return None


def load_mpv_module() -> Any:
    """python-mpv modülünü yükler; DLL sorunlarını anlaşılır iletiye çevirir."""
    if "mpv" in sys.modules:
        return sys.modules["mpv"]
    if os.name == "nt":
        dll = find_dll()
        if dll:
            os.environ["PATH"] = f"{dll.parent}{os.pathsep}{os.environ.get('PATH', '')}"
    try:
        return importlib.import_module("mpv")
    except ModuleNotFoundError:
        raise EngineError("python-mpv kurulu değil. Komut satırında şunu çalıştırın:\npip install python-mpv") from None
    except OSError as exc:
        log.error("libmpv yüklenemedi: %s", exc)
        if os.name != "nt":
            raise EngineError("libmpv bulunamadı. Dağıtımınızın libmpv paketini kurun.") from None
        if find_dll():
            bits = struct.calcsize("P") * 8
            raise EngineError(f"mpv-2.dll bulundu ama yüklenemedi. Python {bits} bit; DLL de {bits} bit olmalı. "
                              "İşlemciniz AVX2 desteklemiyorsa adında \"v3\" geçmeyen paketi indirin. "
                              "Ekran kartı sürücünüz eskiyse vulkan-1.dll eksik olabilir; Vulkan Runtime kurun: "
                              "https://vulkan.lunarg.com/sdk/home") from None
        raise EngineError(f"mpv-2.dll bulunamadı. {DLL_DOWNLOAD_URL} adresinden mpv-dev-x86_64-….7z dosyasını "
                          f"indirin, içindeki libmpv-2.dll dosyasını şu klasöre kopyalayın:\n{app_dir()}") from None


# --------------------------------------------------------------------------- #
#  İstek ve ortam bilgisi
# --------------------------------------------------------------------------- #

@dataclass
class PlayRequest:
    uid: str
    title: str
    urls: list[str]
    is_live: bool = True
    start: float = 0.0
    user_agent: str = DEFAULT_USER_AGENT
    referrer: str = ""


@dataclass
class StreamInfo:
    width: int = 0
    height: int = 0
    fps: float = 0.0
    codec: str = ""
    hdr: str = ""               # "", "HDR10", "HLG"
    hwdec: str = ""             # "" ise yazılımsal
    has_video: bool = False

    @property
    def resolution(self) -> str:
        w, h = self.width, self.height
        if not h:
            return ""
        if w >= 3800 or h >= 2100:
            return "4K"
        if w >= 2500 or h >= 1400:
            return "1440p"
        if w >= 1900 or h >= 1060:
            return "1080p"
        if w >= 1260 or h >= 700:
            return "720p"
        return f"{h}p"

    def badges(self) -> list[str]:
        out = [self.resolution] if self.resolution else []
        if self.hdr:
            out.append(self.hdr)
        if self.fps:
            out.append(f"{self.fps:.0f} FPS")
        if self.codec:
            out.append({"hevc": "HEVC", "h264": "H.264", "av1": "AV1", "vp9": "VP9",
                        "mpeg2video": "MPEG-2"}.get(self.codec, self.codec.upper()))
        return out


@dataclass
class _Session:
    """Yüklenen tek bir yayının yaşam döngüsü."""
    req: PlayRequest
    url_index: int = 0
    attempts: int = 0
    entry_id: Optional[int] = None
    started: bool = False
    started_at: float = 0.0
    last_pos: float = -1.0
    last_progress: float = field(default_factory=time.monotonic)
    pos: float = 0.0
    dur: float = 0.0
    retry_at: float = 0.0
    soft_notice: float = 0.0


# --------------------------------------------------------------------------- #
#  Motor
# --------------------------------------------------------------------------- #

class PlayerEngine(QObject):
    ready = pyqtSignal(bool, str)                 # başarı, hata iletisi
    stateChanged = pyqtSignal(str)
    position = pyqtSignal(float, float, float)    # konum, süre, tampon (sn)
    infoChanged = pyqtSignal(object)              # StreamInfo
    tracksChanged = pyqtSignal(list)              # [{id,type,label,selected}]
    notify = pyqtSignal(str, str)                 # düzey (info|warn|error), metin
    finished = pyqtSignal(str)                    # doğal biçimde biten yayının uid'si

    TICK = 0.25
    BACKOFF = (0.5, 1.5, 3.0, 5.0, 8.0, 12.0, 15.0)
    STABLE_AFTER = 15.0

    def __init__(self, settings: dict[str, Any], parent: Optional[QObject] = None):
        super().__init__(parent)
        self._cfg = dict(settings)
        self._queue: "queue.Queue[Optional[Callable[[], None]]]" = queue.Queue()
        self._lock = threading.Lock()
        self._wanted: Optional[PlayRequest] = None
        self._thread: Optional[threading.Thread] = None
        self._mpv: Any = None
        self._session: Optional[_Session] = None
        self._state = IDLE
        self._paused = False
        self._info = StreamInfo()
        self._tracks: list[dict] = []
        self._info_due = 0.0
        self._wid = 0

    # ---- Arayüzden çağrılan, engellemeyen API ------------------------------ #
    def start(self, wid: int) -> None:
        if self._thread is None:
            self._wid = wid
            self._thread = threading.Thread(target=self._run, name="mpv-engine", daemon=True)
            self._thread.start()

    def play(self, request: PlayRequest) -> None:
        with self._lock:
            self._wanted = request
        self._post(self._load_wanted)

    def stop(self) -> None:
        with self._lock:
            self._wanted = None
        self._post(self._stop)

    def set_paused(self, paused: bool) -> None:
        self._post(lambda: self._set_paused(paused))

    def toggle_pause(self) -> None:
        self._post(lambda: self._set_paused(not self._paused))

    def retry(self) -> None:
        self._post(self._manual_retry)

    def seek_to(self, seconds: float) -> None:
        self._post(lambda: self._seek(seconds, "absolute"))

    def seek_by(self, seconds: float) -> None:
        self._post(lambda: self._seek(seconds, "relative"))

    def set_volume(self, volume: int) -> None:
        self._cfg["volume"] = volume
        self._post(lambda: self._set("volume", volume))

    def set_muted(self, muted: bool) -> None:
        self._cfg["muted"] = muted
        self._post(lambda: self._set("mute", muted))

    def set_aspect(self, mode: str) -> None:
        self._cfg["aspect"] = mode
        self._post(self._apply_aspect)

    def set_track(self, kind: str, track_id: Any) -> None:
        self._post(lambda: self._set({"audio": "aid", "sub": "sid"}[kind], track_id))

    def apply_settings(self, settings: dict[str, Any]) -> None:
        self._cfg.update(settings)
        self._post(self._apply_runtime_options)

    def shutdown(self, wait: Callable[[], None], timeout: float = 4.0) -> None:
        """Motoru kapatır. `wait`, beklerken arayüz olaylarını işler: mpv alt penceresi
        yok edilirken üst pencerenin ileti döngüsü çalışmıyorsa Windows'ta kilitlenme olur."""
        if self._thread is None:
            return
        self._queue.put(None)
        deadline = time.monotonic() + timeout
        while self._thread.is_alive() and time.monotonic() < deadline:
            wait()
            self._thread.join(0.02)

    # ---- İş parçacığı ------------------------------------------------------ #
    def _post(self, fn: Callable[[], None]) -> None:
        self._queue.put(fn)

    def _run(self) -> None:
        try:
            self._create()
        except EngineError as exc:
            self.ready.emit(False, str(exc))
            return
        except Exception as exc:                       # libmpv başlatma hataları
            log.exception("libmpv başlatılamadı")
            self.ready.emit(False, f"libmpv başlatılamadı: {exc}")
            return
        self.ready.emit(True, "")
        next_tick = 0.0
        while True:
            try:
                fn = self._queue.get(timeout=self.TICK)
                if fn is None:
                    break
                self._guard(fn)
            except queue.Empty:
                pass
            now = time.monotonic()
            if now >= next_tick:
                next_tick = now + self.TICK
                self._guard(self._tick)
        self._session = None
        try:
            self._mpv.terminate()
        except Exception:
            log.exception("libmpv kapatılırken hata")
        self._mpv = None

    def _guard(self, fn: Callable[[], None]) -> None:
        """Tek bir komutun hatası motoru düşürmesin."""
        try:
            fn()
        except Exception as exc:
            log.warning("Motor komutu başarısız: %s", redact(str(exc)))

    def _create(self) -> None:
        mpv = load_mpv_module()
        self._mpv = mpv.MPV(
            wid=str(self._wid),
            vo="gpu",
            hwdec=HWDEC_MODES.get(self._cfg["hwdec"], "auto-safe"),
            idle="yes", force_window="yes", keep_open="no",
            config=False, load_scripts=False, osc=False, ytdl=False,
            osd_level=0, input_default_bindings=False, input_vo_keyboard=False,
            input_cursor=False,                       # fare olayları Qt penceresine kalsın
            cursor_autohide="no", stop_screensaver=True,
            audio_client_name=APP_NAME,
            log_handler=self._on_mpv_log, loglevel="warn")
        log.info("libmpv: %s | %s", self._get("mpv-version"), self._get("ffmpeg-version"))
        self._apply_runtime_options()
        self._set("volume", self._cfg["volume"])
        self._set("mute", self._cfg["muted"])
        self._apply_aspect()

        ids = mpv.MpvEventID

        @self._mpv.event_callback("end-file", "file-loaded", "playback-restart", "shutdown")
        def on_event(event: Any) -> None:             # python-mpv olay iş parçacığı
            eid = event.event_id.value
            if eid == ids.END_FILE:
                d = event.data
                reason, error, entry = d.reason, d.error, d.playlist_entry_id
                self._post(lambda: self._on_end_file(reason, error, entry))
            elif eid == ids.FILE_LOADED:
                self._post(self._on_file_loaded)
            elif eid == ids.PLAYBACK_RESTART:
                self._post(self._on_playback_restart)

    def _on_mpv_log(self, level: str, prefix: str, text: str) -> None:
        if "Will reconnect at" in text:
            # FFmpeg kısa kopmayı tampon boşalmadan kendi onarıyor; kullanıcıya yine de haber ver.
            self._post(self._on_soft_reconnect)
        log.log(logging.ERROR if level in ("error", "fatal") else logging.WARNING,
                "mpv[%s] %s", prefix, redact(text.strip()))

    # ---- Seçenekler -------------------------------------------------------- #
    def _set(self, name: str, value: Any) -> bool:
        try:
            self._mpv[name] = value                   # options/<ad>: hatalı değerde istisna atar
            return True
        except Exception as exc:                      # eski/yeni libmpv sürüm farkları
            log.debug("mpv seçeneği atlandı %s=%s (%s)", name, value, exc)
            return False

    def _get(self, name: str, default: Any = None) -> Any:
        try:
            value = getattr(self._mpv, name.replace("-", "_"))
            return default if value is None else value
        except Exception:
            return default

    def _apply_runtime_options(self) -> None:
        c = self._cfg
        buffer_secs, cache_mb, pre = int(c["buffer_secs"]), int(c["cache_mb"]), int(c["prebuffer_secs"])
        self._set("cache", "yes")
        self._set("cache-secs", buffer_secs)
        self._set("demuxer-readahead-secs", buffer_secs)
        self._set("demuxer-max-bytes", f"{cache_mb}MiB")
        self._set("demuxer-max-back-bytes", f"{max(16, min(cache_mb // 4, 128))}MiB")
        self._set("cache-pause", "yes")
        self._set("cache-pause-initial", "yes" if pre else "no")
        self._set("cache-pause-wait", max(1, pre))
        timeout = int(c["network_timeout"])
        self._set("network-timeout", max(15, timeout))                    # yavaş açılan sunucuya pay bırak
        self._set("curl-connect-timeout", max(10, timeout))               # mpv 0.42+ libcurl ağ katmanı
        self._set("stream-lavf-o", "reconnect=1,reconnect_streamed=1,reconnect_on_network_error=1,"
                                   "reconnect_delay_max=4")
        self._set("framedrop", "vo")
        self._set("video-sync", "audio")
        self._set("hr-seek", "default")
        self._set("volume-max", 100)
        self._set("hwdec", HWDEC_MODES.get(c["hwdec"], "auto-safe"))
        if not self._set("deinterlace", c["deinterlace"]):
            self._set("deinterlace", "no")            # "auto" değeri mpv 0.38 öncesinde yok
        for name, value in QUALITY_PRESETS.get(c["quality"], QUALITY_PRESETS["balanced"]).items():
            self._set(name, value)

    def _apply_aspect(self) -> None:
        mode = self._cfg["aspect"]
        ratio = "16:9" if mode == "16:9" else "no"
        if not self._set("video-aspect-override", ratio):
            self._set("video-aspect-override", "-1")  # eski sürümlerde "no" kabul edilmiyor
        self._set("panscan", 1.0 if mode == "fill" else 0.0)

    # ---- Yükleme ----------------------------------------------------------- #
    def _load_wanted(self) -> None:
        with self._lock:
            request, self._wanted = self._wanted, None
        if request is None:                           # daha yeni bir istek zaten yüklendi
            return
        self._session = _Session(request, pos=request.start)
        self._paused = False
        self._set("pause", False)
        self._emit_info(StreamInfo())
        self._emit_tracks([])
        self._open(request.start)

    def _open(self, start: float) -> None:
        s = self._session
        if s is None:
            return
        s.started, s.entry_id = False, None
        s.last_pos, s.last_progress, s.retry_at = -1.0, time.monotonic(), 0.0
        url = s.req.urls[s.url_index % len(s.req.urls)]
        self._set("user-agent", s.req.user_agent)
        self._set("referrer", s.req.referrer)
        self._set("start", f"{start:.1f}" if start > 0 and not s.req.is_live else "none")
        self._set_state(RECONNECTING if s.attempts else OPENING)
        log.info("Açılıyor (deneme %d): %s", s.attempts, redact(url))
        result = self._mpv.command("loadfile", url, "replace")
        if isinstance(result, dict):
            s.entry_id = result.get("playlist_entry_id")

    def _stop(self) -> None:
        self._session = None
        self._mpv.command("stop")
        self._set_state(IDLE)

    def _manual_retry(self) -> None:
        if self._session:
            self._session.attempts = 0
            self._open(self._session.pos)

    def _set_paused(self, paused: bool) -> None:
        if self._session is None or self._state in (FAILED, ENDED):
            return
        self._paused = paused
        self._set("pause", paused)
        self._session.last_progress = time.monotonic()
        self._tick()

    def _seek(self, seconds: float, mode: str) -> None:
        s = self._session
        if s is None or not s.started or s.req.is_live:
            return
        self._mpv.command("seek", seconds, mode)
        s.last_progress = time.monotonic()

    # ---- mpv olayları ------------------------------------------------------ #
    def _on_file_loaded(self) -> None:
        self._set("start", "none")                    # sonraki dosyaya taşınmasın
        self._info_due = 0.0

    def _on_playback_restart(self) -> None:
        s = self._session
        if s is None or s.retry_at:
            return
        s.last_progress = time.monotonic()
        self._info_due = 0.0
        if not s.started:
            s.started, s.started_at = True, time.monotonic()
            if s.attempts:
                self.notify.emit("info", "Yayın yeniden bağlandı")
            self._tick()

    def _on_soft_reconnect(self) -> None:
        s, now = self._session, time.monotonic()
        if s is None or not s.started or s.retry_at or now - s.soft_notice < 10:
            return
        s.soft_notice = now
        self.notify.emit("warn", "Bağlantı kesildi, yayına yeniden bağlanılıyor")

    def _on_end_file(self, reason: int, error: int, entry_id: int) -> None:
        s = self._session
        if s is None or s.retry_at or reason not in (0, 4):   # yalnızca EOF ve ERROR ilgilendirir
            return
        if s.entry_id is not None and entry_id and entry_id != s.entry_id:
            return                                    # önceki yayının gecikmiş olayı
        if reason == 0 and not s.req.is_live:
            tail = max(30.0, s.dur * 0.03)
            if s.started and (s.dur <= 0 or s.pos >= s.dur - tail):
                uid = s.req.uid
                self._session = None
                self._set_state(ENDED)
                self.finished.emit(uid)
                return
        log.warning("Yayın kesildi (neden=%s, hata=%s)", reason, error)
        self._connection_lost()

    def _connection_lost(self) -> None:
        s = self._session
        if s is None:
            return
        s.attempts += 1
        limit = int(self._cfg["reconnect_max"])
        if not self._cfg["reconnect"] or s.attempts > limit:
            s.retry_at = 0.0
            self._mpv.command("stop")
            self._set_state(FAILED)
            self.notify.emit("error", f"{s.req.title}: yayına ulaşılamıyor")
            return
        if s.attempts % 2 == 0:                       # iki denemede bir yedek biçime geç (ts/m3u8)
            s.url_index += 1
        s.retry_at = time.monotonic() + self.BACKOFF[min(s.attempts - 1, len(self.BACKOFF) - 1)]
        s.started = False
        self._set_state(RECONNECTING)
        self.notify.emit("warn", f"Yayın koptu, yeniden bağlanılıyor ({s.attempts}/{limit})")

    # ---- Periyodik izleme --------------------------------------------------- #
    def _tick(self) -> None:
        s = self._session
        if s is None or self._state == FAILED:
            return
        now = time.monotonic()
        if s.retry_at:
            if now >= s.retry_at:
                self._open(0.0 if s.req.is_live else s.pos)
            return

        pos = float(self._get("time-pos", 0.0) or 0.0)
        if s.started:
            s.dur = float(self._get("duration", 0.0) or 0.0)
            if pos != s.last_pos:
                s.last_pos, s.last_progress = pos, now
                if pos > 0:
                    s.pos = pos
            buffering = bool(self._get("paused-for-cache", False))
            self._set_state(PAUSED if self._paused else BUFFERING if buffering else PLAYING)
            self.position.emit(pos, s.dur, float(self._get("demuxer-cache-duration", 0.0) or 0.0))
            if s.attempts and now - s.started_at > self.STABLE_AFTER:
                s.attempts = 0
        if now >= self._info_due:
            self._info_due = now + 1.0
            self._refresh_info()

        if self._paused:
            s.last_progress = now
            return
        timeout = int(self._cfg["network_timeout"])
        patience = timeout + (3 if s.started and s.req.is_live else 20)
        if now - s.last_progress > patience:
            log.warning("Yayın dondu (%.0f sn ilerleme yok)", now - s.last_progress)
            self._connection_lost()
            if s.retry_at:
                self._mpv.command("stop")

    def _refresh_info(self) -> None:
        params = self._get("video-params", {}) or {}
        tracks = self._get("track-list", []) or []
        video = next((t for t in tracks if t.get("type") == "video" and t.get("selected")), {})
        hw = str(self._get("hwdec-current", "") or "")
        info = StreamInfo(
            width=int(params.get("w") or video.get("demux-w") or 0),
            height=int(params.get("h") or video.get("demux-h") or 0),
            fps=float(self._get("container-fps", 0.0) or self._get("estimated-vf-fps", 0.0) or 0.0),
            codec=str(video.get("codec") or ""),
            hdr={"pq": "HDR10", "hlg": "HLG"}.get(str(params.get("gamma") or ""), ""),
            hwdec="" if hw in ("", "no") else hw, has_video=bool(params))
        self._emit_info(info)
        names = {"tur": "Türkçe", "tr": "Türkçe", "eng": "İngilizce", "en": "İngilizce", "ger": "Almanca",
                 "deu": "Almanca", "de": "Almanca", "fre": "Fransızca", "fra": "Fransızca", "ara": "Arapça"}
        simple = []
        for t in tracks:
            if t.get("type") in ("audio", "sub"):
                lang = str(t.get("lang") or "")
                parts = [names.get(lang.lower(), lang.upper()), str(t.get("title") or "")]
                if t["type"] == "audio" and t.get("codec"):
                    parts.append(str(t["codec"]).upper())
                label = " · ".join(p for p in parts if p) or f"Parça {t.get('id')}"
                simple.append({"id": t.get("id"), "type": t["type"], "label": label,
                               "selected": bool(t.get("selected"))})
        self._emit_tracks(simple)

    # ---- Sinyaller (yalnızca değişince) ------------------------------------- #
    def _set_state(self, state: str) -> None:
        if state != self._state:
            self._state = state
            self.stateChanged.emit(state)

    def _emit_info(self, info: StreamInfo) -> None:
        if info != self._info:
            self._info = info
            self.infoChanged.emit(info)

    def _emit_tracks(self, tracks: list[dict]) -> None:
        if tracks != self._tracks:
            self._tracks = tracks
            self.tracksChanged.emit(tracks)
