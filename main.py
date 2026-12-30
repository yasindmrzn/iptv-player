r"""
KADRAJ - Windows için libmpv tabanlı sinematik IPTV oynatıcı
============================================================

KURULUM (Windows 10/11, 64 bit Python 3.10+)

  1) Paketler:
         pip install PyQt6 python-mpv requests orjson

  2) libmpv DLL'i:
         https://github.com/shinchiro/mpv-winbuild-cmake/releases
         adresinden "mpv-dev-x86_64-<tarih>-git-<kod>.7z" dosyasını indirin
         (adı "mpv-dev" ile başlamalı; "mpv-x86_64" paketi DLL içermez).
         Arşivdeki libmpv-2.dll dosyasını main.py'nin YANINA kopyalayın.
         Adını mpv-2.dll yapabilir ya da olduğu gibi bırakabilirsiniz.

         kadraj\
             main.py
             ui_styles.py
             api_client.py
             player_engine.py
             mpv-2.dll   (veya libmpv-2.dll)

  3) Çalıştırma:
         python main.py

KISAYOLLAR (oynatıcı)
  F11 / F / çift tık  tam ekran        Boşluk   oynat-duraklat
  PageUp / PageDown   önceki-sonraki   ← →      10 sn sar (film/dizi)
  ↑ ↓ / tekerlek      ses              M        sessiz
  A                   en-boy oranı     L        kanal/bölüm listesi
  Esc                 tam ekrandan çık / geri dön
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from logging.handlers import RotatingFileHandler
from typing import Any, Callable, Optional

from PyQt6.QtCore import (QAbstractListModel, QEvent, QModelIndex, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt,
                          QTimer, QVariantAnimation, pyqtSignal)
from PyQt6.QtGui import (QBrush, QColor, QCursor, QFontMetricsF, QGuiApplication, QKeySequence, QLinearGradient,
                         QPainter, QPainterPath, QShortcut)
from PyQt6.QtWidgets import (QApplication, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
                             QLineEdit, QListView, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox,
                             QSlider, QStackedWidget, QStyle, QStyledItemDelegate, QTabBar, QVBoxLayout,
                             QWidget)

import player_engine as engine
from api_client import (APP_NAME, DEFAULT_SETTINGS, DEFAULT_USER_AGENT, EPISODE, LIVE, MOVIE, SERIES, Account,
                        AccountStore, ApiError, Catalog, Library, MediaDetails, MediaItem, Programme, Provider, Settings,
                        data_dir, fold, make_provider, normalize_server, redact, xtream_from_m3u_url)
from player_engine import PlayerEngine, PlayRequest, StreamInfo
from ui_styles import (AMBER, CARD, CARD_HI, GREEN, MARGIN, NAV_HEIGHT, POSTER, POSTER_NAMED, RED, TEXT, TEXT_2,
                       TEXT_3, WIDE, BrandButton, CardGrid, CardRow, HeroBanner, IconButton, ImageLoader, NavBar,
                       SeekBar, SmoothScroll, SmoothScrollArea, Spinner, Switch, ToastHost, _wrap, app_icon, apply_theme,
                       button, clock, draw_badge, draw_icon, font, icon, item_badges, label)

log = logging.getLogger("kadraj.app")

CATALOG_MAX_AGE = 12 * 3600


# --------------------------------------------------------------------------- #
#  Arka plan işleri
# --------------------------------------------------------------------------- #

class Tasks(QObject):
    """Ağ işlerini iş parçacığı havuzunda çalıştırır, sonucu arayüz iş parçacığında teslim eder."""

    _deliver = pyqtSignal(object, object)

    def __init__(self) -> None:
        super().__init__()
        self._pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="task")
        self._deliver.connect(lambda fn, value: fn(value), Qt.ConnectionType.QueuedConnection)

    def run(self, fn: Callable[[], Any], ok: Callable[[Any], None],
            err: Optional[Callable[[str], None]] = None) -> None:
        def job() -> None:
            try:
                target, value = ok, fn()
            except ApiError as exc:
                target, value = err, str(exc)
            except Exception as exc:
                log.exception("Arka plan işi başarısız")
                target, value = err, f"Beklenmeyen hata: {type(exc).__name__}"
            if target is not None:
                try:
                    self._deliver.emit(target, value)
                except RuntimeError:                 # uygulama kapanıyor
                    pass
        self._pool.submit(job)

    def call_ui(self, fn: Callable[[Any], None], value: Any) -> None:
        self._deliver.emit(fn, value)

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)


# --------------------------------------------------------------------------- #
#  Sayfalar
# --------------------------------------------------------------------------- #

class HomePage(SmoothScrollArea):
    """Hero alanı ve yatay satırlar."""

    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.win = win
        self.hero = HeroBanner(win.images)
        self.rows = {
            "popular": CardRow("Popüler Kanallar", WIDE, win.images, link=True),
            "uhd": CardRow("4K Spor & Yayınlar", WIDE, win.images),
            "recent": CardRow("Son İzlenenler", WIDE, win.images),
            MOVIE: CardRow("Filmler", POSTER, win.images, link=True),
            SERIES: CardRow("Diziler", POSTER, win.images, link=True),
        }
        body = QWidget()
        body.setObjectName("page")
        col = QVBoxLayout(body)
        col.setContentsMargins(0, 0, 0, 40)
        col.setSpacing(0)
        col.addWidget(self.hero)
        for row in self.rows.values():
            col.addWidget(row)
            win.bind_cards(row)
            row.lingered.connect(self._preview)
        col.addStretch(1)
        self.setWidget(body)
        self.rows["popular"].titleClicked.connect(lambda: win.navigate(LIVE))
        self.rows[MOVIE].titleClicked.connect(lambda: win.navigate(MOVIE))
        self.rows[SERIES].titleClicked.connect(lambda: win.navigate(SERIES))
        self.hero.playClicked.connect(lambda it: win.play(it))
        self.hero.listClicked.connect(win.toggle_favorite)
        self.hero.opened.connect(lambda it: win.activate(it, None))
        self.hero.itemShown.connect(self._load_hero_details)
        self._detail_timer = QTimer(self, singleShot=True, interval=250)
        self._detail_timer.timeout.connect(self._fetch_hero_details)

    def resizeEvent(self, e) -> None:
        self.hero.setFixedHeight(max(430, min(720, int(self.height() * 0.74))))
        super().resizeEvent(e)

    def populate(self) -> None:
        cat, lib = self.win.catalog, self.win.library
        for key in ("popular", "uhd", MOVIE, SERIES):
            self.rows[key].set_items(cat.home[key], lib)
        self.rows["recent"].set_items(lib.recent(), lib)
        self.hero.set_items(cat.home["featured"], lib)
        self.verticalScrollBar().setValue(0)

    def refresh_history(self) -> None:
        lib = self.win.library
        self.rows["recent"].set_items(lib.recent(), lib)
        self.hero.refresh_state()

    def _preview(self, item: MediaItem) -> None:
        if self.verticalScrollBar().value() < self.hero.height() * 0.45:
            self.hero.select(item)

    def _load_hero_details(self, _: MediaItem) -> None:
        self._detail_timer.start()

    def _fetch_hero_details(self) -> None:
        item, provider = self.hero.item, self.win.provider
        if item is None or provider is None:
            return
        if item.kind == LIVE:
            def show(programmes: list[Programme]) -> None:
                now = current_programme(programmes)
                if now:
                    self.hero.set_details(item.uid, f"Şimdi: {now.title}" + (
                        f". {now.description}" if now.description else ""), "")
            self.win.tasks.run(lambda: provider.short_epg(item), show)
        else:
            target = self.win.series_of(item) if item.kind == EPISODE else item
            self.win.fetch_details(target, lambda d: self.hero.set_details(item.uid, d.plot, d.backdrop))

    def keyPressEvent(self, e) -> None:
        if e.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            rows = [r for r in self.rows.values() if r.isVisible()]
            idx = next((i for i, r in enumerate(rows) if r.hasFocus()), -1)
            idx += 1 if e.key() == Qt.Key.Key_Down else -1
            if 0 <= idx < len(rows):
                rows[idx].setFocus(Qt.FocusReason.TabFocusReason)
                self.smooth.to(rows[idx].y() - 170)
            elif idx < 0:
                self.hero.play_btn.setFocus(Qt.FocusReason.TabFocusReason)
                self.smooth.to(0)
            return
        super().keyPressEvent(e)


class CategoryDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index) -> QSize:
        return QSize(200, 38)

    def paint(self, p: QPainter, option, index) -> None:
        r = QRectF(option.rect)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        p.save()
        if selected or hover:
            p.fillRect(r, QColor(CARD_HI if selected else CARD))
        if selected:
            p.fillRect(QRectF(r.left(), r.top(), 3, r.height()), QColor(RED))
        count = str(index.data(Qt.ItemDataRole.UserRole + 1))
        f_count, f = font(12, 500), font(14, 700 if selected else 500)
        cw = QFontMetricsF(f_count).horizontalAdvance(count)
        p.setFont(f_count)
        p.setPen(QColor(TEXT_3))
        p.drawText(r.adjusted(0, 0, -14, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, count)
        p.setFont(f)
        p.setPen(QColor(TEXT if selected or hover else TEXT_2))
        box = r.adjusted(16, 0, -cw - 24, 0)
        p.drawText(box, Qt.AlignmentFlag.AlignVCenter,
                   QFontMetricsF(f).elidedText(index.data() or "", Qt.TextElideMode.ElideRight, box.width()))
        p.restore()


class BrowsePage(QWidget):
    """Solda kategoriler, sağda sanallaştırılmış kart ızgarası (Canlı TV, Filmler, Diziler, Listem)."""

    SORTS = (("Varsayılan sıra", None), ("A – Z", lambda i: i.key), ("En yeni", lambda i: -i.added),
             ("En yüksek puan", lambda i: -i.rating))

    def __init__(self, win: "MainWindow", kind: str, title: str):
        super().__init__()
        self.setObjectName("page")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.win, self.kind = win, kind                # kind: live | movie | series | list
        root = QHBoxLayout(self)
        root.setContentsMargins(MARGIN - 16, NAV_HEIGHT + 14, 8, 0)
        root.setSpacing(12)

        side = QVBoxLayout()
        side.setSpacing(10)
        self.filter = QLineEdit(placeholderText="Kategori ara", clearButtonEnabled=True)
        self.filter.textChanged.connect(self._filter_categories)
        self.filter.setVisible(kind != "list")
        side.addWidget(self.filter)
        self.cats = QListWidget()
        self.cats.setItemDelegate(CategoryDelegate(self.cats))
        self.cats.setMouseTracking(True)
        self.cats.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.cats.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.cats.currentRowChanged.connect(lambda _: self._show_category())
        side.addWidget(self.cats, 1)
        holder = QWidget()
        holder.setLayout(side)
        side.setContentsMargins(0, 0, 0, 0)
        holder.setFixedWidth(258)
        root.addWidget(holder)

        main = QVBoxLayout()
        main.setSpacing(4)
        head = QHBoxLayout()
        head.setContentsMargins(22, 0, 26, 0)
        self.title = label(title, "h1")
        self.count = label("", "muted")
        head.addWidget(self.title)
        head.addSpacing(10)
        head.addWidget(self.count, 0, Qt.AlignmentFlag.AlignBottom)
        head.addStretch(1)
        self.sort = QComboBox()
        for text, key in self.SORTS:
            if kind in (LIVE, "list") and text in ("En yüksek puan", "En yeni"):
                continue
            self.sort.addItem(text, key)
        self.sort.setMinimumWidth(170)
        self.sort.currentIndexChanged.connect(lambda _: self._show_category())
        head.addWidget(self.sort)
        main.addLayout(head)
        self.grid = CardGrid(win.images)
        win.bind_cards(self.grid)
        main.addWidget(self.grid, 1)
        root.addLayout(main, 1)
        self._base_title = title

    def populate(self) -> None:
        self.cats.blockSignals(True)
        previous = self.cats.currentRow()
        self.cats.clear()
        if self.kind == "list":
            for kind, name in ((LIVE, "Kanallar"), (MOVIE, "Filmler"), (SERIES, "Diziler")):
                self._add(name, len(self.win.library.favorites(kind)), kind)
        else:
            self._add("Tümü", len(self.win.catalog.items[self.kind]), None)
            for c in self.win.catalog.categories[self.kind]:
                self._add(c.name, c.count, c.id)
        self.filter.blockSignals(True)
        self.filter.clear()
        self.filter.blockSignals(False)
        row = previous if 0 <= previous < self.cats.count() else 0
        if self.kind == "list" and self.cats.count() and not self.cats.item(row).data(Qt.ItemDataRole.UserRole + 1):
            row = next((i for i in range(self.cats.count())
                        if self.cats.item(i).data(Qt.ItemDataRole.UserRole + 1)), row)
        self.cats.setCurrentRow(row)
        self.cats.blockSignals(False)
        self._show_category()

    def _add(self, name: str, count: int, key: Optional[str]) -> None:
        it = QListWidgetItem(name)
        it.setData(Qt.ItemDataRole.UserRole, key)
        it.setData(Qt.ItemDataRole.UserRole + 1, count)
        self.cats.addItem(it)

    def _filter_categories(self, text: str) -> None:
        needle = fold(text)
        for i in range(self.cats.count()):
            self.cats.item(i).setHidden(bool(needle) and needle not in fold(self.cats.item(i).text()))

    def _show_category(self, keep_scroll: bool = False) -> None:
        cur = self.cats.currentItem()
        if cur is None:
            return
        key = cur.data(Qt.ItemDataRole.UserRole)
        kind = key if self.kind == "list" else self.kind
        items = self.win.library.favorites(kind) if self.kind == "list" else self.win.catalog.by_category(kind, key)
        sorter = self.sort.currentData()
        if sorter:
            items = sorted(items, key=sorter)
        self.title.setText(self._base_title if key is None else cur.text())
        self.count.setText(f"{len(items):,}".replace(",", ".") if items else "")
        self.grid.empty_text = ("Listeniz boş. Bir kartın üzerine gelip + simgesine basarak buraya ekleyebilirsiniz."
                                if self.kind == "list" else "Bu hesapta gösterilecek içerik yok.")
        self.grid.set_items(items, WIDE if kind == LIVE else POSTER_NAMED, self.win.library, keep_scroll)

    def refresh(self) -> None:
        self._show_category(keep_scroll=True) if self.kind != "list" else self.populate()


class SearchPage(SmoothScrollArea):
    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.win = win
        body = QWidget()
        body.setObjectName("page")
        col = QVBoxLayout(body)
        col.setContentsMargins(0, NAV_HEIGHT + 20, 0, 40)
        col.setSpacing(0)
        self.head = label("", "h1")
        self.head.setContentsMargins(MARGIN, 0, MARGIN, 14)
        col.addWidget(self.head)
        self.hint = label("", "muted", wrap=True)
        self.hint.setContentsMargins(MARGIN, 0, MARGIN, 0)
        col.addWidget(self.hint)
        self.rows = {LIVE: CardRow("Kanallar", WIDE, win.images), MOVIE: CardRow("Filmler", POSTER, win.images),
                     SERIES: CardRow("Diziler", POSTER, win.images)}
        for row in self.rows.values():
            col.addWidget(row)
            win.bind_cards(row)
        col.addStretch(1)
        self.setWidget(body)

    def set_query(self, text: str) -> None:
        result = self.win.catalog.search(text)
        names = {LIVE: "Kanallar", MOVIE: "Filmler", SERIES: "Diziler"}
        for kind, row in self.rows.items():
            n = len(result[kind])
            row.title = f"{names[kind]}  ({n}{'+' if n >= 300 else ''})"
            row.scroll_to(0, animate=False)
            row.set_items(result[kind], self.win.library)
        found = any(result.values())
        self.head.setText(f"\u201c{text}\u201d" if found else f"\u201c{text}\u201d için sonuç yok")
        self.hint.setText("" if found else "Daha kısa bir kelime deneyin. Türkçe karakterleri yazmanız gerekmez.")
        self.hint.setVisible(not found)
        self.verticalScrollBar().setValue(0)


class StatusPage(QWidget):
    """Karşılama, yükleniyor ve hata ekranı."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("page")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        col = QVBoxLayout(self)
        col.setAlignment(Qt.AlignmentFlag.AlignCenter)
        col.setSpacing(18)
        self.brand = BrandButton(44)
        self.brand.setEnabled(False)
        col.addWidget(self.brand, 0, Qt.AlignmentFlag.AlignCenter)
        self.spinner = Spinner(52)
        col.addWidget(self.spinner, 0, Qt.AlignmentFlag.AlignCenter)
        self.title = label("", "h1", wrap=True)
        self.text = label("", "muted", wrap=True)
        for w in (self.title, self.text):
            w.setAlignment(Qt.AlignmentFlag.AlignCenter)
            w.setFixedWidth(560)
            col.addWidget(w, 0, Qt.AlignmentFlag.AlignCenter)
        self._row = QHBoxLayout()
        self._row.setSpacing(12)
        self._row.setAlignment(Qt.AlignmentFlag.AlignCenter)
        col.addLayout(self._row)

    def show_message(self, title: str, text: str = "", busy: bool = False,
                     actions: tuple[tuple[str, str, Callable[[], None]], ...] = ()) -> None:
        self.title.setText(title)
        self.text.setText(text)
        self.text.setVisible(bool(text))
        self.spinner.setVisible(busy)
        while self._row.count():
            w = self._row.takeAt(0).widget()
            if w:
                w.deleteLater()
        for text_, kind, fn in actions:
            b = button(text_, kind, large=True)
            b.clicked.connect(lambda _=False, f=fn: f())
            self._row.addWidget(b)


