"""
ui_styles.py - KADRAJ görsel katmanı

İçerik
  * Renk belirteçleri ve uygulama geneli QSS
  * Vektör ikonlar ve marka çizimi
  * ImageLoader : afiş/logo indirme, disk + bellek önbelleği (ayrı iş parçacıklarında)
  * NavBar, HeroBanner, CardRow, CardGrid, SeekBar, Spinner, Switch, ToastHost

Kart satırları ve ızgara tek bir bileşen olarak çizilir; yalnızca ekrandaki kartlar boyanır.
On binlerce kanallık listelerde kaydırmanın akıcı kalmasını bu sağlar.
"""

from __future__ import annotations

import hashlib
import logging
import math
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Callable, Optional

import requests
from PyQt6.QtCore import (QByteArray, QEasingCurve, QEvent, QObject, QPoint, QPointF, QPropertyAnimation, QRect,
                          QRectF, QSize, Qt, QTimer, QVariantAnimation, pyqtSignal)
from PyQt6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QIcon, QImage, QLinearGradient, QPainter,
                         QPainterPath, QPalette, QPen, QPixmap, QTransform)
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import (QAbstractButton, QAbstractScrollArea, QApplication, QFrame, QHBoxLayout, QLabel,
                             QLineEdit, QPushButton, QScrollArea, QScrollBar, QSizePolicy, QWidget)

from api_client import APP_NAME, DEFAULT_USER_AGENT, EPISODE, LIVE, MOVIE, SERIES, Library, MediaItem

log = logging.getLogger("kadraj.ui")

# --------------------------------------------------------------------------- #
#  Renkler ve QSS
# --------------------------------------------------------------------------- #

BG = "#141414"
CARD = "#1f1f1f"
CARD_HI = "#2a2a2a"
LINE = "#333333"
RED = "#e50914"
RED_HOVER = "#f40612"
TEXT = "#ffffff"
TEXT_2 = "#b3b3b3"
TEXT_3 = "#8c8c8c"
GREEN = "#46d369"
AMBER = "#e8b339"

FONT_FAMILIES = ["Segoe UI Variable Text", "Segoe UI", "Inter", "Helvetica Neue", "Noto Sans", "Arial"]
NAV_HEIGHT = 68
MARGIN = 48


def font(px: float, weight: int = 400, spacing: float = 0.0) -> QFont:
    f = QFont()
    f.setFamilies(FONT_FAMILIES)
    f.setPixelSize(max(1, round(px)))
    f.setWeight(QFont.Weight(weight))
    if spacing:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing)
    return f


QSS = f"""
* {{ outline: none; }}
QWidget {{ color: {TEXT}; font-size: 14px; }}
QMainWindow, QDialog, #page {{ background: {BG}; }}
QToolTip {{ background: {CARD_HI}; color: {TEXT}; border: 1px solid #444; padding: 5px 8px; }}
QLabel {{ background: transparent; }}
QLabel[role="h1"] {{ font-size: 28px; font-weight: 700; }}
QLabel[role="h2"] {{ font-size: 18px; font-weight: 700; }}
QLabel[role="muted"] {{ color: {TEXT_2}; }}
QLabel[role="hint"] {{ color: {TEXT_3}; font-size: 12px; }}
QLabel[role="error"] {{ color: #ff8a80; }}

QPushButton {{ background: rgba(109,109,110,0.55); border: none; border-radius: 4px;
    padding: 0 18px; min-height: 36px; font-weight: 600; }}
QPushButton:hover {{ background: rgba(109,109,110,0.85); }}
QPushButton:pressed {{ background: rgba(80,80,80,0.9); }}
QPushButton:focus {{ border: 2px solid #ffffff; }}
QPushButton:disabled {{ color: #777; background: #2b2b2b; }}
QPushButton[kind="primary"] {{ background: {RED}; }}
QPushButton[kind="primary"]:hover {{ background: {RED_HOVER}; }}
QPushButton[kind="primary"]:pressed {{ background: #b20710; }}
QPushButton[kind="primary"]:disabled {{ background: #5a1a1d; color: #bbb; }}
QPushButton[scale="large"] {{ min-height: 46px; padding: 0 26px 0 20px; font-size: 16px; }}
QPushButton[kind="ghost"] {{ background: transparent; color: {TEXT_2}; padding: 0 10px; }}
QPushButton[kind="ghost"]:hover {{ color: {TEXT}; background: rgba(255,255,255,0.08); }}
QPushButton[kind="nav"] {{ background: transparent; color: #d0d0d0; font-weight: 500; padding: 0 2px;
    margin: 0 9px; border-radius: 0; }}
QPushButton[kind="nav"]:hover {{ color: #ffffff; }}
QPushButton[kind="nav"]:checked {{ color: #ffffff; font-weight: 700; }}
QPushButton[kind="nav"]:focus {{ border: none; border-bottom: 2px solid #ffffff; }}

QLineEdit, QComboBox, QSpinBox {{ background: #333333; border: 1px solid #333333; border-radius: 4px;
    min-height: 36px; padding: 0 12px; selection-background-color: {RED}; }}
QLineEdit:hover, QComboBox:hover {{ background: #3c3c3c; }}
QLineEdit:focus, QComboBox:focus {{ border: 1px solid #ffffff; background: #3c3c3c; }}
QLineEdit#navSearch {{ background: rgba(0,0,0,0.75); border: 1px solid #ffffff; min-height: 32px;
    border-radius: 2px; }}
QComboBox::drop-down {{ border: none; width: 30px; }}
QComboBox::down-arrow {{ image: url("@CHEVRON@"); width: 14px; height: 14px; }}
QComboBox QAbstractItemView {{ background: #222222; border: 1px solid #444444; padding: 4px;
    selection-background-color: #3a3a3a; }}

QListWidget, QListView {{ background: transparent; border: none; }}
QScrollArea, QAbstractScrollArea {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: #4a4a4a; border-radius: 4px; min-height: 40px; margin: 1px; }}
QScrollBar::handle:vertical:hover {{ background: #6a6a6a; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{
    background: transparent; border: none; height: 0; width: 0; }}
QScrollBar:horizontal {{ height: 0; }}

QMenu {{ background: rgba(18,18,18,0.98); border: 1px solid #3a3a3a; padding: 6px 0; }}
QMenu::item {{ padding: 9px 34px 9px 16px; background: transparent; }}
QMenu::item:selected {{ background: #333333; }}
QMenu::item:disabled {{ color: {TEXT_3}; }}
QMenu::icon {{ padding-left: 14px; }}
QMenu::separator {{ height: 1px; background: #333333; margin: 6px 0; }}
QMenu::indicator {{ width: 14px; height: 14px; left: 10px; }}
QMenu::indicator:checked {{ image: url("@CHECK@"); }}

QTabBar {{ background: transparent; }}
QTabBar::tab {{ background: transparent; color: {TEXT_2}; padding: 10px 4px; margin-right: 22px;
    border-bottom: 3px solid transparent; font-weight: 600; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom-color: {RED}; }}
QTabBar::tab:hover {{ color: {TEXT}; }}

QSlider::groove:horizontal {{ height: 4px; background: #5a5a5a; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {RED}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: #ffffff; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; }}
QSlider::handle:horizontal:hover {{ background: {RED_HOVER}; }}
"""


def apply_theme(app: QApplication, asset_dir: Path) -> None:
    """Koyu paleti, yazı tipini ve QSS'i uygular. Küçük QSS ikonları asset_dir'e yazılır."""
    app.setStyle("Fusion")
    hints = app.styleHints()
    if hints is not None and hasattr(hints, "setColorScheme"):
        hints.setColorScheme(Qt.ColorScheme.Dark)          # Windows başlık çubuğu da koyu olur
    pal = QPalette()
    for role, color in ((QPalette.ColorRole.Window, BG), (QPalette.ColorRole.Base, CARD),
                        (QPalette.ColorRole.AlternateBase, CARD_HI), (QPalette.ColorRole.Button, CARD_HI),
                        (QPalette.ColorRole.Text, TEXT), (QPalette.ColorRole.WindowText, TEXT),
                        (QPalette.ColorRole.ButtonText, TEXT), (QPalette.ColorRole.Highlight, RED),
                        (QPalette.ColorRole.HighlightedText, TEXT), (QPalette.ColorRole.PlaceholderText, TEXT_3),
                        (QPalette.ColorRole.ToolTipBase, CARD_HI), (QPalette.ColorRole.ToolTipText, TEXT)):
        pal.setColor(role, QColor(color))
    app.setPalette(pal)
    app.setFont(font(14))
    asset_dir.mkdir(parents=True, exist_ok=True)
    sheet = QSS
    for token, name in (("@CHEVRON@", "down"), ("@CHECK@", "check")):
        path = asset_dir / f"{name}.svg"
        path.write_text(_svg(name, "#ffffff"), encoding="utf-8")
        sheet = sheet.replace(token, path.as_posix())
    app.setStyleSheet(sheet)


# --------------------------------------------------------------------------- #
#  İkonlar ve marka
# --------------------------------------------------------------------------- #