# --------------------------------------------------------------------------- #
#  Ayrıntı modalı
# --------------------------------------------------------------------------- #

class DetailHeader(QWidget):
    """Modalın üstündeki geniş görsel; panelin zeminine eriyerek biter."""

    def __init__(self, images: ImageLoader):
        super().__init__()
        self.images = images
        self.item: Optional[MediaItem] = None
        self.details = MediaDetails()
        self.setFixedHeight(390)
        images.loaded.connect(lambda _: self.isVisible() and self.update())

    def paintEvent(self, e) -> None:
        if self.item is None:
            return
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        dpr, w, h = self.devicePixelRatioF(), self.width(), self.height()
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0, 0, w, h + 20), 8, 8)
        p.setClipPath(clip)
        p.fillRect(self.rect(), QColor("#181818"))
        d, item = self.details, self.item
        art = self.images.get(d.backdrop or item.backdrop, w, h, "smart", 0, dpr)
        cover = d.cover or item.logo
        if art:
            p.drawPixmap(QRectF(0, 0, w, h), art, QRectF(art.rect()))
        elif cover:
            wash = self.images.get(cover, w, h, "wash", 0, dpr)
            if wash:
                p.drawPixmap(QRectF(0, 0, w, h), wash, QRectF(wash.rect()))
            poster = self.images.get(cover, 190, 285, "smart", 6, dpr)
            if poster:
                p.drawPixmap(QRectF(w - 190 - 40, 34, 190, 285), poster, QRectF(poster.rect()))
        g = QLinearGradient(0, h * 0.35, 0, h)
        g.setColorAt(0, QColor(24, 24, 24, 0))
        g.setColorAt(0.6, QColor(24, 24, 24, 190))
        g.setColorAt(1, QColor(24, 24, 24, 255))
        p.fillRect(self.rect(), QBrush(g))
        name = item.display_name
        size = 38 if len(name) < 26 else 28
        f = font(size, 800, -0.4)
        lines = _wrap(name, QFontMetricsF(f), w * 0.62, 2)
        p.setFont(f)
        p.setPen(QColor(TEXT))
        y = h - 92 - (len(lines) - 1) * size * 1.12
        for i, line in enumerate(lines):
            p.drawText(QPointF(38, y + i * size * 1.12), line)
        p.end()