_S = 'fill="none" stroke="{c}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"'
_F = 'fill="{c}"'
_ICONS = {
    "play": f'<path {_F} d="M6 3.8v16.4a.8.8 0 0 0 1.2.7l13.2-8.2a.8.8 0 0 0 0-1.4L7.2 3.1A.8.8 0 0 0 6 3.8z"/>',
    "pause": f'<path {_F} d="M5 4h5v16H5zM14 4h5v16h-5z"/>',
    "prev": f'<path {_F} d="M5 4h2.6v16H5zM20 4.6v14.8L9 12z"/>',
    "next": f'<path {_F} d="M16.4 4H19v16h-2.6zM4 4.6v14.8L15 12z"/>',
    "back10": f'<path {_S} d="M4 5v5h5M4.6 10A8 8 0 1 1 4 14"/>',
    "fwd10": f'<path {_S} d="M20 5v5h-5M19.4 10A8 8 0 1 0 20 14"/>',
    "volume": f'<path {_F} d="M3 9v6h4l5 4.5v-15L7 9z"/><path {_S} d="M15.5 8.8a4.5 4.5 0 0 1 0 6.4M18 6a8.4 8.4 0 0 1 0 12"/>',
    "mute": f'<path {_F} d="M3 9v6h4l5 4.5v-15L7 9z"/><path {_S} d="M16 9.5l5 5M21 9.5l-5 5"/>',
    "plus": f'<path {_S} d="M12 4v16M4 12h16"/>',
    "check": f'<path {_S} d="M4 12.5l5.2 5.2L20 6.8"/>',
    "search": f'<circle {_S} cx="10.5" cy="10.5" r="6.5"/><path {_S} d="M15.5 15.5L21 21"/>',
    "settings": f'<path {_S} d="M4 6h8M18 6h2M4 12h2M12 12h8M4 18h9M19 18h1"/><circle {_S} cx="15" cy="6" r="2.4"/><circle {_S} cx="9" cy="12" r="2.4"/><circle {_S} cx="16" cy="18" r="2.4"/>',
    "back": f'<path {_S} d="M20 12H4.5M11 5l-7 7 7 7"/>',
    "close": f'<path {_S} d="M5 5l14 14M19 5L5 19"/>',
    "expand": f'<path {_S} d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>',
    "shrink": f'<path {_S} d="M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5"/>',
    "list": f'<path {_S} d="M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01"/>',
    "aspect": f'<rect {_S} x="3" y="5" width="18" height="14" rx="1.5"/><path {_S} d="M7 11V9h2.5M17 13v2h-2.5"/>',
    "tracks": f'<rect {_S} x="3" y="5" width="18" height="14" rx="2"/><path {_S} d="M7 11h4M14 11h3M7 15h7M17 15h.01"/>',
    "left": f'<path {_S} d="M15 4l-8 8 8 8"/>',
    "right": f'<path {_S} d="M9 4l8 8-8 8"/>',
    "down": f'<path {_S} d="M5 9l7 7 7-7"/>',
    "refresh": f'<path {_S} d="M20 5v5h-5M19.6 10A8 8 0 1 0 20 13.5"/>',
    "edit": f'<path {_S} d="M4 20l1-4.5L16.5 4 20 7.5 8.5 19z"/>',
    "trash": f'<path {_S} d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/>',
    "user": f'<circle {_S} cx="12" cy="8" r="4"/><path {_S} d="M4 20c1-4 4-6 8-6s7 2 8 6"/>',
    "folder": f'<path {_S} d="M3 19V5h6l2 3h10v11z"/>',
}


def _svg(name: str, color: str) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
            f'{_ICONS[name].replace("{c}", color)}</svg>')


@lru_cache(maxsize=256)
def icon_pixmap(name: str, size: int, color: str = TEXT, dpr: float = 1.0) -> QPixmap:
    pm = QPixmap(round(size * dpr), round(size * dpr))
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    QSvgRenderer(QByteArray(_svg(name, color).encode())).render(p)
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def icon(name: str, size: int = 24, color: str = TEXT) -> QIcon:
    ic = QIcon()
    for dpr in (1.0, 1.5, 2.0):
        ic.addPixmap(icon_pixmap(name, size, color, dpr))
    return ic


def draw_icon(p: QPainter, name: str, rect: QRectF, color: str = TEXT) -> None:
    dpr = p.device().devicePixelRatioF() if p.device() else 1.0
    pm = icon_pixmap(name, max(1, round(rect.width())), color, max(1.0, dpr))
    p.drawPixmap(rect, pm, QRectF(pm.rect()))


def draw_brand(p: QPainter, x: float, center_y: float, height: float, color: str = RED) -> float:
    """KADRAJ markası: vizör köşeleri + sıkı, ağır harfler. Çizilen genişliği döndürür."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    f = font(100, 900, -2)
    f.setFamilies(["Segoe UI Black", "Inter", "Arial Black", *FONT_FAMILIES])
    path.addText(0, 0, f, APP_NAME)
    box = path.boundingRect()
    pad = height * 0.42
    scale = height / box.height()
    text = QTransform.fromScale(scale * 0.9, scale).map(path.translated(-box.x(), -box.y()))
    tw = text.boundingRect().width()
    top = center_y - height / 2
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawPath(text.translated(x + pad, top))
    frame = QRectF(x, top - pad, tw + 2 * pad, height + 2 * pad)
    arm = height * 0.42
    pen = QPen(QColor(color), max(1.6, height * 0.13))
    pen.setCapStyle(Qt.PenCapStyle.FlatCap)
    pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    corners = QPainterPath()
    corners.moveTo(frame.left(), frame.top() + arm)
    corners.lineTo(frame.topLeft())
    corners.lineTo(frame.left() + arm, frame.top())
    corners.moveTo(frame.right(), frame.bottom() - arm)
    corners.lineTo(frame.bottomRight())
    corners.lineTo(frame.right() - arm, frame.bottom())
    p.drawPath(corners)
    p.restore()
    return frame.width()


def app_icon() -> QIcon:
    pm = QPixmap(256, 256)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(BG))
    p.drawRoundedRect(QRectF(0, 0, 256, 256), 48, 48)
    p.setPen(QPen(QColor(RED), 20))
    p.setBrush(Qt.BrushStyle.NoBrush)
    c = QPainterPath()
    c.moveTo(48, 104)
    c.lineTo(48, 48)
    c.lineTo(104, 48)
    c.moveTo(208, 152)
    c.lineTo(208, 208)
    c.lineTo(152, 208)
    p.drawPath(c)
    draw_icon(p, "play", QRectF(80, 72, 112, 112), RED)
    p.end()
    return QIcon(pm)


def draw_badge(p: QPainter, x: float, y: float, text: str, *, h: float = 18, fill: Optional[str] = None,
               border: Optional[str] = "#a0a0a0", color: str = TEXT) -> float:
    """Küçük köşeli rozet; genişliğini döndürür."""
    f = font(h * 0.62, 700, 0.3)
    w = QFontMetricsF(f).horizontalAdvance(text) + h * 0.7
    r = QRectF(x, y, w, h)
    p.setPen(QPen(QColor(border), 1) if border else Qt.PenStyle.NoPen)
    p.setBrush(QColor(fill) if fill else QColor(0, 0, 0, 90))
    p.drawRoundedRect(r, 3, 3)
    p.setPen(QColor(color))
    p.setFont(f)
    p.drawText(r, Qt.AlignmentFlag.AlignCenter, text)
    return w


def item_badges(item: MediaItem) -> list[str]:
    out = [item.quality] if item.quality in ("4K", "FHD", "HD") else []
    if item.is_hdr:
        out.append("HDR")
    if item.is_hevc:
        out.append("HEVC")
    return out


def item_meta(item: MediaItem) -> str:
    if item.kind == EPISODE:
        return item.episode_label
    parts = [item.year, f"★ {item.rating:.1f}" if item.rating else ""]
    if item.kind == LIVE:
        parts = ["Canlı", item.category]
    elif not any(parts):
        parts = [item.category]
    return " · ".join(x for x in parts if x)


# --------------------------------------------------------------------------- #
#  Görsel yükleyici
# --------------------------------------------------------------------------- #

class ImageLoader(QObject):
    """
    Afiş ve logoları arka planda indirir, istenen boyuta orada ölçekler.

    Kipler: "smart" kutuyu doldurur (oran uymuyorsa bulanık zemin üstüne sığdırır),
            "logo" saydam zeminde sığdırır, "wash" yalnızca bulanık zemin üretir.
    """

    loaded = pyqtSignal(object)                      # yeni gelen adreslerin kümesi
    _done = pyqtSignal(object, object)

    MAX_QUEUE = 500
    MAX_BYTES = 12 * 1024 * 1024
    RETRY_AFTER = 600

    def __init__(self, cache_dir: Path, threads: int = 6, memory_mb: int = 220):
        super().__init__()
        self._dir = cache_dir
        self._dir.mkdir(parents=True, exist_ok=True)
        self._mem: "OrderedDict[tuple, QPixmap]" = OrderedDict()
        self._mem_bytes, self._mem_limit = 0, memory_mb * 1024 * 1024
        self._pending: set[tuple] = set()
        self._failed: dict[str, float] = {}
        self._jobs: deque[tuple] = deque()
        self._cond = threading.Condition()
        self._closing = False
        self._batch: set[str] = set()
        self._flush = QTimer(self, singleShot=True, interval=40)
        self._flush.timeout.connect(self._emit_batch)
        self._done.connect(self._store, Qt.ConnectionType.QueuedConnection)
        for i in range(threads):
            threading.Thread(target=self._work, name=f"image-{i}", daemon=True).start()
        threading.Thread(target=self._trim_disk, name="image-trim", daemon=True).start()

    def get(self, url: str, w: float, h: float, mode: str = "smart", radius: int = 4,
            dpr: float = 1.0) -> Optional[QPixmap]:
        """Bellekteyse görseli döndürür; değilse sıraya alır ve None döndürür."""
        if not url:
            return None
        key = (url, round(w * dpr), round(h * dpr), mode, round(radius * dpr), dpr)
        pm = self._mem.get(key)
        if pm is not None:
            self._mem.move_to_end(key)
            return pm
        if key in self._pending:
            return None
        failed_at = self._failed.get(url)
        if failed_at is not None:
            if time.monotonic() - failed_at < self.RETRY_AFTER:
                return None
            del self._failed[url]
        self._pending.add(key)
        with self._cond:
            self._jobs.append(key)                   # en son istenen önce işlenir
            if len(self._jobs) > self.MAX_QUEUE:
                self._pending.discard(self._jobs.popleft())
            self._cond.notify()
        return None

    def close(self) -> None:
        with self._cond:
            self._closing = True
            self._jobs.clear()
            self._cond.notify_all()

    # -- UI iş parçacığı ----------------------------------------------------- #
    def _store(self, key: tuple, image: Optional[QImage]) -> None:
        self._pending.discard(key)
        if image is None:
            self._failed[key[0]] = time.monotonic()
            return
        pm = QPixmap.fromImage(image)
        self._mem[key] = pm
        self._mem_bytes += pm.width() * pm.height() * 4
        while self._mem_bytes > self._mem_limit and len(self._mem) > 1:
            _, old = self._mem.popitem(last=False)
            self._mem_bytes -= old.width() * old.height() * 4
        self._batch.add(key[0])
        if not self._flush.isActive():
            self._flush.start()

    def _emit_batch(self) -> None:
        batch, self._batch = self._batch, set()
        self.loaded.emit(batch)

    # -- Çalışan iş parçacıkları ---------------------------------------------- #
    def _work(self) -> None:
        session = requests.Session()
        session.headers["User-Agent"] = DEFAULT_USER_AGENT
        while True:
            with self._cond:
                while not self._jobs and not self._closing:
                    self._cond.wait()
                if self._closing:
                    return
                key = self._jobs.pop()
            image: Optional[QImage] = None
            try:
                raw = self._fetch(session, key[0])
                source = QImage.fromData(raw) if raw else QImage()
                if not source.isNull():
                    image = self._render(source, *key[1:])
            except Exception as exc:                 # bozuk görsel arayüzü etkilemesin
                log.debug("Görsel yüklenemedi: %s", type(exc).__name__)
            try:
                self._done.emit(key, image)
            except RuntimeError:                     # uygulama kapanıyor
                return

    def _fetch(self, session: requests.Session, url: str) -> bytes:
        path = self._dir / hashlib.sha1(url.encode("utf-8", "replace")).hexdigest()
        try:
            data = path.read_bytes()
            if data:
                return data
        except OSError:
            pass
        with session.get(url, timeout=(5, 12), stream=True) as resp:
            resp.raise_for_status()
            chunks, size = [], 0
            for chunk in resp.iter_content(65536):
                size += len(chunk)
                if size > self.MAX_BYTES:
                    return b""
                chunks.append(chunk)
        data = b"".join(chunks)
        if not QImage.fromData(data).isNull():
            try:
                path.write_bytes(data)
            except OSError:
                pass
        return data

    @staticmethod
    def _render(src: QImage, w: int, h: int, mode: str, radius: int, dpr: float) -> QImage:
        keep, smooth = Qt.AspectRatioMode, Qt.TransformationMode.SmoothTransformation
        if mode == "logo":
            k = min(w / src.width(), h / src.height(), 2.5)
            out = src.scaled(max(1, round(src.width() * k)), max(1, round(src.height() * k)),
                             keep.IgnoreAspectRatio, smooth)
            out = out.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
            out.setDevicePixelRatio(dpr)
            return out

        out = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
        out.fill(Qt.GlobalColor.transparent)
        p = QPainter(out)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        if radius:
            clip = QPainterPath()
            clip.addRoundedRect(QRectF(0, 0, w, h), radius, radius)
            p.setClipPath(clip)

        def cover(img: QImage) -> None:
            s = img.scaled(w, h, keep.KeepAspectRatioByExpanding, smooth)
            p.drawImage(QPoint((w - s.width()) // 2, (h - s.height()) // 2 if h > w else (h - s.height()) // 3), s)

        ratio = (src.width() / src.height()) / (w / h)
        fits = 0.72 <= ratio <= 1.6
        if mode == "wash" or not fits:
            tiny = src.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
            for edge in (28, 90):                    # küçült-büyüt: ucuz ve yumuşak bulanıklık
                tiny = tiny.scaled(edge, max(1, round(edge * h / w)), keep.IgnoreAspectRatio, smooth)
            p.fillRect(0, 0, w, h, QColor(CARD))
            cover(tiny)
            p.fillRect(0, 0, w, h, QColor(10, 10, 10, 120))
        if mode != "wash":
            if fits:
                cover(src)
            else:
                s = src.scaled(w, h, keep.KeepAspectRatio, smooth)
                p.drawImage((w - s.width()) // 2, (h - s.height()) // 2, s)
        p.end()
        out.setDevicePixelRatio(dpr)
        return out

    def _trim_disk(self, limit: int = 400 * 1024 * 1024) -> None:
        try:
            entries = sorted(((f.stat().st_mtime, f.stat().st_size, f) for f in self._dir.iterdir()),
                             key=lambda e: e[0])
            total = sum(e[1] for e in entries)
            for _, size, f in entries:
                if total <= limit:
                    break
                f.unlink(missing_ok=True)
                total -= size
        except OSError:
            pass


# --------------------------------------------------------------------------- #
#  Kart çizimi
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class CardStyle:
    w: int
    h: int
    name_h: int = 0
    poster: bool = False


WIDE = CardStyle(252, 142, 30)
POSTER = CardStyle(172, 258, 0, True)
POSTER_NAMED = CardStyle(172, 258, 34, True)
ZOOM = 0.11


def play_zone(r: QRectF) -> QRectF:
    d = 34 if r.width() > 200 else 32
    return QRectF(r.left() + 12, r.bottom() - d - 12, d, d)


def fav_zone(r: QRectF) -> QRectF:
    d = 30
    return QRectF(r.right() - d - 12, r.bottom() - d - 14, d, d)


def paint_card(p: QPainter, r: QRectF, item: MediaItem, t: float, style: CardStyle, images: ImageLoader,
               library: Optional[Library], dpr: float) -> None:
    """Tek bir kartı çizer. r: (zoom uygulanmış) dikdörtgen, t: 0-1 hover ilerlemesi."""
    if t > 0.02:
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(5):
            p.setBrush(QColor(0, 0, 0, round(34 * t)))
            g = 1.5 + i * 2.2
            p.drawRoundedRect(r.adjusted(-g, -g + 2, g, g + 2), 5 + g, 5 + g)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(CARD))
    p.drawRoundedRect(r, 4, 4)

    is_live = item.kind == LIVE
    if is_live:
        pm = images.get(item.logo, style.w - 76, style.h - 52, "logo", 0, dpr)
        if pm:
            k = r.width() / style.w
            w, h = pm.width() / pm.devicePixelRatio() * k, pm.height() / pm.devicePixelRatio() * k
            lift = 12 * t
            p.drawPixmap(QRectF(r.center().x() - w / 2, r.center().y() - h / 2 - lift, w, h), pm, QRectF(pm.rect()))
    else:
        pm = images.get(item.logo, style.w, style.h, "smart", 4, dpr)
        if pm:
            p.drawPixmap(r, pm, QRectF(pm.rect()))
    if not pm:
        p.setPen(QColor("#e6e6e6"))
        p.setFont(font(17 if style.poster else 18, 700))
        box = r.adjusted(16, 14, -16, -14 - 30 * t)
        p.drawText(box, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, item.display_name)

    badges = [b for b in item_badges(item) if b in ("4K", "HDR")]
    x = r.left() + 8
    for b in badges:
        x += draw_badge(p, x, r.top() + 8, b, h=17, fill="#101010", border=None) + 4

    progress = library.progress(item) if library and item.kind in (MOVIE, EPISODE) else 0.0
    if progress > 0.01:
        bar = QRectF(r.left() + 8, r.bottom() - 9, r.width() - 16, 3)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 90))
        p.drawRect(bar)
        p.setBrush(QColor(RED))
        p.drawRect(QRectF(bar.x(), bar.y(), bar.width() * progress, bar.height()))

    if t <= 0.02:
        return
    p.save()
    p.setOpacity(min(1.0, t))
    grad = QLinearGradient(0, r.bottom() - (170 if style.poster else 92), 0, r.bottom())
    grad.setColorAt(0, QColor(0, 0, 0, 0))
    grad.setColorAt(0.5, QColor(0, 0, 0, 225 if style.poster else 190))
    grad.setColorAt(1, QColor(0, 0, 0, 248))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(grad))
    p.drawRoundedRect(r, 4, 4)

    pz, fz = play_zone(r), fav_zone(r)
    p.setBrush(QColor(RED))
    p.drawEllipse(pz)
    draw_icon(p, "play", QRectF(pz.center().x() - 6.5, pz.center().y() - 8, 16, 16))
    p.setBrush(QColor(30, 30, 30, 200))
    p.setPen(QPen(QColor("#c8c8c8"), 1.4))
    p.drawEllipse(fz)
    draw_icon(p, "check" if library and library.is_favorite(item) else "plus",
              QRectF(fz.center().x() - 8, fz.center().y() - 8, 16, 16))

    # Hızlı oynat bilgisi
    if style.poster:
        tr = QRectF(r.left() + 12, pz.top() - 44, r.width() - 24, 38)
    else:
        tr = QRectF(pz.right() + 10, pz.top() - 2, fz.left() - pz.right() - 20, pz.height() + 4)
    resume = library.resume_point(item) if library and item.kind in (MOVIE, EPISODE) else 0
    meta = "Devam et" if resume else item_meta(item)
    if item.kind == EPISODE:
        meta = item.episode_label
    p.setPen(QColor(TEXT))
    f1, f2 = font(13, 700), font(11.5, 500)
    p.setFont(f1)
    p.drawText(tr.adjusted(0, 0, 0, -tr.height() / 2), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
               QFontMetricsF(f1).elidedText(item.display_name, Qt.TextElideMode.ElideRight, tr.width()))
    p.setPen(QColor(TEXT_2))
    p.setFont(f2)
    p.drawText(tr.adjusted(0, tr.height() / 2, 0, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
               QFontMetricsF(f2).elidedText(meta, Qt.TextElideMode.ElideRight, tr.width()))
    p.restore()

    p.setPen(QPen(QColor(229, 9, 20, round(255 * min(1, t))), 2.4))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(r, 4, 4)


def paint_name(p: QPainter, r: QRectF, item: MediaItem, t: float, style: CardStyle) -> None:
    if not style.name_h:
        return
    c = round(179 + 76 * t)
    p.setPen(QColor(c, c, c))
    f = font(13, 500)
    p.setFont(f)
    label = item.display_name + (f" · S{item.season} B{item.episode}" if item.kind == EPISODE else "")
    p.drawText(QRectF(r.left(), r.bottom() + 6, r.width(), 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
               QFontMetricsF(f).elidedText(label, Qt.TextElideMode.ElideRight, r.width()))


class HoverAnimator(QObject):
    """Kart başına 0-1 arası yumuşak hover değeri üretir."""

    def __init__(self, parent: QWidget, changed: Callable[[], None]):
        super().__init__(parent)
        self._t: dict[int, float] = {}
        self.target = -1
        self._changed = changed
        self._timer = QTimer(self, interval=15)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._step)

    def set_target(self, idx: int) -> None:
        if idx != self.target:
            self.target = idx
            if idx >= 0:
                self._t.setdefault(idx, 0.0)
            self._timer.start()

    def reset(self) -> None:
        self._t.clear()
        self.target = -1
        self._timer.stop()

    def value(self, idx: int) -> float:
        return self._t.get(idx, 0.0)

    @property
    def active(self) -> list[int]:
        return sorted((i for i, v in self._t.items() if v > 0), key=lambda i: self._t[i])

    def _step(self) -> None:
        moving = False
        for i in list(self._t):
            goal = 1.0 if i == self.target else 0.0
            v = self._t[i] + (goal - self._t[i]) * 0.24
            if abs(goal - v) < 0.015:
                v = goal
            else:
                moving = True
            if v <= 0:
                del self._t[i]
            else:
                self._t[i] = v
        if not moving:
            self._timer.stop()
        self._changed()


def zoomed(r: QRectF, t: float, bounds: QRectF) -> QRectF:
    """Kartı merkezinden büyütür; kenardaysa içeri kaydırır."""
    dx, dy = r.width() * ZOOM * t / 2, r.height() * ZOOM * t / 2
    out = r.adjusted(-dx, -dy, dx, dy)
    if t > 0:
        shift = max(0.0, bounds.left() - out.left()) - max(0.0, out.right() - bounds.right())
        out.translate(shift * t, 0)
    return out


# --------------------------------------------------------------------------- #
#  Yatay satır
# --------------------------------------------------------------------------- #

class CardRow(QWidget):
    activated = pyqtSignal(object, object)           # öğe, satırdaki liste
    playRequested = pyqtSignal(object, object)
    favoriteToggled = pyqtSignal(object)
    lingered = pyqtSignal(object)                    # fare kart üzerinde bekledi
    titleClicked = pyqtSignal()

    TITLE_H, PAD, GAP = 32, 26, 8

    def __init__(self, title: str, style: CardStyle, images: ImageLoader, link: bool = False):
        super().__init__()
        self.title, self.style_, self.images, self.link = title, style, images, link
        self.items: list[MediaItem] = []
        self.library: Optional[Library] = None
        self._offset = 0.0
        self._target = 0.0
        self._mouse = QPointF(-1, -1)
        self._hover = HoverAnimator(self, self.update)
        self._scroll = QVariantAnimation(self, duration=420)
        self._scroll.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._scroll.valueChanged.connect(self._on_scroll)
        self._linger = QTimer(self, singleShot=True, interval=650)
        self._linger.timeout.connect(self._emit_linger)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedHeight(self.TITLE_H + 2 * self.PAD + style.h + style.name_h)
        images.loaded.connect(self._on_images)

    def set_items(self, items: list[MediaItem], library: Optional[Library]) -> None:
        self.items, self.library = items, library
        self._hover.reset()
        self._offset = self._target = min(self._offset, self._max_offset())
        self.setVisible(bool(items))
        self.update()

    # -- Geometri ------------------------------------------------------------- #
    def _max_offset(self) -> float:
        step = self.style_.w + self.GAP
        return max(0.0, len(self.items) * step - self.GAP + 2 * MARGIN - self.width())

    def _base_rect(self, i: int) -> QRectF:
        return QRectF(MARGIN + i * (self.style_.w + self.GAP) - self._offset, self.TITLE_H + self.PAD,
                      self.style_.w, self.style_.h)

    def _card_rect(self, i: int) -> QRectF:
        return zoomed(self._base_rect(i), self._hover.value(i), QRectF(8, 0, self.width() - 16, self.height()))

    def _index_at(self, pos: QPointF) -> int:
        if self._hover.target >= 0 and self._card_rect(self._hover.target).contains(pos):
            return self._hover.target
        step = self.style_.w + self.GAP
        i = int((pos.x() - MARGIN + self._offset) // step)
        return i if 0 <= i < len(self.items) and self._base_rect(i).contains(pos) else -1

    def _arrow_at(self, pos: QPointF) -> int:
        band = QRectF(0, self.TITLE_H + self.PAD, self.width(), self.style_.h)
        if not band.contains(pos):
            return 0
        if pos.x() < MARGIN - 6 and self._target > 0:
            return -1
        if pos.x() > self.width() - MARGIN + 6 and self._target < self._max_offset() - 1:
            return 1
        return 0

    # -- Kaydırma --------------------------------------------------------------- #
    def scroll_to(self, target: float, animate: bool = True) -> None:
        self._target = max(0.0, min(self._max_offset(), target))
        self._scroll.stop()
        if animate:
            self._scroll.setStartValue(float(self._offset))
            self._scroll.setEndValue(float(self._target))
            self._scroll.start()
        else:
            self._on_scroll(self._target)

    def _on_scroll(self, value: float) -> None:
        self._offset = float(value)
        self.update()

    def page(self, direction: int) -> None:
        step = self.style_.w + self.GAP
        per_page = max(1, int((self.width() - 2 * MARGIN) // step))
        self.scroll_to(round((self._target + direction * per_page * step) / step) * step)

    # -- Olaylar ------------------------------------------------------------------ #
    def _on_images(self, urls: set) -> None:
        if self.isVisible() and any(i.logo in urls for i in self._visible_items()):
            self.update()

    def _visible_range(self) -> range:
        step = self.style_.w + self.GAP
        first = max(0, int((self._offset - MARGIN - step) // step))
        return range(first, min(len(self.items), first + int(self.width() // step) + 4))

    def _visible_items(self) -> list[MediaItem]:
        r = self._visible_range()
        return self.items[r.start:r.stop]

    def mouseMoveEvent(self, e) -> None:
        self._mouse = e.position()
        arrow = self._arrow_at(self._mouse)
        idx = -1 if arrow else self._index_at(self._mouse)
        if idx != self._hover.target:
            self._hover.set_target(idx)
            self._linger.start() if idx >= 0 else self._linger.stop()
        on_title = self.link and self._mouse.y() < self.TITLE_H + 6 and self._mouse.x() < 420
        self.setCursor(Qt.CursorShape.PointingHandCursor if idx >= 0 or arrow or on_title
                       else Qt.CursorShape.ArrowCursor)
        self.update()

    def leaveEvent(self, e) -> None:
        self._mouse = QPointF(-1, -1)
        self._hover.set_target(-1)
        self._linger.stop()
        self.update()

    def mousePressEvent(self, e) -> None:
        if e.button() != Qt.MouseButton.LeftButton:
            return
        pos = e.position()
        arrow = self._arrow_at(pos)
        if arrow:
            self.page(arrow)
            return
        idx = self._index_at(pos)
        if idx >= 0:
            self._click(idx, pos)
        elif self.link and pos.y() < self.TITLE_H + 6 and pos.x() < 420:
            self.titleClicked.emit()

    def _click(self, idx: int, pos: QPointF) -> None:
        r, item = self._card_rect(idx), self.items[idx]
        if self._hover.value(idx) > 0.4 and fav_zone(r).adjusted(-4, -4, 4, 4).contains(pos):
            self.favoriteToggled.emit(item)
        elif self._hover.value(idx) > 0.4 and play_zone(r).adjusted(-4, -4, 4, 4).contains(pos):
            self.playRequested.emit(item, self.items)
        else:
            self.activated.emit(item, self.items)
        self.update()

    def wheelEvent(self, e) -> None:
        d = e.angleDelta()
        horizontal = d.x() or (d.y() if e.modifiers() & Qt.KeyboardModifier.ShiftModifier else 0)
        if horizontal and abs(d.x()) >= abs(d.y()) or (horizontal and e.modifiers()):
            self.scroll_to(self._target - horizontal * 1.6)
            e.accept()
        else:
            e.ignore()                               # dikey kaydırma sayfaya aittir

    def _emit_linger(self) -> None:
        if 0 <= self._hover.target < len(self.items):
            self.lingered.emit(self.items[self._hover.target])

    def keyPressEvent(self, e) -> None:
        k, cur = e.key(), self._hover.target
        if k in (Qt.Key.Key_Left, Qt.Key.Key_Right) and self.items:
            cur = max(0, min(len(self.items) - 1, cur + (1 if k == Qt.Key.Key_Right else -1)))
            self._hover.set_target(cur)
            self._linger.start()
            left = MARGIN + cur * (self.style_.w + self.GAP)
            if left - self._target < MARGIN:
                self.scroll_to(left - MARGIN)
            elif left + self.style_.w - self._target > self.width() - MARGIN:
                self.scroll_to(left + self.style_.w - self.width() + MARGIN)
        elif k in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and 0 <= cur < len(self.items):
            self.activated.emit(self.items[cur], self.items)
        else:
            e.ignore()

    def focusInEvent(self, e) -> None:
        if e.reason() != Qt.FocusReason.MouseFocusReason and self._hover.target < 0 and self.items:
            self._hover.set_target(self._visible_range().start)

    def focusOutEvent(self, e) -> None:
        if not self.underMouse():
            self._hover.set_target(-1)

    def resizeEvent(self, e) -> None:
        if self._offset > self._max_offset():
            self.scroll_to(self._max_offset(), animate=False)

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        dpr = self.devicePixelRatioF()
        tf = font(19, 700)
        p.setFont(tf)
        p.setPen(QColor("#e5e5e5"))
        p.drawText(QRectF(MARGIN, 0, self.width(), self.TITLE_H), Qt.AlignmentFlag.AlignVCenter, self.title)
        if self.link and 0 <= self._mouse.y() < self.TITLE_H + 6 and self._mouse.x() < 420:
            x = MARGIN + QFontMetricsF(tf).horizontalAdvance(self.title) + 14
            p.setFont(font(13, 600))
            p.setPen(QColor(TEXT_2))
            p.drawText(QRectF(x, 2, 200, self.TITLE_H), Qt.AlignmentFlag.AlignVCenter, "Tümünü gör")
            draw_icon(p, "right", QRectF(x + 78, 11, 13, 13), TEXT_2)

        zoom = self._hover.active
        for i in [i for i in self._visible_range() if i not in zoom] + [i for i in zoom if i < len(self.items)]:
            t = self._hover.value(i)
            r = self._card_rect(i)
            paint_card(p, r, self.items[i], t, self.style_, self.images, self.library, dpr)
            paint_name(p, r, self.items[i], t, self.style_)

        if self._mouse.x() >= 0:
            arrow = self._arrow_at(self._mouse)
            for side, on in ((-1, self._target > 0), (1, self._target < self._max_offset() - 1)):
                if not on:
                    continue
                w = MARGIN - 8
                r = QRectF(0 if side < 0 else self.width() - w, self.TITLE_H + self.PAD, w, self.style_.h)
                p.fillRect(r, QColor(20, 20, 20, 215 if arrow == side else 150))
                s = 30 if arrow == side else 24
                draw_icon(p, "left" if side < 0 else "right",
                          QRectF(r.center().x() - s / 2, r.center().y() - s / 2, s, s))
        p.end()


# --------------------------------------------------------------------------- #
#  Sanallaştırılmış ızgara
# --------------------------------------------------------------------------- #

class SmoothScroll(QObject):
    """Fare tekerleği için ivmeli dikey kaydırma."""

    def __init__(self, bar: QScrollBar):
        super().__init__(bar)
        self._bar = bar
        self._target = 0.0
        self._anim = QPropertyAnimation(bar, b"value", self)
        self._anim.setDuration(300)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def wheel(self, e) -> None:
        if not e.pixelDelta().isNull() and e.phase() != Qt.ScrollPhase.NoScrollPhase:
            self._anim.stop()                        # dokunmatik yüzey: sistem ivmesini kullan
            self._bar.setValue(self._bar.value() - e.pixelDelta().y())
        else:
            self.by(-e.angleDelta().y() * 1.5)
        e.accept()

    def by(self, dy: float) -> None:
        base = self._target if self._anim.state() == QPropertyAnimation.State.Running else self._bar.value()
        self.to(base + dy)

    def to(self, value: float) -> None:
        self._target = max(self._bar.minimum(), min(self._bar.maximum(), value))
        self._anim.stop()
        self._anim.setStartValue(self._bar.value())
        self._anim.setEndValue(int(self._target))
        self._anim.start()


class SmoothScrollArea(QScrollArea):
    def __init__(self) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.viewport().setAutoFillBackground(False)
        self.smooth = SmoothScroll(self.verticalScrollBar())

    def wheelEvent(self, e) -> None:
        self.smooth.wheel(e)


class CardGrid(QAbstractScrollArea):
    activated = pyqtSignal(object, object)
    playRequested = pyqtSignal(object, object)
    favoriteToggled = pyqtSignal(object)

    TOP, GAP_X, GAP_Y, SIDE = 18, 12, 22, 22

    def __init__(self, images: ImageLoader):
        super().__init__()
        self.images = images
        self.items: list[MediaItem] = []
        self.library: Optional[Library] = None
        self.style_ = WIDE
        self.empty_text = ""
        self._cols, self._gap = 1, float(self.GAP_X)
        self._hover = HoverAnimator(self, self.viewport().update)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.viewport().setMouseTracking(True)
        self.viewport().setAutoFillBackground(False)
        self.smooth = SmoothScroll(self.verticalScrollBar())
        self.verticalScrollBar().valueChanged.connect(self._scrolled)
        images.loaded.connect(self._on_images)

    def set_items(self, items: list[MediaItem], style: CardStyle, library: Optional[Library],
                  keep_scroll: bool = False) -> None:
        self.items, self.style_, self.library = items, style, library
        self._hover.reset()
        self._relayout()
        if not keep_scroll:
            self.verticalScrollBar().setValue(0)
        self.viewport().update()

    # -- Geometri -------------------------------------------------------------- #
    def _relayout(self) -> None:
        w = self.viewport().width() - 2 * self.SIDE
        self._cols = max(1, int((w + self.GAP_X) // (self.style_.w + self.GAP_X)))
        self._gap = (w - self._cols * self.style_.w) / (self._cols - 1) if self._cols > 1 else 0
        self._gap = min(self._gap, 40)
        rows = math.ceil(len(self.items) / self._cols)
        total = self.TOP * 2 + rows * self._row_h
        bar = self.verticalScrollBar()
        bar.setPageStep(self.viewport().height())
        bar.setSingleStep(self._row_h // 3)
        bar.setRange(0, max(0, total - self.viewport().height()))

    @property
    def _row_h(self) -> int:
        return self.style_.h + self.style_.name_h + self.GAP_Y

    def _base_rect(self, i: int) -> QRectF:
        row, col = divmod(i, self._cols)
        return QRectF(self.SIDE + col * (self.style_.w + self._gap),
                      self.TOP + row * self._row_h - self.verticalScrollBar().value(), self.style_.w, self.style_.h)

    def _card_rect(self, i: int) -> QRectF:
        return zoomed(self._base_rect(i), self._hover.value(i), QRectF(4, 0, self.viewport().width() - 8, 1))

    def _index_at(self, pos: QPointF) -> int:
        if 0 <= self._hover.target < len(self.items) and self._card_rect(self._hover.target).contains(pos):
            return self._hover.target
        col = int((pos.x() - self.SIDE) // (self.style_.w + self._gap)) if pos.x() >= self.SIDE else -1
        row = int((pos.y() - self.TOP + self.verticalScrollBar().value()) // self._row_h)
        i = row * self._cols + col
        ok = 0 <= col < self._cols and 0 <= i < len(self.items) and self._base_rect(i).contains(pos)
        return i if ok else -1

    def _visible_range(self) -> range:
        y = self.verticalScrollBar().value() - self.TOP
        first = max(0, int(y // self._row_h)) * self._cols
        rows = self.viewport().height() // self._row_h + 2
        return range(first, min(len(self.items), first + int(rows) * self._cols))

    # -- Olaylar ------------------------------------------------------------------ #
    def _on_images(self, urls: set) -> None:
        if self.isVisible():
            r = self._visible_range()
            if any(i.logo in urls for i in self.items[r.start:r.stop]):
                self.viewport().update()

    def _scrolled(self) -> None:
        if self.viewport().underMouse():
            pos = self.viewport().mapFromGlobal(self.cursor().pos())
            self._hover.set_target(self._index_at(QPointF(pos)))
        self.viewport().update()

    def scrollContentsBy(self, dx: int, dy: int) -> None:
        self.viewport().update()

    def resizeEvent(self, e) -> None:
        self._relayout()

    def wheelEvent(self, e) -> None:
        self.smooth.wheel(e)

    def mouseMoveEvent(self, e) -> None:
        idx = self._index_at(e.position())
        self._hover.set_target(idx)
        self.viewport().setCursor(Qt.CursorShape.PointingHandCursor if idx >= 0 else Qt.CursorShape.ArrowCursor)

    def viewportEvent(self, e) -> bool:
        if e.type() == QEvent.Type.Leave:
            self._hover.set_target(-1)
        return super().viewportEvent(e)

    def mousePressEvent(self, e) -> None:
        if e.button() != Qt.MouseButton.LeftButton:
            return
        idx = self._index_at(e.position())
        if idx < 0:
            return
        r, item, hot = self._card_rect(idx), self.items[idx], self._hover.value(idx) > 0.4
        if hot and fav_zone(r).adjusted(-4, -4, 4, 4).contains(e.position()):
            self.favoriteToggled.emit(item)
        elif hot and play_zone(r).adjusted(-4, -4, 4, 4).contains(e.position()):
            self.playRequested.emit(item, self.items)
        else:
            self.activated.emit(item, self.items)
        self.viewport().update()

    def keyPressEvent(self, e) -> None:
        step = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1, Qt.Key.Key_Up: -self._cols,
                Qt.Key.Key_Down: self._cols}.get(e.key())
        cur = self._hover.target
        if step is not None and self.items:
            nxt = self._visible_range().start if cur < 0 else cur + step
            if 0 <= nxt < len(self.items):
                self._hover.set_target(nxt)
                r = self._base_rect(nxt)
                if r.top() < 20:
                    self.smooth.by(r.top() - 20)
                elif r.bottom() + self.style_.name_h > self.viewport().height() - 16:
                    self.smooth.by(r.bottom() + self.style_.name_h - self.viewport().height() + 16)
        elif e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and 0 <= cur < len(self.items):
            self.activated.emit(self.items[cur], self.items)
        elif e.key() in (Qt.Key.Key_PageDown, Qt.Key.Key_PageUp):
            self.smooth.by(self.viewport().height() * (0.9 if e.key() == Qt.Key.Key_PageDown else -0.9))
        else:
            e.ignore()

    def paintEvent(self, e) -> None:
        p = QPainter(self.viewport())
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        if not self.items:
            p.setPen(QColor(TEXT_2))
            p.setFont(font(16))
            p.drawText(self.viewport().rect().adjusted(40, 0, -40, -80),
                       Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.empty_text)
            p.end()
            return
        dpr = self.devicePixelRatioF()
        zoom = self._hover.active
        order = [i for i in self._visible_range() if i not in zoom] + [i for i in zoom if i < len(self.items)]
        for i in order:
            t = self._hover.value(i)
            r = self._card_rect(i)
            paint_card(p, r, self.items[i], t, self.style_, self.images, self.library, dpr)
            paint_name(p, r, self.items[i], t, self.style_)
        p.end()


# --------------------------------------------------------------------------- #
#  Hero alanı
# --------------------------------------------------------------------------- #

class HeroBanner(QWidget):
    playClicked = pyqtSignal(object)
    listClicked = pyqtSignal(object)
    opened = pyqtSignal(object)
    itemShown = pyqtSignal(object)

    ROTATE_MS = 11000

    def __init__(self, images: ImageLoader):
        super().__init__()
        self.images = images
        self.items: list[MediaItem] = []
        self.library: Optional[Library] = None
        self.item: Optional[MediaItem] = None
        self._plot = ""
        self._backdrop = ""
        self._scene: Optional[QPixmap] = None
        self._previous: Optional[QPixmap] = None
        self._index = 0

        self.play_btn = QPushButton("  Oynat")
        self.play_btn.setIcon(icon("play", 20))
        self.play_btn.setProperty("kind", "primary")
        self.list_btn = QPushButton("  Listeme Ekle")
        for b in (self.play_btn, self.list_btn):
            b.setParent(self)
            b.setProperty("scale", "large")
            b.setIconSize(QSize(20, 20))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
        self.play_btn.clicked.connect(lambda: self.item and self.playClicked.emit(self.item))
        self.list_btn.clicked.connect(lambda: self.item and self.listClicked.emit(self.item))

        self._fade = QVariantAnimation(self, duration=520)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.valueChanged.connect(lambda *_: self.update())
        self._rotate = QTimer(self, interval=self.ROTATE_MS)
        self._rotate.timeout.connect(self._next)
        images.loaded.connect(self._on_images)
        self.setMouseTracking(True)

    # -- İçerik ---------------------------------------------------------------- #
    def set_items(self, items: list[MediaItem], library: Library) -> None:
        self.items, self.library = items, library
        self._index = 0
        if items:
            self.show_item(items[0])
            self.set_active(True)

    def set_active(self, on: bool) -> None:
        """Sayfa görünmüyorken döndürmeyi durdurur."""
        self._rotate.start() if on and len(self.items) > 1 else self._rotate.stop()

    def _next(self) -> None:
        if self.items and not self.play_btn.underMouse() and not self.list_btn.underMouse():
            self._index = (self._index + 1) % len(self.items)
            self.show_item(self.items[self._index])

    def select(self, item: MediaItem) -> None:
        """Kullanıcının satırda üzerinde durduğu içerik; otomatik döndürmeyi baştan başlatır."""
        if self._rotate.isActive():
            self._rotate.start(self.ROTATE_MS * 3)
        self.show_item(item)

    def show_item(self, item: MediaItem) -> None:
        if self.item is not None and self.item.uid == item.uid:
            return
        self._previous, self._scene = self._scene, None
        self.item, self._plot, self._backdrop = item, item.plot, item.backdrop
        self._fade.stop()
        self._fade.start()
        self.refresh_state()
        self._place_buttons()
        self.itemShown.emit(item)

    def set_details(self, uid: str, plot: str, backdrop: str) -> None:
        if self.item is None or self.item.uid != uid:
            return
        self._plot = plot or self._plot
        if backdrop and backdrop != self._backdrop:
            self._backdrop = backdrop
            self._scene = None
        self.update()

    def refresh_state(self) -> None:
        if self.item is None:
            return
        fav = bool(self.library and self.library.is_favorite(self.item))
        self.list_btn.setText("  Listemde" if fav else "  Listeme Ekle")
        self.list_btn.setIcon(icon("check" if fav else "plus", 20))
        resume = self.library.resume_point(self.item) if self.library else 0
        self.play_btn.setText("  Devam Et" if resume else "  Oynat")
        self._place_buttons()

    # -- Yerleşim ve çizim -------------------------------------------------------- #
    def _on_images(self, urls: set) -> None:
        if self.item and (self._backdrop in urls or self.item.logo in urls):
            self._scene = None
            self.update()

    def resizeEvent(self, e) -> None:
        self._scene = self._previous = None
        self._place_buttons()

    def _place_buttons(self) -> None:
        y = self.height() - 128
        self.play_btn.adjustSize()
        self.list_btn.adjustSize()
        self.play_btn.move(MARGIN, y)
        self.list_btn.move(MARGIN + self.play_btn.width() + 12, y)

    def mousePressEvent(self, e) -> None:
        dot = self._dot_at(e.position())
        if dot >= 0:
            self._index = dot
            self.show_item(self.items[dot])
            self.set_active(True)
        elif self.item and e.button() == Qt.MouseButton.LeftButton and NAV_HEIGHT < e.position().y() < self.height() - 90:
            self.opened.emit(self.item)

    def _dot_rect(self, i: int) -> QRectF:
        n = len(self.items)
        return QRectF(self.width() - MARGIN - (n - i) * 26, self.height() - 108, 20, 3)

    def _dot_at(self, pos: QPointF) -> int:
        if len(self.items) > 1:
            for i in range(len(self.items)):
                if self._dot_rect(i).adjusted(-3, -10, 3, 10).contains(pos):
                    return i
        return -1

    def _compose(self) -> QPixmap:
        dpr = self.devicePixelRatioF()
        w, h = self.width(), self.height()
        pm = QPixmap(round(w * dpr), round(h * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(QColor(BG))
        item = self.item
        if item is None:
            return pm
        p = QPainter(pm)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        full = QRectF(0, 0, w, h)
        art = self.images.get(self._backdrop, w, h, "smart", 0, dpr) if self._backdrop else None
        if art:
            p.drawPixmap(full, art, QRectF(art.rect()))
        elif item.logo:
            wash = self.images.get(item.logo, w, h, "wash", 0, dpr)
            if wash:
                p.setOpacity(0.55 if item.kind == LIVE else 0.9)
                p.drawPixmap(full, wash, QRectF(wash.rect()))
                p.setOpacity(1)
            if item.kind == LIVE:
                bw, bh = min(460, w * 0.34), min(250, h * 0.42)
                logo = self.images.get(item.logo, bw, bh, "logo", 0, dpr)
                if logo:
                    lw, lh = logo.width() / dpr, logo.height() / dpr
                    p.drawPixmap(QRectF(w - MARGIN - 40 - (bw + lw) / 2, h * 0.42 - lh / 2, lw, lh),
                                 logo, QRectF(logo.rect()))
            else:
                ph = min(h - NAV_HEIGHT - 130, 400)
                pw = ph * 2 / 3
                poster = self.images.get(item.logo, pw, ph, "smart", 6, dpr)
                if poster:
                    p.drawPixmap(QRectF(w - MARGIN - 60 - pw, NAV_HEIGHT + 10, pw, ph), poster, QRectF(poster.rect()))
        side = QLinearGradient(0, 0, w * 0.72, 0)
        side.setColorAt(0, QColor(20, 20, 20, 235))
        side.setColorAt(0.5, QColor(20, 20, 20, 130))
        side.setColorAt(1, QColor(20, 20, 20, 0))
        p.fillRect(full, QBrush(side))
        base = QColor(BG)
        fade = QLinearGradient(0, h * 0.52, 0, h)
        for stop, alpha in ((0, 0), (0.35, 70), (0.7, 200), (1, 255)):
            fade.setColorAt(stop, QColor(base.red(), base.green(), base.blue(), alpha))
        p.fillRect(full, QBrush(fade))
        p.end()
        return pm

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        if self.item is None:
            p.fillRect(self.rect(), QColor(BG))
            p.end()
            return
        if self._scene is None or self._scene.devicePixelRatio() != self.devicePixelRatioF():
            self._scene = self._compose()
        t = float(self._fade.currentValue() or 0.0) if self._fade.state() == QVariantAnimation.State.Running else 1.0
        if self._previous is not None and t < 1:
            p.drawPixmap(0, 0, self._previous)
            p.setOpacity(t)
        p.drawPixmap(0, 0, self._scene)
        p.setOpacity(t)

        item, y = self.item, self.height() - 146.0
        width = min(self.width() * 0.46, 640.0)
        # Aşağıdan yukarıya: açıklama, rozetler, başlık
        plot_f = font(16, 400)
        fm = QFontMetricsF(plot_f)
        if self._plot:
            lines = _wrap(self._plot, fm, width, 3)
            y -= len(lines) * 23
            p.setFont(plot_f)
            p.setPen(QColor("#e8e8e8"))
            for i, line in enumerate(lines):
                p.drawText(QPointF(MARGIN, y + 17 + i * 23), line)
            y -= 14
        y -= 22
        x = float(MARGIN)
        if item.kind == LIVE:
            x += draw_badge(p, x, y, "CANLI", h=22, fill=RED, border=None) + 8
        for b in item_badges(item):
            x += draw_badge(p, x, y, b, h=22) + 8
        meta_f = font(14.5, 600)
        p.setFont(meta_f)
        meta = item.category if item.kind == LIVE else " · ".join(
            v for v in (item.year, f"★ {item.rating:.1f}" if item.rating else "", item.category) if v)
        p.setPen(QColor("#d6d6d6"))
        p.drawText(QRectF(x + (4 if x > MARGIN else 0), y, self.width() * 0.5, 22), Qt.AlignmentFlag.AlignVCenter, meta)
        y -= 14
        size = 54 if len(item.display_name) < 22 else 42 if len(item.display_name) < 40 else 34
        title_f = font(size, 800, -0.6)
        lines = _wrap(item.display_name, QFontMetricsF(title_f), self.width() * 0.56, 2)
        lh = size * 1.12
        y -= len(lines) * lh
        p.setFont(title_f)
        p.setPen(QColor(TEXT))
        for i, line in enumerate(lines):
            p.drawText(QPointF(MARGIN - 2, y + size * 0.92 + i * lh), line)

        p.setOpacity(1)
        if len(self.items) > 1:
            p.setPen(Qt.PenStyle.NoPen)
            for i, it in enumerate(self.items):
                p.setBrush(QColor(RED) if it.uid == item.uid else QColor(255, 255, 255, 80))
                p.drawRoundedRect(self._dot_rect(i), 1.5, 1.5)
        p.end()


def _wrap(text: str, fm: QFontMetricsF, width: float, max_lines: int) -> list[str]:
    """Metni satırlara böler, sığmayan kısmı üç nokta ile keser."""
    words, lines, cur = text.split(), [], ""
    for i, w in enumerate(words):
        trial = f"{cur} {w}".strip()
        if fm.horizontalAdvance(trial) <= width or not cur:
            cur = trial
            continue
        lines.append(cur)
        cur = w
        if len(lines) == max_lines:
            rest = lines.pop() + " " + " ".join(words[i:])
            return lines + [fm.elidedText(rest, Qt.TextElideMode.ElideRight, width)]
    return lines + [fm.elidedText(cur, Qt.TextElideMode.ElideRight, width)] if cur else lines


# --------------------------------------------------------------------------- #
#  Üst çubuk
# --------------------------------------------------------------------------- #

class BrandButton(QAbstractButton):
    def __init__(self, height: float = 22):
        super().__init__()
        self._h = height
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        probe = QPixmap(4, 4)
        p = QPainter(probe)
        self._w = draw_brand(p, 0, 0, height)
        p.end()
        self.setFixedSize(math.ceil(self._w) + 8, NAV_HEIGHT if height < 30 else int(height * 2.4))
        self.setToolTip("Ana sayfa")
        self.setAccessibleName(APP_NAME)

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        draw_brand(p, 4, self.height() / 2, self._h, RED_HOVER if self.underMouse() else RED)
        p.end()


class IconButton(QPushButton):
    def __init__(self, name: str, tip: str, size: int = 22, box: int = 40):
        super().__init__()
        self._name, self._size = "", size
        self.set_icon(name)
        self.setIconSize(QSize(size, size))
        self.setToolTip(tip)
        self.setAccessibleName(tip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet(f"QPushButton {{ background: transparent; border-radius: {box // 2}px; padding: 0;"
                           f" min-height: {box}px; max-height: {box}px; min-width: {box}px; max-width: {box}px; }}"
                           "QPushButton:hover { background: rgba(255,255,255,0.16); }"
                           "QPushButton:focus { border: 2px solid #ffffff; }")

    def set_icon(self, name: str) -> None:
        if name != self._name:
            self._name = name
            self.setIcon(icon(name, self._size))


class NavBar(QWidget):
    navigated = pyqtSignal(str)
    searched = pyqtSignal(str)
    searchClosed = pyqtSignal()
    accountClicked = pyqtSignal(QPoint)
    settingsClicked = pyqtSignal()

    LINKS = (("home", "Ana Sayfa"), (LIVE, "Canlı TV"), (MOVIE, "Filmler"), (SERIES, "Diziler"), ("list", "Listem"))

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setFixedHeight(NAV_HEIGHT)
        self._solid = 0.0
        row = QHBoxLayout(self)
        row.setContentsMargins(MARGIN - 4, 0, MARGIN - 12, 0)
        row.setSpacing(0)
        brand = BrandButton()
        brand.clicked.connect(lambda: self.navigated.emit("home"))
        row.addWidget(brand)
        row.addSpacing(26)
        self._links: dict[str, QPushButton] = {}
        for key, text in self.LINKS:
            b = QPushButton(text)
            b.setProperty("kind", "nav")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            if key == "list":
                b.setToolTip("Favorileriniz")
            b.clicked.connect(lambda _=False, k=key: self.navigated.emit(k))
            self._links[key] = b
            row.addWidget(b)
        row.addStretch(1)

        self.search = QLineEdit()
        self.search.setObjectName("navSearch")
        self.search.setPlaceholderText("Kanal, film veya dizi ara")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(0)
        self.search.hide()
        self._grow = QVariantAnimation(self, duration=220)
        self._grow.valueChanged.connect(lambda v: self.search.setFixedWidth(int(v)))
        self._grow.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._debounce = QTimer(self, singleShot=True, interval=130)
        self._debounce.timeout.connect(self._emit_search)
        self.search.textChanged.connect(lambda _: self._debounce.start())
        self.search.installEventFilter(self)
        row.addWidget(self.search)
        self.search_btn = IconButton("search", "Ara (Ctrl+F)")
        self.search_btn.clicked.connect(self.open_search)
        row.addWidget(self.search_btn)
        row.addSpacing(6)

        self.account_btn = QPushButton("Hesap")
        self.account_btn.setProperty("kind", "ghost")
        self.account_btn.setIcon(icon("user", 20))
        self.account_btn.setToolTip("Hesap / oynatma listesi seç")
        self.account_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.account_btn.clicked.connect(lambda: self.accountClicked.emit(
            self.account_btn.mapToGlobal(QPoint(0, self.account_btn.height() + 6))))
        row.addWidget(self.account_btn)
        row.addSpacing(6)
        settings_btn = IconButton("settings", "Ayarlar")
        settings_btn.clicked.connect(self.settingsClicked)
        row.addWidget(settings_btn)

    def set_active(self, key: str) -> None:
        for k, b in self._links.items():
            b.setChecked(k == key)

    def set_enabled(self, on: bool) -> None:
        for b in (*self._links.values(), self.search_btn):
            b.setEnabled(on)

    def set_account(self, name: str) -> None:
        f = QFontMetricsF(self.account_btn.font())
        self.account_btn.setText(" " + f.elidedText(name or "Hesap", Qt.TextElideMode.ElideRight, 150))

    def set_scroll(self, value: float) -> None:
        solid = max(0.0, min(1.0, value / 140))
        if solid != self._solid:
            self._solid = solid
            self.update()

    # -- Arama ------------------------------------------------------------------ #
    def open_search(self) -> None:
        if not self.search.isVisible():
            self.search.show()
            self._grow.stop()
            self._grow.setStartValue(0)
            self._grow.setEndValue(290)
            self._grow.start()
        self.search.setFocus()
        self.search.selectAll()

    def close_search(self) -> None:
        self._debounce.stop()
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self._grow.stop()
        self.search.hide()
        self.search.setFixedWidth(0)

    def _emit_search(self) -> None:
        text = self.search.text().strip()
        self.searched.emit(text) if text else self.searchClosed.emit()

    def eventFilter(self, obj: QObject, e: QEvent) -> bool:
        if obj is self.search:
            if e.type() == QEvent.Type.KeyPress and e.key() == Qt.Key.Key_Escape:
                self.close_search()
                self.searchClosed.emit()
                return True
            if e.type() == QEvent.Type.FocusOut and not self.search.text():
                self.close_search()
        return super().eventFilter(obj, e)

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        if self._solid < 1:
            g = QLinearGradient(0, 0, 0, self.height())
            g.setColorAt(0, QColor(0, 0, 0, round(190 * (1 - self._solid))))
            g.setColorAt(1, QColor(0, 0, 0, 0))
            p.fillRect(self.rect(), QBrush(g))
        c = QColor(BG)
        c.setAlpha(round(255 * self._solid))
        p.fillRect(self.rect(), c)
        p.end()


# --------------------------------------------------------------------------- #
#  Küçük bileşenler
# --------------------------------------------------------------------------- #

class Spinner(QWidget):
    def __init__(self, size: int = 56):
        super().__init__()
        self.setFixedSize(size, size)
        self._angle = 0
        self._timer = QTimer(self, interval=16)
        self._timer.timeout.connect(self._spin)

    def showEvent(self, e) -> None:
        self._timer.start()

    def hideEvent(self, e) -> None:
        self._timer.stop()

    def _spin(self) -> None:
        self._angle = (self._angle - 7) % 360
        self.update()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = max(3.0, self.width() / 14)
        r = QRectF(self.rect()).adjusted(w, w, -w, -w)
        p.setPen(QPen(QColor(255, 255, 255, 36), w))
        p.drawEllipse(r)
        pen = QPen(QColor(RED), w)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawArc(r, self._angle * 16, 100 * 16)
        p.end()


class Switch(QAbstractButton):
    """Açık/kapalı anahtarı."""

    def __init__(self, checked: bool = False):
        super().__init__()
        self.setCheckable(True)
        self.setChecked(checked)
        self.setFixedSize(46, 26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor(TEXT), 2) if self.hasFocus() else Qt.PenStyle.NoPen)
        p.setBrush(QColor(RED if self.isChecked() else "#555555"))
        p.drawRoundedRect(QRectF(1, 2, 44, 22), 11, 11)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(TEXT))
        p.drawEllipse(QRectF(25 if self.isChecked() else 4, 5, 16, 16))
        p.end()


def clock(seconds: float) -> str:
    s = max(0, int(seconds))
    h, m, s = s // 3600, s // 60 % 60, s % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


class SeekBar(QWidget):
    """İnce kırmızı ilerleme çubuğu. Canlı yayında programın ilerlemesini gösterir, sarılamaz."""

    seekRequested = pyqtSignal(float)

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(26)
        self.setMouseTracking(True)
        self.pos_, self.dur, self.buffer = 0.0, 0.0, 0.0
        self.seekable = False
        self._drag: Optional[float] = None
        self._hover = -1.0

    def set_values(self, pos: float, dur: float, buffer: float, seekable: bool) -> None:
        self.pos_, self.dur, self.buffer, self.seekable = pos, dur, buffer, seekable
        self.setCursor(Qt.CursorShape.PointingHandCursor if seekable else Qt.CursorShape.ArrowCursor)
        self.update()

    @property
    def dragging(self) -> bool:
        return self._drag is not None

    def _at(self, x: float) -> float:
        return max(0.0, min(1.0, x / max(1, self.width()))) * self.dur

    def mousePressEvent(self, e) -> None:
        if self.seekable and self.dur > 0:
            self._drag = self._at(e.position().x())
            self.update()

    def mouseMoveEvent(self, e) -> None:
        self._hover = e.position().x()
        if self._drag is not None:
            self._drag = self._at(self._hover)
        self.update()

    def mouseReleaseEvent(self, e) -> None:
        if self._drag is not None:
            self.pos_ = self._drag
            self.seekRequested.emit(self._drag)
            self._drag = None
            self.update()

    def leaveEvent(self, e) -> None:
        self._hover = -1
        self.update()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        hot = self.seekable and (self._hover >= 0 or self.dragging)
        h, w, cy = (5 if hot else 3), self.width(), 18
        track = QRectF(0, cy - h / 2, w, h)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 70))
        p.drawRoundedRect(track, h / 2, h / 2)
        if self.dur > 0:
            cur = self._drag if self._drag is not None else self.pos_
            frac = max(0.0, min(1.0, cur / self.dur))
            buf = max(frac, min(1.0, (self.pos_ + self.buffer) / self.dur))
            if self.seekable:
                p.setBrush(QColor(255, 255, 255, 90))
                p.drawRoundedRect(QRectF(0, track.y(), w * buf, h), h / 2, h / 2)
            p.setBrush(QColor(RED))
            p.drawRoundedRect(QRectF(0, track.y(), w * frac, h), h / 2, h / 2)
            if hot:
                p.drawEllipse(QPointF(max(7, min(w - 7, w * frac)), cy), 7, 7)
                at = cur if self.dragging else self._at(self._hover)
                x = max(24, min(w - 24, (w * frac) if self.dragging else self._hover))
                p.setPen(QColor(TEXT))
                p.setFont(font(12, 600))
                p.drawText(QRectF(x - 40, -4, 80, 16), Qt.AlignmentFlag.AlignCenter, clock(at))
        p.end()


class ToastHost(QWidget):
    """Sağ üstte beliren kısa bildirimler. Video yüzeyi yerel bir pencere olduğu için
    ayrı, tıklamayı geçiren bir üst pencere kullanılır."""

    WIDTH, ROW = 380, 62

    def __init__(self, window: QWidget):
        super().__init__(window, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.NoDropShadowWindowHint | Qt.WindowType.WindowTransparentForInput
                         | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self._window = window
        self._items: list[dict] = []
        self._timer = QTimer(self, interval=16)
        self._timer.timeout.connect(self._step)
        window.installEventFilter(self)

    def push(self, level: str, text: str, ttl: float = 3.6) -> None:
        now = time.monotonic()
        for it in self._items:                       # "yeniden bağlanılıyor (2/12)" yerinde güncellensin
            if it["level"] == level and it["text"].split("(")[0] == text.split("(")[0]:
                it.update(text=text, until=now + ttl)
                break
        else:
            if level in ("info", "error"):           # sonuç belli oldu, bekleyen uyarıyı kaldır
                for it in self._items:
                    it["until"] = min(it["until"], now)
            self._items.append({"level": level, "text": text, "until": now + ttl, "a": 0.0})
            self._items = self._items[-3:]
        self._place()
        if self._window.isVisible() and not self._window.isMinimized():
            self.show()
            self.raise_()
        self._timer.start()
        self.update()

    def _place(self) -> None:
        w = self._window
        top = w.mapToGlobal(QPoint(w.width() - self.WIDTH - 20, NAV_HEIGHT + 8))
        self.setGeometry(QRect(top, QSize(self.WIDTH, self.ROW * 3 + 10)))

    def _step(self) -> None:
        now, moving = time.monotonic(), False
        for it in self._items:
            goal = 1.0 if now < it["until"] else 0.0
            if abs(goal - it["a"]) > 0.01:
                it["a"] += (goal - it["a"]) * 0.2
                moving = True
        self._items = [i for i in self._items if now < i["until"] or i["a"] > 0.02]
        if not self._items:
            self._timer.stop()
            self.hide()
        elif moving:
            self.update()

    def eventFilter(self, obj: QObject, e: QEvent) -> bool:
        if self._items and e.type() in (QEvent.Type.Move, QEvent.Type.Resize):
            self._place()
        return False

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        y = 0.0
        f = font(13.5, 600)
        for it in self._items:
            a = max(0.0, min(1.0, it["a"]))
            r = QRectF(6 + (1 - a) * 40, y + 4, self.WIDTH - 12, self.ROW - 10)
            p.setOpacity(a)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(28, 28, 28, 244))
            p.drawRoundedRect(r, 5, 5)
            color = {"warn": AMBER, "error": RED}.get(it["level"], GREEN)
            p.setBrush(QColor(color))
            p.drawEllipse(QPointF(r.left() + 20, r.center().y()), 5, 5)
            p.setPen(QColor(TEXT))
            p.setFont(f)
            box = r.adjusted(38, 4, -14, -4)
            lines = _wrap(it["text"], QFontMetricsF(f), box.width(), 2)
            p.drawText(box, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "\n".join(lines))
            y += self.ROW * a
        p.end()


def label(text: str, role: str = "", wrap: bool = False) -> QLabel:
    lb = QLabel(text)
    if role:
        lb.setProperty("role", role)
    lb.setWordWrap(wrap)
    lb.setTextFormat(Qt.TextFormat.PlainText)        # sağlayıcı metinleri HTML olarak yorumlanmasın
    if wrap:
        lb.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
    return lb


def button(text: str, kind: str = "", icon_name: str = "", large: bool = False) -> QPushButton:
    b = QPushButton(f"  {text}" if icon_name else text)
    if kind:
        b.setProperty("kind", kind)
    if large:
        b.setProperty("scale", "large")
    if icon_name:
        b.setIcon(icon(icon_name, 20))
        b.setIconSize(QSize(18, 18))
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b