class EpisodeList(QWidget):
    """Sezon bölümleri. Tek bileşen olarak çizilir; yalnızca görünen satırlar boyanır."""

    chosen = pyqtSignal(object)
    ROW = 112

    def __init__(self, images: ImageLoader):
        super().__init__()
        self.images = images
        self.items: list[MediaItem] = []
        self.library: Optional[Library] = None
        self._hover = -1
        self.setMouseTracking(True)
        images.loaded.connect(lambda _: self.isVisible() and self.update())

    def set_items(self, items: list[MediaItem], library: Library) -> None:
        self.items, self.library, self._hover = items, library, -1
        self.setFixedHeight(len(items) * self.ROW)
        self.update()

    def mouseMoveEvent(self, e) -> None:
        i = int(e.position().y() // self.ROW)
        if i != self._hover:
            self._hover = i if 0 <= i < len(self.items) else -1
            self.setCursor(Qt.CursorShape.PointingHandCursor if self._hover >= 0 else Qt.CursorShape.ArrowCursor)
            self.update()

    def leaveEvent(self, e) -> None:
        self._hover = -1
        self.update()

    def mousePressEvent(self, e) -> None:
        i = int(e.position().y() // self.ROW)
        if e.button() == Qt.MouseButton.LeftButton and 0 <= i < len(self.items):
            self.chosen.emit(self.items[i])

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        dpr, w = self.devicePixelRatioF(), self.width()
        first = e.rect().top() // self.ROW
        for i in range(max(0, first), min(len(self.items), e.rect().bottom() // self.ROW + 1)):
            ep, y = self.items[i], i * self.ROW
            if i == self._hover:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor("#2c2c2c"))
                p.drawRoundedRect(QRectF(0, y + 2, w, self.ROW - 4), 5, 5)
            p.fillRect(QRectF(0, y + self.ROW - 1, w, 1), QColor("#2f2f2f"))
            p.setPen(QColor(TEXT_2))
            p.setFont(font(20, 500))
            p.drawText(QRectF(0, y, 52, self.ROW), Qt.AlignmentFlag.AlignCenter, str(ep.episode))
            thumb = QRectF(56, y + 17, 138, 78)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(CARD))
            p.drawRoundedRect(thumb, 4, 4)
            pm = self.images.get(ep.logo, 138, 78, "smart", 4, dpr)
            if pm:
                p.drawPixmap(thumb, pm, QRectF(pm.rect()))
            if i == self._hover:
                p.setBrush(QColor(0, 0, 0, 130))
                p.drawRoundedRect(thumb, 4, 4)
                draw_icon(p, "play", QRectF(thumb.center().x() - 12, thumb.center().y() - 13, 26, 26))
            progress = self.library.progress(ep) if self.library else 0
            if progress > 0.01:
                p.fillRect(QRectF(thumb.left(), thumb.bottom() + 4, thumb.width(), 3), QColor(255, 255, 255, 70))
                p.fillRect(QRectF(thumb.left(), thumb.bottom() + 4, thumb.width() * progress, 3), QColor(RED))
            x, dur = 212.0, f"{ep.duration // 60} dk" if ep.duration >= 60 else ""
            fd = font(13, 500)
            p.setFont(fd)
            p.setPen(QColor(TEXT_2))
            p.drawText(QRectF(w - 82, y + 18, 70, 20), Qt.AlignmentFlag.AlignRight, dur)
            ft = font(15, 700)
            p.setFont(ft)
            p.setPen(QColor(TEXT))
            top = y + (18 if ep.plot else 44)
            p.drawText(QRectF(x, top, w - x - 96, 22), Qt.AlignmentFlag.AlignLeft,
                       QFontMetricsF(ft).elidedText(ep.name, Qt.TextElideMode.ElideRight, w - x - 96))
            fp = font(13, 400)
            p.setFont(fp)
            p.setPen(QColor(TEXT_2))
            for n, line in enumerate(_wrap(ep.plot, QFontMetricsF(fp), w - x - 20, 2)):
                p.drawText(QPointF(x, top + 40 + n * 19), line)
        p.end()


class DetailModal(QWidget):
    """Film ve dizi ayrıntıları; sezon/bölüm seçimi ve kaldığı yerden devam."""

    WIDTH = 860

    def __init__(self, win: "MainWindow", parent: QWidget):
        super().__init__(parent)
        self.win = win
        self.item: Optional[MediaItem] = None
        self.details = MediaDetails()
        self._t = 0.0
        self.hide()
        self.panel = QFrame(self)
        self.panel.setObjectName("modal")
        self.panel.setStyleSheet("#modal { background: #181818; border-radius: 8px; }")
        outer = QVBoxLayout(self.panel)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = SmoothScrollArea()
        outer.addWidget(self.scroll)
        body = QWidget()
        self.scroll.setWidget(body)
        body.setAutoFillBackground(False)
        self.body = body
        col = QVBoxLayout(body)
        col.setContentsMargins(0, 0, 0, 28)
        col.setSpacing(0)
        self.header = DetailHeader(win.images)
        col.addWidget(self.header)

        bar = QHBoxLayout(self.header)
        bar.setContentsMargins(36, 0, 36, 18)
        bar.setSpacing(12)
        self.play_btn = button("Oynat", "primary", "play", large=True)
        self.restart_btn = button("Baştan Başlat", "", "refresh", large=True)
        self.list_btn = button("Listeme Ekle", "", "plus", large=True)
        for b in (self.play_btn, self.restart_btn, self.list_btn):
            bar.addWidget(b, 0, Qt.AlignmentFlag.AlignBottom)
        bar.addStretch(1)
        self.play_btn.clicked.connect(lambda: self._play(resume=True))
        self.restart_btn.clicked.connect(lambda: self._play(resume=False))
        self.list_btn.clicked.connect(self._toggle_list)

        info = QGridLayout()
        info.setContentsMargins(38, 6, 38, 10)
        info.setHorizontalSpacing(34)
        info.setVerticalSpacing(10)
        info.setColumnStretch(0, 5)
        info.setColumnStretch(1, 3)
        self.meta = label("", "h2")
        self.meta.setStyleSheet("font-size: 15px; font-weight: 600;")
        self.plot = label("", wrap=True)
        self.plot.setStyleSheet("font-size: 15px;")
        self.plot.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.credits = label("", "muted", wrap=True)
        self.credits.setAlignment(Qt.AlignmentFlag.AlignTop)
        info.addWidget(self.meta, 0, 0)
        info.addWidget(self.plot, 1, 0)
        info.addWidget(self.credits, 0, 1, 2, 1)
        col.addLayout(info)

        self.series_box = QWidget()
        sb = QVBoxLayout(self.series_box)
        sb.setContentsMargins(38, 14, 38, 0)
        sb.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(label("Bölümler", "h2"))
        head.addStretch(1)
        self.season = QComboBox()
        self.season.setMinimumWidth(180)
        self.season.currentIndexChanged.connect(lambda _: self._show_season())
        head.addWidget(self.season)
        sb.addLayout(head)
        self.episodes = EpisodeList(win.images)
        self.episodes.chosen.connect(self._play_episode)
        sb.addWidget(self.episodes)
        col.addWidget(self.series_box)
        self.status = label("", "muted", wrap=True)
        self.status.setContentsMargins(38, 14, 38, 0)
        col.addWidget(self.status)
        col.addStretch(1)

        self.close_btn = IconButton("close", "Kapat (Esc)", 20, 38)
        self.close_btn.setParent(self.panel)
        self.close_btn.setStyleSheet(self.close_btn.styleSheet().replace("transparent", "rgba(18,18,18,0.85)", 1))
        self.close_btn.clicked.connect(self.dismiss)
        self._anim = QVariantAnimation(self, duration=200)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.valueChanged.connect(self._on_anim)

    # -- Açılış / kapanış ------------------------------------------------------ #
    def open(self, item: MediaItem) -> None:
        self.item = item
        self.details = MediaDetails(plot=item.plot, year=item.year, rating=item.rating, cover=item.logo,
                                    backdrop=item.backdrop)
        self.series_box.hide()
        self._fill()
        self.status.setText("Ayrıntılar yükleniyor…")
        self.status.show()
        self.scroll.verticalScrollBar().setValue(0)
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        self.setFocus()
        self._anim.start()
        uid = item.uid
        self.win.fetch_details(item, lambda d: self._loaded(uid, d), lambda m: self._failed(uid, m))

    def dismiss(self) -> None:
        self._anim.stop()
        self.hide()
        self.win.content.currentWidget().setFocus()

    def _on_anim(self, v: float) -> None:
        self._t = float(v)
        self._place()
        self.update()

    def _place(self) -> None:
        w, room = min(self.WIDTH, self.width() - 60), self.height() - 44
        need = self.body.layout().totalHeightForWidth(w) if self.body.layout().hasHeightForWidth() else room
        h = min(room, max(500, need + 8))
        top = max(44, (self.height() - h) // 2)
        self.panel.setGeometry(round((self.width() - w) / 2), round(top + (1 - self._t) * 26), w, h)
        self.close_btn.move(w - 56, 16)
        self.close_btn.raise_()

    def resizeEvent(self, e) -> None:
        self._place()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(0, 0, 0, round(185 * self._t)))
        p.end()

    def mousePressEvent(self, e) -> None:
        if not self.panel.geometry().contains(e.pos()):
            self.dismiss()

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key.Key_Escape:
            self.dismiss()
        else:
            super().keyPressEvent(e)

    # -- İçerik ------------------------------------------------------------------ #
    def _loaded(self, uid: str, d: MediaDetails) -> None:
        if self.item is None or self.item.uid != uid:
            return
        self.details = d
        self.status.hide()
        if self.item.kind == SERIES:
            self.season.blockSignals(True)
            self.season.clear()
            for s, eps in d.seasons.items():
                self.season.addItem("Özel Bölümler" if s == 0 else f"{s}. Sezon", s)
            last = self.win.library.last_episode(uid)
            if last is not None:
                self.season.setCurrentIndex(max(0, self.season.findData(last.season)))
            self.season.blockSignals(False)
            self.series_box.setVisible(bool(d.seasons))
            if d.seasons:
                self._show_season()
            else:
                self.status.setText("Bu dizi için bölüm bulunamadı.")
                self.status.show()
        self._fill()

    def _failed(self, uid: str, message: str) -> None:
        if self.item is not None and self.item.uid == uid:
            self.status.setText(f"Ayrıntılar alınamadı. {message}")
            self.status.show()

    def _fill(self) -> None:
        item, d = self.item, self.details
        if item is None:
            return
        self.header.item, self.header.details = item, d
        self.header.update()
        dur = f"{d.duration // 3600} sa {d.duration % 3600 // 60} dk" if d.duration >= 3600 else (
            f"{d.duration // 60} dk" if d.duration >= 60 else "")
        seasons = f"{len(d.seasons)} Sezon" if d.seasons else ""
        badge = " · ".join(item_badges(item))
        self.meta.setText("   ".join(x for x in (f"★ {d.rating:.1f}" if d.rating else "", d.year, dur, seasons, badge)
                                     if x))
        self.plot.setText(d.plot or "Bu içerik için açıklama girilmemiş.")
        rows = (("Oyuncular", d.cast), ("Yönetmen", d.director), ("Tür", d.genre or item.category))
        self.credits.setText("\n\n".join(f"{k}: {v[:260]}" for k, v in rows if v))
        fav = self.win.library.is_favorite(item)
        self.list_btn.setText("  Listemde" if fav else "  Listeme Ekle")
        self.list_btn.setIcon(icon("check" if fav else "plus", 20))
        target = self._next_episode() if item.kind == SERIES else item
        resume = self.win.library.resume_point(target) if target else 0
        if item.kind == SERIES and target:
            self.play_btn.setText(f"  {'Devam Et' if resume else 'Oynat'}  S{target.season} B{target.episode}")
        else:
            self.play_btn.setText(f"  Devam Et ({clock(resume)})" if resume else "  Oynat")
        self.play_btn.setEnabled(target is not None)
        self.restart_btn.setVisible(bool(resume))
        self._place()

    def _all_episodes(self) -> list[MediaItem]:
        return [e for eps in self.details.seasons.values() for e in eps]

    def _next_episode(self) -> Optional[MediaItem]:
        return next_episode(self.win.library, self.item, self._all_episodes()) if self.item else None

    def _show_season(self) -> None:
        self.episodes.set_items(self.details.seasons.get(self.season.currentData(), []), self.win.library)

    def _toggle_list(self) -> None:
        if self.item:
            self.win.toggle_favorite(self.item)
            self._fill()

    def _play(self, resume: bool) -> None:
        if self.item is None:
            return
        target = self._next_episode() if self.item.kind == SERIES else self.item
        if target:
            self.win.play(target, self._all_episodes() or None, start=None if resume else 0.0)

    def _play_episode(self, ep: MediaItem) -> None:
        self.win.play(ep, self._all_episodes())


def next_episode(library: Library, series: MediaItem, episodes: list[MediaItem]) -> Optional[MediaItem]:
    """Yarım kalan bölüm; bitmişse sıradaki; hiç izlenmemişse ilk bölüm."""
    if not episodes:
        return None
    last = library.last_episode(series.uid)
    if last is None:
        return next((e for e in episodes if e.season > 0), episodes[0])
    idx = next((i for i, e in enumerate(episodes) if e.uid == last.uid), 0)
    if library.progress(last) >= 0.95 and idx + 1 < len(episodes):
        idx += 1
    return episodes[idx]


def current_programme(programmes: list[Programme]) -> Optional[Programme]:
    now = time.time()
    return next((p for p in programmes if p.start <= now < p.stop), None)


# --------------------------------------------------------------------------- #
#  Oynatıcı
# --------------------------------------------------------------------------- #

class VideoSurface(QWidget):
    """libmpv'nin içine çizdiği yerel pencere."""

    def __init__(self, page: "PlayerPage"):
        super().__init__(page)
        self.page = page
        self.setAttribute(Qt.WidgetAttribute.WA_DontCreateNativeAncestors)
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setMouseTracking(True)

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), Qt.GlobalColor.black)
        p.end()

    def mouseDoubleClickEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self.page.win.toggle_fullscreen()

    def mousePressEvent(self, e) -> None:
        self.page.osd.poke()

    def wheelEvent(self, e) -> None:
        self.page.nudge_volume(5 if e.angleDelta().y() > 0 else -5)


class BadgeStrip(QWidget):
    """4K / HDR / FPS / codec rozetleri ve donanım hızlandırma durumu."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(40)
        self._info = StreamInfo()
        self.hide()

    def set_info(self, info: StreamInfo) -> None:
        self._info = info
        self.setVisible(info.has_video)
        if info.has_video:
            self.setFixedWidth(self._measure())
            self.setToolTip(f"{info.width}×{info.height}, {info.fps:.2f} FPS, {info.codec.upper()}\n" + (
                f"Donanım hızlandırma açık: {info.hwdec}" if info.hwdec else
                "Yazılımsal çözme: işlemci kullanılıyor"))
        self.update()

    def _parts(self) -> list[tuple[str, Optional[str], Optional[str]]]:
        out: list[tuple[str, Optional[str], Optional[str]]] = []
        for b in self._info.badges():
            strong = b in ("4K", "HDR10", "HLG")
            out.append((b, "#f5f5f5" if strong else None, None if strong else "#9a9a9a"))
        return out

    def _hw_text(self) -> str:
        return f"HW {self._info.hwdec.upper()}" if self._info.hwdec else "YAZILIM"

    def _measure(self) -> int:
        f, fh = font(20 * 0.62, 700, 0.3), font(12, 700)
        w = sum(QFontMetricsF(f).horizontalAdvance(t) + 20 * 0.7 + 6 for t, _, _ in self._parts())
        return int(w + QFontMetricsF(fh).horizontalAdvance(self._hw_text()) + 30)

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        x, y = 0.0, (self.height() - 20) / 2
        for text, fill, border in self._parts():
            x += draw_badge(p, x, y, text, h=20, fill=fill, border=border, color="#111111" if fill else TEXT) + 6
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(GREEN if self._info.hwdec else AMBER))
        p.drawEllipse(QPointF(x + 9, self.height() / 2), 4, 4)
        p.setPen(QColor("#e0e0e0"))
        p.setFont(font(12, 700))
        p.drawText(QRectF(x + 19, 0, 200, self.height()), Qt.AlignmentFlag.AlignVCenter, self._hw_text())
        p.end()


class ItemModel(QAbstractListModel):
    def __init__(self) -> None:
        super().__init__()
        self.items: list[MediaItem] = []
        self.current = -1

    def set_items(self, items: list[MediaItem], current: int) -> None:
        self.beginResetModel()
        self.items, self.current = items, current
        self.endResetModel()

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.items)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if role == Qt.ItemDataRole.DisplayRole and index.isValid():
            return self.items[index.row()].name
        return None


class PanelDelegate(QStyledItemDelegate):
    def __init__(self, images: ImageLoader, model: ItemModel, parent: QObject):
        super().__init__(parent)
        self.images, self.model = images, model

    def sizeHint(self, option, index) -> QSize:
        return QSize(300, 58)

    def paint(self, p: QPainter, option, index) -> None:
        item, r = self.model.items[index.row()], QRectF(option.rect)
        playing = index.row() == self.model.current
        p.save()
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        if playing or option.state & QStyle.StateFlag.State_MouseOver:
            p.fillRect(r, QColor(255, 255, 255, 34 if playing else 20))
        if playing:
            p.fillRect(QRectF(r.left(), r.top(), 3, r.height()), QColor(RED))
        dpr = option.widget.devicePixelRatioF() if option.widget else 1.0
        box = QRectF(r.left() + 14, r.top() + 10, 58, 38)
        pm = self.images.get(item.logo, 58, 38, "logo" if item.kind == LIVE else "smart", 3, dpr)
        if pm:
            w, h = pm.width() / pm.devicePixelRatio(), pm.height() / pm.devicePixelRatio()
            p.drawPixmap(QRectF(box.center().x() - w / 2, box.center().y() - h / 2, w, h), pm, QRectF(pm.rect()))
        text = QRectF(box.right() + 12, r.top(), r.right() - box.right() - 24, r.height())
        f = font(14, 700 if playing else 500)
        p.setFont(f)
        p.setPen(QColor(TEXT))
        sub = item.episode_label if item.kind == EPISODE else ""
        name = QFontMetricsF(f).elidedText(item.name, Qt.TextElideMode.ElideRight, text.width())
        if sub:
            p.drawText(text.adjusted(0, 9, 0, 0), Qt.AlignmentFlag.AlignTop, name)
            p.setFont(font(12, 500))
            p.setPen(QColor(TEXT_2))
            p.drawText(text.adjusted(0, 0, 0, -9), Qt.AlignmentFlag.AlignBottom, sub)
        else:
            p.drawText(text, Qt.AlignmentFlag.AlignVCenter, name)
        p.restore()


class Osd(QWidget):
    """
    Video üzerindeki kontrol katmanı.

    mpv yerel bir pencereye çizdiği için denetimler ayrı, saydam bir üst pencerede durur.
    Hareketsizlikte bu pencere tamamen gizlenir; böylece Windows videoyu doğrudan ekrana
    aktarabilir ve 4K 60 fps yayında birleştirme yükü oluşmaz.
    """

    HIDE_AFTER = 3200
    PANEL_W = 360

    def __init__(self, page: "PlayerPage"):
        super().__init__(page.win, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.NoDropShadowWindowHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.page = page
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self._menu_open = False
        self._status_on = False
        self._chrome_on = False
        self._hide = QTimer(self, singleShot=True, interval=self.HIDE_AFTER)
        self._hide.timeout.connect(self._maybe_hide)
        self._fade = QVariantAnimation(self)
        self._fade.valueChanged.connect(lambda v: self.setWindowOpacity(float(v)))
        self._fade.finished.connect(self._after_fade)
        self._build()

    # -- Kurulum ------------------------------------------------------------------ #
    def _build(self) -> None:
        page = self.page
        main = QVBoxLayout(self)
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(0)

        self.top = QWidget()
        t = QHBoxLayout(self.top)
        t.setContentsMargins(26, 20, 26, 40)
        t.setSpacing(14)
        back = IconButton("back", "Geri (Esc)", 26, 46)
        back.clicked.connect(page.leave)
        t.addWidget(back, 0, Qt.AlignmentFlag.AlignTop)
        names = QVBoxLayout()
        names.setSpacing(2)
        self.title = label("")
        self.title.setStyleSheet("font-size: 22px; font-weight: 700;")
        self.subtitle = label("", "muted")
        self.subtitle.setStyleSheet("font-size: 14px; color: #d0d0d0;")
        names.addWidget(self.title)
        names.addWidget(self.subtitle)
        t.addLayout(names, 1)
        main.addWidget(self.top)
        main.addStretch(1)

        self.center = QWidget()
        c = QVBoxLayout(self.center)
        c.setAlignment(Qt.AlignmentFlag.AlignCenter)
        c.setSpacing(14)
        self.spinner = Spinner(64)
        self.spinner._timer.setInterval(33)
        c.addWidget(self.spinner, 0, Qt.AlignmentFlag.AlignCenter)
        self.message = label("")
        self.message.setStyleSheet("font-size: 16px; font-weight: 600; background: rgba(0,0,0,0.55);"
                                   "border-radius: 4px; padding: 7px 14px;")
        self.message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        c.addWidget(self.message, 0, Qt.AlignmentFlag.AlignCenter)
        self.retry_btn = button("Tekrar Dene", "primary", "refresh", large=True)
        self.retry_btn.clicked.connect(page.engine.retry)
        c.addWidget(self.retry_btn, 0, Qt.AlignmentFlag.AlignCenter)
        self.center.hide()
        main.addWidget(self.center)
        main.addStretch(1)

        self.bottom = QWidget()
        b = QVBoxLayout(self.bottom)
        b.setContentsMargins(34, 40, 34, 18)
        b.setSpacing(4)
        line = QHBoxLayout()
        line.setSpacing(14)
        self.left_time = label("")
        self.right_time = label("")
        for lb in (self.left_time, self.right_time):
            lb.setStyleSheet("font-size: 13px; font-weight: 600;")
        self.seek = SeekBar()
        self.seek.seekRequested.connect(page.engine.seek_to)
        line.addWidget(self.left_time, 0, Qt.AlignmentFlag.AlignBottom)
        line.addWidget(self.seek, 1)
        line.addWidget(self.right_time, 0, Qt.AlignmentFlag.AlignBottom)
        b.addLayout(line)

        row = QHBoxLayout()
        row.setSpacing(4)
        self.play = IconButton("pause", "Oynat / duraklat (Boşluk)", 28, 48)
        self.play.clicked.connect(page.engine.toggle_pause)
        self.prev = IconButton("prev", "Önceki (PageUp)", 22, 44)
        self.prev.clicked.connect(lambda: page.zap(-1))
        self.next = IconButton("next", "Sonraki (PageDown)", 22, 44)
        self.next.clicked.connect(lambda: page.zap(1))
        self.rew = IconButton("back10", "10 sn geri (←)", 22, 44)
        self.rew.clicked.connect(lambda: page.engine.seek_by(-10))
        self.fwd = IconButton("fwd10", "10 sn ileri (→)", 22, 44)
        self.fwd.clicked.connect(lambda: page.engine.seek_by(10))
        self.mute = IconButton("volume", "Sessiz (M)", 24, 44)
        self.mute.clicked.connect(page.toggle_mute)
        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setFixedWidth(110)
        self.volume.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.volume.valueChanged.connect(page.set_volume)
        for w in (self.play, self.prev, self.next, self.rew, self.fwd, self.mute, self.volume):
            row.addWidget(w)
        row.addStretch(1)
        self.badges = BadgeStrip()
        row.addWidget(self.badges)
        row.addSpacing(8)
        self.aspect = button("", "ghost", "aspect")
        self.aspect.setToolTip("En-boy oranı (A): Orijinal, 16:9, Doldur")
        self.aspect.clicked.connect(page.cycle_aspect)
        self.tracks = IconButton("tracks", "Ses ve altyazı", 24, 44)
        self.tracks.clicked.connect(self._track_menu)
        self.list_btn = IconButton("list", "Liste (L)", 24, 44)
        self.list_btn.clicked.connect(self.toggle_panel)
        self.full = IconButton("expand", "Tam ekran (F11)", 22, 44)
        self.full.clicked.connect(page.win.toggle_fullscreen)
        for w in (self.aspect, self.tracks, self.list_btn, self.full):
            row.addWidget(w)
        b.addLayout(row)
        main.addWidget(self.bottom)

        self.panel = QWidget(self)                    # yerleşimin üstünde yüzer; dar pencerede de sığar
        self.panel.setObjectName("panel")
        self.panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.panel.setStyleSheet("#panel { background: rgba(16,16,16,0.98); }")
        self.panel.setFixedWidth(self.PANEL_W)
        pl = QVBoxLayout(self.panel)
        pl.setContentsMargins(0, 18, 0, 0)
        ph = QHBoxLayout()
        ph.setContentsMargins(18, 0, 12, 6)
        self.panel_title = label("Kanallar", "h2")
        ph.addWidget(self.panel_title, 1)
        close = IconButton("close", "Kapat", 18, 36)
        close.clicked.connect(self.toggle_panel)
        ph.addWidget(close)
        pl.addLayout(ph)
        self.model = ItemModel()
        self.view = QListView()
        self.view.setModel(self.model)
        self.view.setItemDelegate(PanelDelegate(page.win.images, self.model, self.view))
        self.view.setUniformItemSizes(True)
        self.view.setMouseTracking(True)
        self.view.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.view.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self.view.setSelectionMode(QListView.SelectionMode.NoSelection)
        self.view.setCursor(Qt.CursorShape.PointingHandCursor)
        self.view.clicked.connect(lambda ix: page.play_index(ix.row()))
        self._panel_scroll = SmoothScroll(self.view.verticalScrollBar())
        self.view.viewport().installEventFilter(self)
        page.win.images.loaded.connect(lambda _: self.panel.isVisible() and self.view.viewport().update())
        pl.addWidget(self.view, 1)
        self.panel.hide()

    def resizeEvent(self, e) -> None:
        self.panel.setGeometry(self.width() - self.PANEL_W, 0, self.PANEL_W, self.height())

    def eventFilter(self, obj: QObject, e: QEvent) -> bool:
        if obj is self.view.viewport() and e.type() == QEvent.Type.Wheel:
            self._panel_scroll.wheel(e)
            return True
        return super().eventFilter(obj, e)

    # -- Görünürlük ------------------------------------------------------------------ #
    def sync(self) -> None:
        page = self.page
        self.setGeometry(QRect(page.mapToGlobal(QPoint(0, 0)), page.size()))

    def poke(self) -> None:
        """Fare veya klavye hareketinde denetimleri gösterir."""
        if not self.page.active:
            return
        self._hide.start()
        if not self._chrome_on:
            self._chrome_on = True
            self.top.show()
            self.bottom.show()
            self.update()
        self._fade.stop()
        if self.windowOpacity() < 1:
            self._animate(1.0, 130)
        self._ensure_visible()
        self._set_cursor(True)

    def _ensure_visible(self) -> None:
        if not self.isVisible() and not self.page.win.isMinimized():
            self.sync()
            self.show()
            self.raise_()
            self.update()

    def _animate(self, end: float, ms: int) -> None:
        self._fade.stop()
        self._fade.setDuration(ms)
        self._fade.setStartValue(float(self.windowOpacity()))
        self._fade.setEndValue(end)
        self._fade.start()

    def _maybe_hide(self) -> None:
        pos = self.mapFromGlobal(QCursor.pos())
        busy = (self._menu_open or self.seek.dragging or self.panel.isVisible()
                or self.page.state in (engine.PAUSED, engine.FAILED)
                or (self.bottom.isVisible() and self.bottom.geometry().adjusted(0, 40, 0, 0).contains(pos)))
        if busy:
            self._hide.start()
        else:
            self.conceal()

    def conceal(self) -> None:
        self._chrome_on = False
        self._set_cursor(False)
        if self._status_on:                           # yalnızca durum göstergesi kalsın
            self.top.hide()
            self.bottom.hide()
            self.update()
        elif self.isVisible():
            self._animate(0.0, 200)

    def _after_fade(self) -> None:
        if self.windowOpacity() <= 0.01 and not self._chrome_on:
            self.hide()
        else:
            self.update()                             # katmanlı pencere tam içerikle tazelensin

    def shut(self) -> None:
        self._hide.stop()
        self._fade.stop()
        self._chrome_on = self._status_on = False
        self.panel.hide()
        self.center.hide()
        self.hide()
        self._set_cursor(True)

    def _set_cursor(self, visible: bool) -> None:
        shape = Qt.CursorShape.ArrowCursor if visible else Qt.CursorShape.BlankCursor
        self.setCursor(shape)
        self.page.surface.setCursor(shape)

    def set_status(self, text: str, busy: bool = True, failed: bool = False) -> None:
        self._status_on = bool(text)
        self.center.setVisible(self._status_on)
        self.spinner.setVisible(busy)
        self.message.setText(text)
        self.retry_btn.setVisible(failed)
        if self._status_on:
            if not self._chrome_on:
                self.top.hide()
                self.bottom.hide()
            self._fade.stop()
            self.setWindowOpacity(1.0)
            self._ensure_visible()
        elif not self._chrome_on:
            self.hide()
        self.update()

    # -- Panel ve menü ---------------------------------------------------------------- #
    def toggle_panel(self) -> None:
        self.panel.setVisible(not self.panel.isVisible())
        if self.panel.isVisible():
            self.panel.raise_()
            self.poke()
            self.view.scrollTo(self.model.index(max(0, self.model.current)), QListView.ScrollHint.PositionAtCenter)

    def _track_menu(self) -> None:
        menu = QMenu(self)
        for kind, head in (("audio", "Ses"), ("sub", "Altyazı")):
            tracks = [t for t in self.page.track_list if t["type"] == kind]
            title = menu.addAction(head if tracks or kind == "sub" else "Ses parçası yok")
            title.setEnabled(False)
            if kind == "sub":
                off = menu.addAction("Kapalı")
                off.setCheckable(True)
                off.setChecked(not any(t["selected"] for t in tracks))
                off.triggered.connect(lambda: self.page.engine.set_track("sub", "no"))
            for t in tracks:
                act = menu.addAction(t["label"])
                act.setCheckable(True)
                act.setChecked(t["selected"])
                act.triggered.connect(lambda _=False, k=kind, i=t["id"]: self.page.engine.set_track(k, i))
            if kind == "audio":
                menu.addSeparator()
        self._menu_open = True
        pos = self.tracks.mapToGlobal(QPoint(0, 0))
        size = menu.sizeHint()
        menu.exec(QPoint(pos.x() - size.width() + self.tracks.width(), pos.y() - size.height() - 8))
        self._menu_open = False
        self.poke()

    # -- Olaylar ------------------------------------------------------------------------ #
    def mousePressEvent(self, e) -> None:
        if self.panel.isVisible() and not self.panel.geometry().contains(e.pos()):
            self.panel.hide()
        self.poke()

    def mouseDoubleClickEvent(self, e) -> None:
        if (e.button() == Qt.MouseButton.LeftButton and not self.bottom.geometry().adjusted(0, 40, 0, 0).contains(e.pos())
                and not (self.panel.isVisible() and self.panel.geometry().contains(e.pos()))):
            self.page.win.toggle_fullscreen()

    def wheelEvent(self, e) -> None:
        self.page.nudge_volume(5 if e.angleDelta().y() > 0 else -5)

    def keyPressEvent(self, e) -> None:
        if not self.page.handle_key(e):
            super().keyPressEvent(e)

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        w, h = self.width(), self.height()
        # Windows tam saydam pikseldeki tıklamayı alttaki pencereye geçirir; ikisi de aynı işi yapar.
        if self._chrome_on:
            g = QLinearGradient(0, 0, 0, 150)
            g.setColorAt(0, QColor(0, 0, 0, 200))
            g.setColorAt(1, QColor(0, 0, 0, 0))
            p.fillRect(0, 0, w, 150, QBrush(g))
            g = QLinearGradient(0, h - 190, 0, h)
            g.setColorAt(0, QColor(0, 0, 0, 0))
            g.setColorAt(0.55, QColor(0, 0, 0, 165))
            g.setColorAt(1, QColor(0, 0, 0, 225))
            p.fillRect(0, h - 190, w, 190, QBrush(g))
        p.end()


class PlayerPage(QWidget):
    """Oynatma ekranı: video yüzeyi, motor ve OSD arasındaki bağ."""

    left = pyqtSignal()

    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.win = win
        self.setStyleSheet("background: black;")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.active = False
        self.state = engine.IDLE
        self.item: Optional[MediaItem] = None
        self.playlist: list[MediaItem] = []
        self.index = -1
        self.track_list: list[dict] = []
        self.engine_error: Optional[str] = None
        self._programmes: list[Programme] = []
        self._pos = self._dur = 0.0
        self._saved_at = 0.0
        self._start: Optional[float] = None

        self.surface = VideoSurface(self)
        self.engine = PlayerEngine(win.settings.snapshot())
        self.osd = Osd(self)
        self.osd.volume.blockSignals(True)
        self.osd.volume.setValue(win.settings["volume"])
        self.osd.volume.blockSignals(False)
        self._sync_volume_icon()
        self._sync_aspect()

        self.engine.ready.connect(self._on_ready)
        self.engine.stateChanged.connect(self._on_state)
        self.engine.position.connect(self._on_position)
        self.engine.infoChanged.connect(self.osd.badges.set_info)
        self.engine.tracksChanged.connect(lambda t: setattr(self, "track_list", t))
        self.engine.notify.connect(win.toasts.push)
        self.engine.finished.connect(self._on_finished)

        self._zap = QTimer(self, singleShot=True, interval=170)
        self._zap.timeout.connect(self._load)
        self._cursor = QCursor.pos()
        self._watch = QTimer(self, interval=90)       # fare hareketi: hangi pencerenin üstünde olursa olsun
        self._watch.timeout.connect(self._watch_mouse)
        self._epg = QTimer(self, interval=30000)
        self._epg.timeout.connect(self._epg_tick)
        self._volume_save = QTimer(self, singleShot=True, interval=600)
        self._volume_save.timeout.connect(lambda: win.settings.update(volume=self.osd.volume.value()))
        win.installEventFilter(self)

    def start_engine(self) -> None:
        self.engine.start(int(self.surface.winId()))

    def _on_ready(self, ok: bool, message: str) -> None:
        self.engine_error = None if ok else message
        if not ok:
            log.error("Motor hazır değil: %s", message)
            self.win.engine_failed(message)

    # -- Oynatma ------------------------------------------------------------------------ #
    def open(self, item: MediaItem, playlist: list[MediaItem], start: Optional[float] = None) -> None:
        self.active = True
        self.playlist = playlist
        self.index = next((i for i, it in enumerate(playlist) if it.uid == item.uid), 0)
        self.osd.model.set_items(playlist, self.index)
        self._start = start
        self._cursor = QCursor.pos()
        self._watch.start()
        self._switch(item, immediate=True)

    def set_playlist(self, playlist: list[MediaItem]) -> None:
        """Geçmişten açılan bölümün listesini sonradan tamamlar."""
        if self.item is None or not self.active:
            return
        idx = next((i for i, it in enumerate(playlist) if it.uid == self.item.uid), -1)
        if idx >= 0:
            self.playlist, self.index = playlist, idx
            self.osd.model.set_items(playlist, idx)
            self._layout_controls()

    def _switch(self, item: MediaItem, immediate: bool = False) -> None:
        self._save_position()
        self.item = item
        self._pos = self._dur = 0.0
        self._programmes = []
        self.osd.model.current = self.index
        self.osd.view.viewport().update()
        self._layout_controls()
        self._show_titles()
        self.osd.set_status("Bağlanıyor…")
        self.osd.poke()
        self._load() if immediate else self._zap.start()

    def _load(self) -> None:
        item, provider = self.item, self.win.provider
        if item is None or provider is None:
            return
        lib = self.win.library
        start = self._start if self._start is not None else lib.resume_point(item)
        self._start = None
        lib.record_start(item)
        title = f"{item.parent_name} {item.episode_label}" if item.kind == EPISODE else item.name
        self.engine.play(PlayRequest(
            uid=item.uid, title=title, urls=provider.stream_urls(item), is_live=item.kind == LIVE, start=start,
            user_agent=item.user_agent or provider.user_agent, referrer=item.referrer))
        self._epg.stop()
        if item.kind == LIVE:
            self._epg.start()
            self._fetch_epg()

    def play_index(self, index: int) -> None:
        if 0 <= index < len(self.playlist) and index != self.index:
            self.index = index
            self._switch(self.playlist[index])

    def zap(self, step: int) -> None:
        i = self.index + step
        while 0 <= i < len(self.playlist) and self.playlist[i].is_separator:
            i += step
        if self.playlist and self.playlist[0].kind == LIVE:
            i %= len(self.playlist)
        self.play_index(i)

    def leave(self) -> None:
        if not self.active:
            return
        self._save_position()
        self.active = False
        for t in (self._zap, self._watch, self._epg):
            t.stop()
        self.engine.stop()
        self.osd.shut()
        self.item = None
        self.left.emit()

    # -- Motor olayları -------------------------------------------------------------------- #
    def _on_state(self, state: str) -> None:
        self.state = state
        if not self.active:
            return
        self.osd.play.set_icon("play" if state in (engine.PAUSED, engine.FAILED, engine.ENDED) else "pause")
        text = {engine.OPENING: "Bağlanıyor…", engine.BUFFERING: "Arabelleğe alınıyor…",
                engine.RECONNECTING: "Yeniden bağlanılıyor…",
                engine.FAILED: "Bu yayına şu anda ulaşılamıyor"}.get(state, "")
        self.osd.set_status(text, busy=state != engine.FAILED, failed=state == engine.FAILED)
        if state in (engine.PAUSED, engine.FAILED):
            self.osd.poke()

    def _on_position(self, pos: float, dur: float, buffered: float) -> None:
        if not self.active or self.item is None:
            return
        self._pos, self._dur = pos, dur
        if self.item.kind != LIVE and time.monotonic() - self._saved_at > 10:
            self._save_position()
        if not self.osd.isVisible():
            return
        o = self.osd
        if self.item.kind == LIVE:
            now = current_programme(self._programmes)
            if now:
                o.left_time.setText(datetime.fromtimestamp(now.start).strftime("%H:%M"))
                o.right_time.setText(datetime.fromtimestamp(now.stop).strftime("%H:%M"))
                o.seek.set_values(time.time() - now.start, now.stop - now.start, 0, False)
            else:
                o.left_time.setText("CANLI")
                o.right_time.setText(f"Tampon {buffered:.0f} sn")
                o.seek.set_values(1, 1, 0, False)
        else:
            o.left_time.setText(clock(pos))
            o.right_time.setText(f"-{clock(dur - pos)}" if dur else "")
            o.seek.set_values(pos, dur, buffered, dur > 0)

    def _on_finished(self, uid: str) -> None:
        if not self.active or self.item is None or self.item.uid != uid:
            return
        self._pos = self._dur
        self._save_position()
        nxt = self.index + 1
        if self.item.kind == EPISODE and self.win.settings["autoplay_next"] and nxt < len(self.playlist):
            ep = self.playlist[nxt]
            self.win.toasts.push("info", f"Sıradaki bölüm: {ep.episode_label}")
            self._pos = self._dur = 0.0
            self.play_index(nxt)
        else:
            self.leave()

    def _save_position(self) -> None:
        if self.item is not None and self.item.kind != LIVE and self._dur > 0:
            self.win.library.record_position(self.item, self._pos, self._dur)
            self._saved_at = time.monotonic()

    # -- Yayın akışı --------------------------------------------------------------------------- #
    def _fetch_epg(self) -> None:
        item, provider = self.item, self.win.provider
        if item is None or provider is None:
            return

        def done(programmes: list[Programme]) -> None:
            if self.item is item:
                self._programmes = programmes
                self._show_titles()
        self.win.tasks.run(lambda: provider.short_epg(item), done)

    def _epg_tick(self) -> None:
        if self._programmes and current_programme(self._programmes) is None:
            self._fetch_epg()
        self._show_titles()

    def _show_titles(self) -> None:
        item = self.item
        if item is None:
            return
        if item.kind == LIVE:
            title = f"{item.number}  {item.name}" if item.number else item.name
            now = current_programme(self._programmes)
            sub = item.category
            if now:
                after = next((p for p in self._programmes if p.start >= now.stop), None)
                sub = f"Şimdi: {now.title}" + (f"   Sonra: {after.title}" if after else "")
        elif item.kind == EPISODE:
            title, sub = item.parent_name, f"{item.episode_label} · {item.name}"
        else:
            title, sub = item.display_name, " · ".join(x for x in (item.year, item.category) if x)
        self.osd.title.setText(title)
        self.osd.subtitle.setText(sub)

    def _layout_controls(self) -> None:
        o, live = self.osd, self.item is not None and self.item.kind == LIVE
        many = len(self.playlist) > 1 and (live or (self.item is not None and self.item.kind == EPISODE))
        for w in (o.prev, o.next, o.list_btn):
            w.setVisible(many)
        for w in (o.rew, o.fwd):
            w.setVisible(not live)
        o.panel_title.setText("Kanallar" if live else "Bölümler")
        o.prev.setToolTip("Önceki kanal (PageUp)" if live else "Önceki bölüm (PageUp)")
        o.next.setToolTip("Sonraki kanal (PageDown)" if live else "Sonraki bölüm (PageDown)")

    # -- Denetimler ------------------------------------------------------------------------------- #
    def set_volume(self, value: int) -> None:
        if self.win.settings["muted"] and value > 0:
            self.win.settings.update(muted=False)
            self.engine.set_muted(False)
        self.engine.set_volume(value)
        self._volume_save.start()
        self._sync_volume_icon()

    def nudge_volume(self, delta: int) -> None:
        self.osd.volume.setValue(self.osd.volume.value() + delta)
        self.osd.poke()

    def toggle_mute(self) -> None:
        muted = not self.win.settings["muted"]
        self.win.settings.update(muted=muted)
        self.engine.set_muted(muted)
        self._sync_volume_icon()

    def _sync_volume_icon(self) -> None:
        self.osd.mute.set_icon("mute" if self.win.settings["muted"] or self.osd.volume.value() == 0 else "volume")

    def cycle_aspect(self) -> None:
        modes = engine.ASPECT_MODES
        mode = modes[(modes.index(self.win.settings["aspect"]) + 1) % len(modes)]
        self.win.settings.update(aspect=mode)
        self.engine.set_aspect(mode)
        self._sync_aspect()
        self.osd.poke()

    def _sync_aspect(self) -> None:
        mode = self.win.settings["aspect"]
        if mode not in engine.ASPECT_MODES:
            mode = "original"
            self.win.settings.update(aspect=mode)
        self.osd.aspect.setText("  " + engine.ASPECT_LABELS[mode])

    def handle_key(self, e) -> bool:
        if not self.active:
            return False
        k, K = e.key(), Qt.Key
        live = self.item is not None and self.item.kind == LIVE
        if k == K.Key_Escape:
            if self.osd.panel.isVisible():
                self.osd.panel.hide()
            elif self.win.isFullScreen():
                self.win.toggle_fullscreen()
            else:
                self.leave()
            return True
        if k == K.Key_Backspace:
            self.leave()
            return True
        actions: dict[int, Callable[[], None]] = {
            K.Key_Space: self.engine.toggle_pause, K.Key_MediaPlay: self.engine.toggle_pause,
            K.Key_MediaTogglePlayPause: self.engine.toggle_pause,
            K.Key_F: self.win.toggle_fullscreen, K.Key_M: self.toggle_mute, K.Key_A: self.cycle_aspect,
            K.Key_PageUp: lambda: self.zap(-1), K.Key_MediaPrevious: lambda: self.zap(-1),
            K.Key_PageDown: lambda: self.zap(1), K.Key_MediaNext: lambda: self.zap(1),
            K.Key_Up: lambda: self.nudge_volume(5), K.Key_Down: lambda: self.nudge_volume(-5),
        }
        if len(self.playlist) > 1:
            actions[K.Key_L] = self.osd.toggle_panel
        if not live:
            actions[K.Key_Left] = lambda: self.engine.seek_by(-10)
            actions[K.Key_Right] = lambda: self.engine.seek_by(10)
        fn = actions.get(k)
        if fn is None:
            return False
        fn()
        self.osd.poke()
        return True

    # -- Pencere olayları ---------------------------------------------------------------------------- #
    def _watch_mouse(self) -> None:
        pos = QCursor.pos()
        if pos == self._cursor:
            return
        self._cursor = pos
        inside = QRect(self.mapToGlobal(QPoint(0, 0)), self.size()).contains(pos)
        if inside and QApplication.applicationState() == Qt.ApplicationState.ApplicationActive:
            self.osd.poke()

    def eventFilter(self, obj: QObject, e: QEvent) -> bool:
        if obj is self.win and self.active and self.osd.isVisible():
            if e.type() in (QEvent.Type.Move, QEvent.Type.Resize):
                self.osd.sync()
            elif e.type() == QEvent.Type.WindowStateChange and self.win.isMinimized():
                self.osd.hide()
        return False

    def resizeEvent(self, e) -> None:
        self.surface.setGeometry(self.rect())
        if self.osd.isVisible():
            self.osd.sync()

    def keyPressEvent(self, e) -> None:
        if not self.handle_key(e):
            super().keyPressEvent(e)


# --------------------------------------------------------------------------- #
#  Hesap ve ayar pencereleri
# --------------------------------------------------------------------------- #

class AccountDialog(QDialog):
    """Xtream Codes veya M3U hesabı ekleme / düzenleme. Kaydetmeden önce bağlantıyı dener."""

    def __init__(self, win: "MainWindow", account: Optional[Account] = None, start_tab: int = 0):
        super().__init__(win)
        self.win, self.account = win, account
        self.result_account: Optional[Account] = None
        self._token = object()
        self.setWindowTitle("Hesabı düzenle" if account else "Hesap ekle")
        self.setFixedWidth(520)
        col = QVBoxLayout(self)
        col.setContentsMargins(32, 26, 32, 26)
        col.setSpacing(10)
        self.tabs = QTabBar()
        self.tabs.addTab("Xtream Codes")
        self.tabs.addTab("M3U / M3U8")
        self.tabs.setDrawBase(False)
        col.addWidget(self.tabs)
        col.addSpacing(6)
        self.name = self._field(col, "Hesap adı", "Örn. Salon")
        self.stack = QStackedWidget()
        col.addWidget(self.stack)

        x = QWidget()
        xl = QVBoxLayout(x)
        xl.setContentsMargins(0, 0, 0, 0)
        xl.setSpacing(10)
        self.server = self._field(xl, "Sunucu adresi", "http://sunucu.com:8080")
        self.user = self._field(xl, "Kullanıcı adı")
        self.password = self._field(xl, "Şifre")
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.stack.addWidget(x)

        m = QWidget()
        ml = QVBoxLayout(m)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.setSpacing(10)
        ml.addWidget(label("Liste adresi veya dosya", "muted"))
        row = QHBoxLayout()
        self.source = QLineEdit(placeholderText="http://…/liste.m3u  veya  C:\\Listeler\\tv.m3u8")
        self.source.textChanged.connect(self._suggest_xtream)
        browse = button("Gözat", "", "folder")
        browse.clicked.connect(self._browse)
        row.addWidget(self.source, 1)
        row.addWidget(browse)
        ml.addLayout(row)
        self.suggest = button("Bu bir Xtream adresi. Xtream hesabı olarak ekle", "ghost", "right")
        self.suggest.setToolTip("Xtream hesabı kategori, afiş, sezon ve yayın akışı bilgisini de getirir")
        self.suggest.clicked.connect(self._convert)
        self.suggest.hide()
        ml.addWidget(self.suggest, 0, Qt.AlignmentFlag.AlignLeft)
        ml.addStretch(1)
        self.stack.addWidget(m)

        self.agent = self._field(col, "User-Agent (isteğe bağlı)", DEFAULT_USER_AGENT)
        tls = QHBoxLayout()
        self.verify = Switch(True)
        self.verify.setAccessibleName("Sertifika doğrulama")
        tls.addWidget(self.verify)
        tls.addWidget(label("HTTPS sertifikasını doğrula", "muted"), 1)
        col.addLayout(tls)
        self.status = label("", "error", wrap=True)
        col.addWidget(self.status)
        self.status.hide()
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = button("Vazgeç", "ghost")
        cancel.clicked.connect(self.reject)
        self.save = button("Bağlan ve Kaydet", "primary")
        self.save.setDefault(True)
        self.save.clicked.connect(self._submit)
        buttons.addWidget(cancel)
        buttons.addWidget(self.save)
        col.addSpacing(6)
        col.addLayout(buttons)
        self.tabs.currentChanged.connect(self._tab_changed)

        if account:
            self.name.setText(account.name)
            self.server.setText(account.server)
            self.user.setText(account.username)
            self.password.setText(account.password)
            self.source.setText(account.source)
            self.agent.setText(account.user_agent)
            self.verify.setChecked(account.verify_tls)
            start_tab = 0 if account.type == "xtream" else 1
        self.tabs.setCurrentIndex(start_tab)
        self._tab_changed(start_tab)

    @staticmethod
    def _field(layout: QVBoxLayout, title: str, placeholder: str = "") -> QLineEdit:
        box = QVBoxLayout()
        box.setSpacing(5)
        lb = label(title, "muted")
        edit = QLineEdit(placeholderText=placeholder)
        lb.setBuddy(edit)
        edit.setAccessibleName(title)
        box.addWidget(lb)
        box.addWidget(edit)
        layout.addLayout(box)
        return edit

    def _tab_changed(self, i: int) -> None:
        self.stack.setCurrentIndex(i)
        self._message("")

    def _message(self, text: str, role: str = "error") -> None:
        self.status.setProperty("role", role)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.status.setText(text)
        self.status.setVisible(bool(text))

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "M3U listesi seç", "", "Oynatma listeleri (*.m3u *.m3u8 *.txt);;Tüm dosyalar (*)")
        if path:
            self.source.setText(path)

    def _suggest_xtream(self, text: str) -> None:
        self.suggest.setVisible(xtream_from_m3u_url(text) is not None)

    def _convert(self) -> None:
        found = xtream_from_m3u_url(self.source.text())
        if found:
            self.server.setText(found[0])
            self.user.setText(found[1])
            self.password.setText(found[2])
            self.tabs.setCurrentIndex(0)

    def _submit(self) -> None:
        xtream = self.tabs.currentIndex() == 0
        server, source = normalize_server(self.server.text()), self.source.text().strip().strip('"')
        if xtream and not (server and self.user.text().strip() and self.password.text()):
            return self._message("Sunucu adresi, kullanıcı adı ve şifre gerekli.")
        if not xtream and not source:
            return self._message("Bir liste adresi yazın veya dosya seçin.")
        acc = Account(
            name=self.name.text().strip() or (server.split("//")[-1] if xtream else os.path.basename(source.split("?")[0]) or "M3U"),
            type="xtream" if xtream else "m3u", server=server if xtream else "",
            username=self.user.text().strip() if xtream else "", password=self.password.text() if xtream else "",
            source="" if xtream else source, user_agent=self.agent.text().strip(), verify_tls=self.verify.isChecked())
        if self.account:
            acc.id = self.account.id
        provider = make_provider(acc, self.win.settings)
        self.save.setEnabled(False)
        self.save.setText("Bağlanıyor…")
        self._message("Bağlantı deneniyor…", "muted")
        token = self._token = object()

        def ok(_: Any) -> None:
            if self._token is token:
                self.result_account = acc
                self.accept()

        def fail(message: str) -> None:
            if self._token is token:
                self.save.setEnabled(True)
                self.save.setText("Bağlan ve Kaydet")
                self._message(message)
        self.win.tasks.run(provider.authenticate if xtream else provider.load_catalog, ok, fail)

    def reject(self) -> None:
        self._token = None
        super().reject()


class AccountsDialog(QDialog):
    """Kayıtlı hesapları düzenleme ve silme."""

    def __init__(self, win: "MainWindow"):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Hesapları yönet")
        self.setMinimumSize(560, 380)
        col = QVBoxLayout(self)
        col.setContentsMargins(28, 24, 28, 24)
        col.setSpacing(12)
        col.addWidget(label("Hesaplar", "h2"))
        self.area = SmoothScrollArea()
        col.addWidget(self.area, 1)
        row = QHBoxLayout()
        add = button("Hesap Ekle", "primary", "plus")
        add.clicked.connect(self._add)
        done = button("Kapat", "ghost")
        done.clicked.connect(self.accept)
        row.addWidget(add)
        row.addStretch(1)
        row.addWidget(done)
        col.addLayout(row)
        self._rebuild()

    def _rebuild(self) -> None:
        body = QWidget()
        col = QVBoxLayout(body)
        col.setContentsMargins(0, 0, 8, 0)
        col.setSpacing(8)
        for acc in self.win.accounts.accounts:
            card = QFrame()
            card.setObjectName("acc")
            card.setStyleSheet(f"#acc {{ background: {CARD}; border-radius: 6px; }}")
            row = QHBoxLayout(card)
            row.setContentsMargins(16, 10, 10, 10)
            names = QVBoxLayout()
            names.setSpacing(2)
            title = label(acc.name + ("  (etkin)" if acc.id == self.win.settings["active_account"] else ""))
            title.setStyleSheet("font-weight: 700; font-size: 15px;")
            names.addWidget(title)
            where = acc.server.split("//")[-1] if acc.type == "xtream" else redact(acc.source)
            names.addWidget(label(f"{'Xtream' if acc.type == 'xtream' else 'M3U'} · {where[:56]}", "hint"))
            row.addLayout(names, 1)
            use = button("Geç", "")
            use.clicked.connect(lambda _=False, a=acc: (self.accept(), self.win.activate_account(a)))
            use.setVisible(acc.id != self.win.settings["active_account"])
            edit = IconButton("edit", "Düzenle", 18, 36)
            edit.clicked.connect(lambda _=False, a=acc: self._edit(a))
            trash = IconButton("trash", "Sil", 18, 36)
            trash.clicked.connect(lambda _=False, a=acc: self._remove(a))
            for w in (use, edit, trash):
                row.addWidget(w)
            col.addWidget(card)
        if not self.win.accounts.accounts:
            col.addWidget(label("Henüz hesap yok.", "muted"))
        col.addStretch(1)
        self.area.setWidget(body)

    def _add(self) -> None:
        self.accept()
        self.win.add_account()

    def _edit(self, acc: Account) -> None:
        self.accept()
        self.win.edit_account(acc)

    def _remove(self, acc: Account) -> None:
        box = QMessageBox(QMessageBox.Icon.Question, "Hesabı sil",
                          f"\u201c{acc.name}\u201d silinsin mi?\nBu hesaba ait favoriler ve izleme geçmişi de silinir.",
                          parent=self)
        yes = box.addButton("Sil", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("Vazgeç", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is yes:
            self.win.remove_account(acc)
            self._rebuild()


class SettingsDialog(QDialog):
    def __init__(self, win: "MainWindow"):
        super().__init__(win)
        self.win = win
        s = win.settings
        self.setWindowTitle("Ayarlar")
        self.setMinimumSize(680, 620)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        area = SmoothScrollArea()
        body = QWidget()
        self.col = QVBoxLayout(body)
        self.col.setContentsMargins(34, 24, 34, 10)
        self.col.setSpacing(4)
        area.setWidget(body)
        root.addWidget(area, 1)

        self._section("Oynatma")
        self.hwdec = self._combo("Donanım hızlandırma", "4K HEVC/HDR için açık kalmalı. Görüntü bozulursa DXVA2 veya Kapalı deneyin.",
                                 (("Otomatik (önerilen)", "auto-safe"), ("D3D11VA", "d3d11va"), ("DXVA2", "dxva2"),
                                  ("Kapalı (işlemci)", "no")), s["hwdec"])
        self.quality = self._combo("Görüntü işleme", "Zayıf ekran kartında 4K 60 fps takılıyorsa Hızlı seçin.",
                                   (("Hızlı", "fast"), ("Dengeli", "balanced"), ("Yüksek kalite", "high")), s["quality"])
        self.deint = self._combo("Deinterlace", "Geçmeli (1080i) yayınlardaki tarak izini giderir.",
                                 (("Otomatik", "auto"), ("Her zaman açık", "yes"), ("Kapalı", "no")), s["deinterlace"])
        self.next = self._switch("Sonraki bölümü otomatik oynat", "", s["autoplay_next"])

        self._section("Arabellek")
        self.buffer = self._slider("Arabellek süresi", "İleriye doğru tutulan yayın. Bağlantı dalgalanıyorsa artırın.",
                                   2, 120, s["buffer_secs"], "sn")
        self.cache = self._slider("Bellek sınırı", "4K yayın saniyede 3–8 MB tutar.", 64, 1024, s["cache_mb"], "MB", 32)
        self.pre = self._slider("Açılış tamponu", "Kanal açılmadan önce doldurulur. 0 en hızlı kanal geçişidir.",
                                0, 15, s["prebuffer_secs"], "sn")

        self._section("Ağ")
        self.agent = QLineEdit(s["user_agent"], placeholderText=DEFAULT_USER_AGENT)
        self.agent.setMinimumWidth(290)
        self._row("User-Agent", "Boşsa varsayılan kullanılır. Hesaba özel değer önceliklidir.", self.agent)
        self.live = self._combo("Canlı yayın biçimi", "Açılmayan yayında diğer biçim kendiliğinden denenir.",
                                (("MPEG-TS", "ts"), ("HLS (m3u8)", "m3u8")), s["live_format"])
        self.timeout = self._slider("Zaman aşımı", "Bu süre veri gelmezse yayın kopmuş sayılır.", 5, 60,
                                    s["network_timeout"], "sn")
        self.reconnect = self._switch("Kopan yayına yeniden bağlan", "", s["reconnect"])
        self.attempts = self._slider("Deneme sayısı", "", 1, 50, s["reconnect_max"], "")

        self._section("Veriler")
        clear = button("Geçmişi Temizle")
        clear.setEnabled(win.library is not None)
        clear.clicked.connect(lambda: (win.library.clear_history(), win.home.refresh_history(),
                                       clear.setText("Temizlendi"), clear.setEnabled(False)))
        self._row("İzleme geçmişi", "Etkin hesabın \u201cSon İzlenenler\u201d ve kaldığı yer kayıtları.", clear)
        folder = QLineEdit(str(data_dir()), readOnly=True)
        folder.setMinimumWidth(290)
        folder.setCursorPosition(0)
        self._row("Veri klasörü", "Hesaplar, favoriler, önbellek ve kadraj.log burada.", folder)
        self.col.addStretch(1)

        foot = QHBoxLayout()
        foot.setContentsMargins(34, 12, 34, 20)
        reset = button("Varsayılanlar", "ghost")
        reset.clicked.connect(self._defaults)
        cancel = button("Vazgeç", "ghost")
        cancel.clicked.connect(self.reject)
        save = button("Kaydet", "primary")
        save.setDefault(True)
        save.clicked.connect(self._save)
        foot.addWidget(reset)
        foot.addStretch(1)
        foot.addWidget(cancel)
        foot.addWidget(save)
        root.addLayout(foot)

    # -- Form yardımcıları ------------------------------------------------------- #
    def _section(self, title: str) -> None:
        lb = label(title, "h2")
        lb.setContentsMargins(0, 14, 0, 6)
        self.col.addWidget(lb)

    def _row(self, title: str, hint: str, control: QWidget) -> None:
        w = QWidget()
        row = QHBoxLayout(w)
        row.setContentsMargins(0, 7, 0, 7)
        row.setSpacing(20)
        text = QVBoxLayout()
        text.setSpacing(2)
        text.addWidget(label(title))
        if hint:
            text.addWidget(label(hint, "hint", wrap=True))
        row.addLayout(text, 1)
        row.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        control.setAccessibleName(title)
        self.col.addWidget(w)

    def _combo(self, title: str, hint: str, options: tuple, value: str) -> QComboBox:
        c = QComboBox()
        for text, data in options:
            c.addItem(text, data)
        c.setCurrentIndex(max(0, c.findData(value)))
        c.setMinimumWidth(200)
        c.installEventFilter(self)
        self._row(title, hint, c)
        return c

    def _switch(self, title: str, hint: str, value: bool) -> Switch:
        s = Switch(value)
        self._row(title, hint, s)
        return s

    def _slider(self, title: str, hint: str, lo: int, hi: int, value: int, unit: str, step: int = 1) -> QSlider:
        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        s = QSlider(Qt.Orientation.Horizontal)
        s.setRange(lo // step, hi // step)
        s.setProperty("step", step)
        s.setFixedWidth(210)
        s.installEventFilter(self)
        out = label("")
        out.setFixedWidth(66)
        out.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        s.valueChanged.connect(lambda v: out.setText(f"{v * step} {unit}".strip()))
        s.setValue(value // step)
        out.setText(f"{s.value() * step} {unit}".strip())
        row.addWidget(s)
        row.addWidget(out)
        self._row(title, hint, box)
        return s

    def eventFilter(self, obj: QObject, e: QEvent) -> bool:
        if e.type() == QEvent.Type.Wheel:             # sayfa kaydırılırken değer değişmesin
            e.ignore()
            return True
        return super().eventFilter(obj, e)

    def _defaults(self) -> None:
        d = DEFAULT_SETTINGS
        for combo, key in ((self.hwdec, "hwdec"), (self.quality, "quality"), (self.deint, "deinterlace"),
                           (self.live, "live_format")):
            combo.setCurrentIndex(combo.findData(d[key]))
        for slider, key in ((self.buffer, "buffer_secs"), (self.cache, "cache_mb"), (self.pre, "prebuffer_secs"),
                            (self.timeout, "network_timeout"), (self.attempts, "reconnect_max")):
            slider.setValue(d[key] // slider.property("step"))
        self.next.setChecked(d["autoplay_next"])
        self.reconnect.setChecked(d["reconnect"])
        self.agent.clear()

    def _save(self) -> None:
        def val(s: QSlider) -> int:
            return s.value() * s.property("step")
        self.win.settings.update(
            hwdec=self.hwdec.currentData(), quality=self.quality.currentData(), deinterlace=self.deint.currentData(),
            live_format=self.live.currentData(), autoplay_next=self.next.isChecked(), buffer_secs=val(self.buffer),
            cache_mb=val(self.cache), prebuffer_secs=val(self.pre), user_agent=self.agent.text().strip(),
            network_timeout=val(self.timeout), reconnect=self.reconnect.isChecked(), reconnect_max=val(self.attempts))
        self.accept()


# --------------------------------------------------------------------------- #
#  Ana pencere
# --------------------------------------------------------------------------- #

class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setMinimumSize(1040, 640)
        self.resize(1400, 860)
        self.settings = Settings()
        self.accounts = AccountStore()
        self.tasks = Tasks()
        self.images = ImageLoader(data_dir() / "cache" / "images")
        self.toasts = ToastHost(self)
        self.provider: Optional[Provider] = None
        self.library: Library = Library("none")
        self.catalog = Catalog()
        self._details: dict[str, MediaDetails] = {}
        self._session = 0
        self._page_before_search = "home"
        self._current = "home"
        self._maximized = False
        self._fullscreen_from_player = False

        self.root = QStackedWidget()
        self.setCentralWidget(self.root)
        self.shell = QWidget()
        self.shell.setObjectName("page")
        self.root.addWidget(self.shell)
        self.content = QStackedWidget(self.shell)
        self.home = HomePage(self)
        self.pages: dict[str, QWidget] = {
            "home": self.home, LIVE: BrowsePage(self, LIVE, "Canlı TV"), MOVIE: BrowsePage(self, MOVIE, "Filmler"),
            SERIES: BrowsePage(self, SERIES, "Diziler"), "list": BrowsePage(self, "list", "Listem"),
            "search": SearchPage(self), "status": StatusPage()}
        for page in self.pages.values():
            self.content.addWidget(page)
        self.nav = NavBar(self.shell)
        self.modal = DetailModal(self, self.shell)
        self.shell.installEventFilter(self)
        self.player = PlayerPage(self)
        self.root.addWidget(self.player)
        self.player.left.connect(self._player_left)

        self.nav.navigated.connect(self._nav_clicked)
        self.nav.searched.connect(self._search)
        self.nav.searchClosed.connect(self._search_closed)
        self.nav.accountClicked.connect(self._account_menu)
        self.nav.settingsClicked.connect(self.open_settings)
        self.home.verticalScrollBar().valueChanged.connect(self._sync_nav)

        QShortcut(QKeySequence("F11"), self, self.toggle_fullscreen)
        QShortcut(QKeySequence("Ctrl+F"), self, lambda: self.root.currentWidget() is self.shell and self.nav.open_search())
        QShortcut(QKeySequence("F5"), self, lambda: self.root.currentWidget() is self.shell and self.refresh_catalog())

        QTimer.singleShot(0, self._first_run)

    # -- Açılış ve hesaplar ------------------------------------------------------------- #
    def _first_run(self) -> None:
        self.player.start_engine()
        acc = self.accounts.get(self.settings["active_account"]) or next(iter(self.accounts.accounts), None)
        self.activate_account(acc) if acc else self._welcome()

    def _welcome(self) -> None:
        self._show_status("Kanallarınız, filmleriniz, dizileriniz tek ekranda",
                          "Başlamak için IPTV sağlayıcınızın verdiği hesap bilgisini veya oynatma listesini ekleyin.",
                          actions=(("Xtream Hesabı Ekle", "primary", lambda: self.add_account(0)),
                                   ("M3U Listesi Ekle", "", lambda: self.add_account(1))))
        self.nav.set_account("")

    def _show_status(self, title: str, text: str = "", busy: bool = False, actions: tuple = ()) -> None:
        self.pages["status"].show_message(title, text, busy, actions)
        self.content.setCurrentWidget(self.pages["status"])
        self.nav.set_enabled(False)
        self.nav.set_active("")
        self.nav.set_scroll(0)

    def add_account(self, tab: int = 0) -> None:
        self._account_dialog(AccountDialog(self, start_tab=tab))

    def edit_account(self, acc: Account) -> None:
        self._account_dialog(AccountDialog(self, acc))

    def _account_dialog(self, dlg: AccountDialog) -> None:
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.result_account:
            self.accounts.upsert(dlg.result_account)
            self.activate_account(dlg.result_account)

    def remove_account(self, acc: Account) -> None:
        active = acc.id == self.settings["active_account"]
        self.accounts.remove(acc.id)
        if active:
            self._session += 1
            self.provider, self.catalog, self.library = None, Catalog(), Library("none")
            self.settings.update(active_account="")
            nxt = next(iter(self.accounts.accounts), None)
            self.activate_account(nxt) if nxt else self._welcome()

    def activate_account(self, acc: Account) -> None:
        """Hesaba geçer: önce disk önbelleği (anında), sonra gerekirse sunucudan tazeleme."""
        self._session += 1
        session = self._session
        self.modal.dismiss()
        self.nav.close_search()
        self.settings.update(active_account=acc.id)
        self.provider = make_provider(acc, self.settings)
        self.library = Library(acc.id)
        self.catalog = Catalog()
        self._details.clear()
        self.nav.set_account(acc.name)
        self._show_status(acc.name, "Liste açılıyor…", busy=True)

        def cached(catalog: Optional[Catalog]) -> None:
            if session != self._session:
                return
            if catalog is None:
                self._download(session)
                return
            self._install(catalog)
            if time.time() - catalog.fetched_at > CATALOG_MAX_AGE:
                self._download(session, quiet=True)
        library = self.library

        def read_cache() -> Optional[Catalog]:
            catalog = Catalog.load_cache(acc)
            return catalog.build_home(library) if catalog else None
        self.tasks.run(read_cache, cached, lambda _: self._download(session))

    def refresh_catalog(self) -> None:
        if self.provider is not None:
            self.toasts.push("info", "Liste yenileniyor…")
            self._download(self._session, quiet=bool(self.catalog.total))

    def _download(self, session: int, quiet: bool = False) -> None:
        provider, library = self.provider, self.library
        if provider is None:
            return

        def progress(text: str) -> None:
            if not quiet:
                self.tasks.call_ui(lambda t: session == self._session and self.pages["status"].text.setText(t), text)

        def ok(catalog: Catalog) -> None:
            if session == self._session:
                self._install(catalog, keep_page=quiet)
                if quiet:
                    self.toasts.push("info", "Liste güncellendi")

        def fail(message: str) -> None:
            if session != self._session:
                return
            if quiet:
                self.toasts.push("error", f"Liste yenilenemedi. {message}")
                return
            acc = provider.account
            self._show_status("Listeye ulaşılamadı", message, actions=(
                ("Tekrar Dene", "primary", lambda: self.activate_account(acc)),
                ("Hesabı Düzenle", "", lambda: self.edit_account(acc))))
        self.tasks.run(lambda: provider.load_catalog(progress).build_home(library), ok, fail)

    def _install(self, catalog: Catalog, keep_page: bool = False) -> None:
        self.catalog = catalog
        if self.provider:
            self.provider.catalog = catalog
        self.nav.set_enabled(True)
        self.home.populate()
        for key in (LIVE, MOVIE, SERIES, "list"):
            self.pages[key].populate()
        self.navigate(self._current if keep_page and self._current != "search" else "home")

    def _account_menu(self, pos: QPoint) -> None:
        menu = QMenu(self)
        for acc in self.accounts.accounts:
            act = menu.addAction(acc.name)
            act.setCheckable(True)
            act.setChecked(acc.id == self.settings["active_account"])
            act.triggered.connect(lambda _=False, a=acc: self.activate_account(a))
        info = self.catalog.info
        if info.get("expires"):
            menu.addSeparator()
            when = datetime.fromtimestamp(info["expires"]).strftime("%d.%m.%Y")
            conn = f" · {info['max_connections']} bağlantı" if info.get("max_connections") else ""
            menu.addAction(f"Bitiş {when}{conn}").setEnabled(False)
        if self.accounts.accounts:
            menu.addSeparator()
            menu.addAction(icon("refresh", 18), "Listeyi yenile (F5)", self.refresh_catalog)
            menu.addAction(icon("edit", 18), "Hesapları yönet…", lambda: AccountsDialog(self).exec())
        menu.addAction(icon("plus", 18), "Hesap ekle…", lambda: self.add_account(0))
        menu.exec(pos)

    def open_settings(self) -> None:
        if SettingsDialog(self).exec() == QDialog.DialogCode.Accepted:
            self.player.engine.apply_settings(self.settings.snapshot())
            http = getattr(self.provider, "http", None)
            if http is not None:
                http.session.headers["User-Agent"] = self.provider.user_agent
            self.toasts.push("info", "Ayarlar kaydedildi")

    # -- Gezinme --------------------------------------------------------------------------- #
    def _nav_clicked(self, key: str) -> None:
        self.nav.close_search()
        self.navigate(key)

    def navigate(self, key: str) -> None:
        if self.provider is None or not self.nav.search_btn.isEnabled():
            return
        page = self.pages[key]
        if key == "list":
            page.populate()
        self._current = key
        self.content.setCurrentWidget(page)
        self.nav.set_active(key)
        self.home.hero.set_active(key == "home")
        self._sync_nav()
        page.setFocus()

    def _sync_nav(self, *_: Any) -> None:
        home = self.content.currentWidget() is self.home
        self.nav.set_scroll(self.home.verticalScrollBar().value() if home else 200)

    def _search(self, text: str) -> None:
        if self._current != "search":
            self._page_before_search = self._current
            self._current = "search"
        self.pages["search"].set_query(text)
        self.content.setCurrentWidget(self.pages["search"])
        self.home.hero.set_active(False)
        self.nav.set_active("")
        self._sync_nav()

    def _search_closed(self) -> None:
        if self._current == "search":
            self.navigate(self._page_before_search)

    # -- Kartlar --------------------------------------------------------------------------------- #
    def bind_cards(self, view: Any) -> None:
        view.activated.connect(self.activate)
        view.playRequested.connect(lambda item, items: self.play(item, items if item.kind == LIVE else None))
        view.favoriteToggled.connect(self.toggle_favorite)

    def activate(self, item: MediaItem, items: Optional[list[MediaItem]]) -> None:
        """Karta tıklama: kanal hemen açılır, film/dizi ayrıntı modalını açar."""
        if item.kind == LIVE:
            if not item.is_separator:
                self.play(item, items)
        else:
            self.modal.open(self.series_of(item) if item.kind == EPISODE else item)

    def series_of(self, ep: MediaItem) -> MediaItem:
        found = next((s for s in self.catalog.items[SERIES] if s.uid == ep.parent), None)
        return found or MediaItem(SERIES, ep.parent.split(":", 1)[-1], ep.parent_name, category=ep.category,
                                  logo=ep.logo, backdrop=ep.backdrop).finish()

    def toggle_favorite(self, item: MediaItem) -> None:
        added = self.library.toggle_favorite(item)
        self.toasts.push("info", f"{item.display_name}: " + ("listenize eklendi" if added else "listenizden çıkarıldı"), 2.2)
        self.home.hero.refresh_state()
        if self._current == "list":
            self.pages["list"].populate()

    def fetch_details(self, item: MediaItem, ok: Callable[[MediaDetails], None],
                      err: Optional[Callable[[str], None]] = None) -> None:
        provider, session = self.provider, self._session
        if item.uid in self._details:
            ok(self._details[item.uid])
            return
        if provider is None:
            return

        def done(d: MediaDetails) -> None:
            if session == self._session:
                if len(self._details) > 200:
                    self._details.pop(next(iter(self._details)))
                self._details[item.uid] = d
                ok(d)
        self.tasks.run(lambda: provider.details(item), done, err)

    # -- Oynatma --------------------------------------------------------------------------------------- #
    def play(self, item: MediaItem, playlist: Optional[list[MediaItem]] = None, start: Optional[float] = None) -> None:
        if self.player.engine_error:
            self._engine_dialog(self.player.engine_error)
            return
        if item.kind == SERIES:
            self._play_series(item)
            return
        if item.kind == LIVE:
            mixed = playlist is None or any(i.kind != LIVE for i in playlist[:60])
            if mixed or all(i.uid != item.uid for i in playlist or []):
                playlist = self.catalog.by_category(LIVE, item.category_id) or [item]
        else:
            playlist = playlist if playlist and item.kind == EPISODE and playlist[0].kind == EPISODE else [item]
        self.home.hero.set_active(False)
        self.root.setCurrentWidget(self.player)
        self.player.setFocus()
        self.player.open(item, playlist, start)
        if item.kind == EPISODE and len(playlist) == 1:
            self.fetch_details(self.series_of(item), lambda d: self.player.set_playlist(
                [e for eps in d.seasons.values() for e in eps]))

    def _play_series(self, item: MediaItem) -> None:
        def ok(d: MediaDetails) -> None:
            eps = [e for s in d.seasons.values() for e in s]
            target = next_episode(self.library, item, eps)
            if target:
                self.play(target, eps)
            else:
                self.toasts.push("error", f"{item.name}: bölüm bulunamadı")
        self.fetch_details(item, ok, lambda m: self.toasts.push("error", m))

    def _player_left(self) -> None:
        if self.isFullScreen() and self._fullscreen_from_player:
            self.toggle_fullscreen()
        self.root.setCurrentWidget(self.shell)
        self.home.refresh_history()
        self.home.hero.set_active(self._current == "home")
        if self.modal.isVisible() and self.modal.item is not None:
            self.modal._fill()
            self.modal.episodes.update()
            self.modal.setFocus()
        else:
            self.content.currentWidget().setFocus()

    def engine_failed(self, message: str) -> None:
        self.toasts.push("error", "Oynatma motoru başlatılamadı: mpv-2.dll dosyasını kontrol edin", 7)
        if self.player.active:
            self.player.leave()
            self._engine_dialog(message)

    def _engine_dialog(self, message: str) -> None:
        box = QMessageBox(QMessageBox.Icon.Warning, "Oynatma motoru hazır değil", message, parent=self)
        box.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        box.addButton("Tamam", QMessageBox.ButtonRole.AcceptRole)
        box.exec()

    # -- Pencere ----------------------------------------------------------------------------------------- #
    def toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self.showMaximized() if self._maximized else self.showNormal()
        else:
            self._maximized = self.isMaximized()
            self._fullscreen_from_player = self.player.active
            self.showFullScreen()
        self.player.osd.full.set_icon("shrink" if self.isFullScreen() else "expand")
        if self.player.active:
            QTimer.singleShot(60, self.player.osd.sync)
            self.player.osd.poke()

    def keyPressEvent(self, e) -> None:
        if self.player.active and self.player.handle_key(e):
            return
        if e.key() == Qt.Key.Key_Escape and self._current == "search":
            self.nav.close_search()
            self._search_closed()
            return
        if e.key() == Qt.Key.Key_Escape and self.isFullScreen():
            self.toggle_fullscreen()
            return
        super().keyPressEvent(e)

    def eventFilter(self, obj: QObject, e: QEvent) -> bool:
        if obj is self.shell and e.type() == QEvent.Type.Resize:
            self.content.setGeometry(self.shell.rect())
            self.nav.setGeometry(0, 0, self.shell.width(), NAV_HEIGHT)
            self.modal.setGeometry(self.shell.rect())
        return False

    def closeEvent(self, e) -> None:
        self.player.leave()
        self.hide()
        self.player.engine.shutdown(QApplication.processEvents)
        self.images.close()
        self.tasks.close()
        e.accept()


# --------------------------------------------------------------------------- #
#  Başlatma
# --------------------------------------------------------------------------- #

def setup_logging() -> None:
    handler = RotatingFileHandler(data_dir() / "kadraj.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    if sys.stderr is not None and os.environ.get("KADRAJ_DEBUG"):
        root.addHandler(logging.StreamHandler())


def install_crash_guard() -> None:
    """Yakalanmayan hata uygulamayı düşürmesin: günlüğe yaz, kısa bildirim göster."""
    def hook(kind, value, tb) -> None:
        if issubclass(kind, KeyboardInterrupt):
            sys.__excepthook__(kind, value, tb)
            return
        log.critical("Yakalanmayan hata", exc_info=(kind, value, tb))
        win = next((w for w in QApplication.topLevelWidgets() if isinstance(w, MainWindow)), None)
        if win is not None:
            try:
                win.toasts.push("error", "Beklenmeyen bir hata oluştu, ayrıntı kadraj.log dosyasında")
            except Exception:
                pass
    sys.excepthook = hook
    threading.excepthook = lambda a: hook(a.exc_type, a.exc_value, a.exc_traceback)


def main() -> int:
    setup_logging()
    if os.name == "nt":                               # görev çubuğunda kendi simgesiyle görünsün
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("kadraj.player")
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    apply_theme(app, data_dir() / "cache" / "ui")
    app.setWindowIcon(app_icon())
    install_crash_guard()
    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
