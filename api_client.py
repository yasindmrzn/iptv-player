"""
api_client.py - KADRAJ veri katmanı (Qt'den bağımsız)

İçerik
  * Yerel JSON depolama : ayarlar, hesaplar, favoriler, izleme geçmişi
  * XtreamProvider      : Xtream Codes player_api.php istemcisi
  * M3UProvider         : M3U / M3U8 (URL veya yerel dosya) ayrıştırıcısı
  * Catalog             : kanal / film / dizi kataloğu, disk önbelleği, anlık arama
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import os
import re
import sys
import threading
import time
import unicodedata
import uuid
from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Callable, Iterable, Optional
from urllib.parse import parse_qs, quote, unquote, urlsplit

import requests

try:  # Büyük listelerde JSON çözümlemesini belirgin hızlandırır, zorunlu değildir.
    import orjson
except ImportError:
    orjson = None

APP_NAME = "KADRAJ"
APP_VERSION = "1.0.0"
DEFAULT_USER_AGENT = f"{APP_NAME}/{APP_VERSION} (libmpv)"

log = logging.getLogger("kadraj.api")

LIVE, MOVIE, SERIES, EPISODE = "live", "movie", "series", "episode"


# --------------------------------------------------------------------------- #
#  Yardımcılar
# --------------------------------------------------------------------------- #

def data_dir() -> Path:
    """Kullanıcı verilerinin tutulduğu klasör (KADRAJ_HOME ile değiştirilebilir)."""
    override = os.environ.get("KADRAJ_HOME")
    if override:
        root = Path(override)
    elif os.name == "nt":
        root = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "Kadraj"
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support" / "Kadraj"
    else:
        root = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "kadraj"
    root.mkdir(parents=True, exist_ok=True)
    return root


_REDACTIONS = (
    (re.compile(r"((?:username|password|token)=)[^&\s\"']+", re.I), r"\1***"),
    (re.compile(r"(/(?:live|movie|series|timeshift)/)[^/\s]+/[^/\s]+/", re.I), r"\1***/***/"),
    (re.compile(r"(https?://[^/\s]+/)[^/\s]+/[^/\s]+/(\d+)", re.I), r"\1***/***/\2"),
    (re.compile(r"(https?://)[^/@\s]+@", re.I), r"\1***@"),
)


def redact(text: str) -> str:
    """Kullanıcı adı ve şifre günlük dosyasına düşmesin diye adresleri maskeler."""
    for pattern, repl in _REDACTIONS:
        text = pattern.sub(repl, text)
    return text


def _loads(raw: bytes) -> Any:
    return orjson.loads(raw) if orjson else json.loads(raw)


def _dumps(obj: Any) -> bytes:
    if orjson:
        return orjson.dumps(obj)
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError, OverflowError):
        return default


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return default


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return ", ".join(_text(v) for v in value if v)
    return str(value).strip()


def _first_url(value: Any) -> str:
    """backdrop_path gibi alanlar bazen liste, bazen metin gelir."""
    if isinstance(value, (list, tuple)):
        for v in value:
            found = _first_url(v)
            if found:
                return found
        return ""
    s = _text(value)
    return s if s.lower().startswith(("http://", "https://")) else ""


_FOLD = str.maketrans({"ı": "i", "İ": "i", "I": "i", "ş": "s", "Ş": "s", "ğ": "g", "Ğ": "g",
                       "ü": "u", "Ü": "u", "ö": "o", "Ö": "o", "ç": "c", "Ç": "c"})


def fold(text: str) -> str:
    """Türkçe karakterlere ve aksanlara duyarsız arama anahtarı üretir."""
    text = text.translate(_FOLD).lower()
    if not text.isascii():
        text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return text


_RE_4K = re.compile(r"(?<![A-Z0-9])(4K|UHD|2160P?|3840P?)(?![A-Z0-9])", re.I)
_RE_FHD = re.compile(r"(?<![A-Z0-9])(FHD|1080[PI]?|FULL ?HD)(?![A-Z0-9])", re.I)
_RE_HD = re.compile(r"(?<![A-Z0-9])(HD|720P?)(?![A-Z0-9])", re.I)
_RE_HDR = re.compile(r"(?<![A-Z0-9])(HDR(10)?\+?|HLG|DOLBY ?VISION)(?![A-Z0-9])", re.I)
_RE_HEVC = re.compile(r"(?<![A-Z0-9])(HEVC|H\.?265|X265)(?![A-Z0-9])", re.I)
_RE_YEAR = re.compile(r"\s*[\(\[]((?:19|20)\d{2})[\)\]]")
_RE_SPORT = re.compile(r"spor|sport|futbol|football|soccer|lig|league|f1|formula|nba|uefa|racing", re.I)
_RE_NATIONAL = re.compile(r"ulusal|national|pop[uü]ler|popular|genel|general", re.I)
_RE_ADULT = re.compile(r"xxx|adult|\+ ?18|18 ?\+|yeti[sş]kin|erotic|erotik", re.I)
_RE_TAIL = re.compile(r"[\s\-|_\[(]*(?:4K|UHD|FHD|HD|HDR(?:10)?\+?|HEVC|H\.?265|X265|(?:720|1080|2160)P)[\])]?\s*$", re.I)
_RE_SEPARATOR = re.compile(r"^\W{2,}|^\W*$")


def quality_of(name: str) -> str:
    if _RE_4K.search(name):
        return "4K"
    if _RE_FHD.search(name):
        return "FHD"
    if _RE_HD.search(name):
        return "HD"
    return ""


class ApiError(Exception):
    """Kullanıcıya olduğu gibi gösterilebilen, kimlik bilgisi içermeyen hata."""


# --------------------------------------------------------------------------- #
#  Veri modelleri
# --------------------------------------------------------------------------- #

@dataclass(slots=True)
class MediaItem:
    kind: str
    id: str
    name: str
    category_id: str = ""
    category: str = ""
    logo: str = ""
    url: str = ""            # M3U: doğrudan adres
    ext: str = ""            # Xtream VOD: container_extension
    number: int = 0
    rating: float = 0.0
    added: int = 0
    year: str = ""
    plot: str = ""
    backdrop: str = ""
    epg_id: str = ""
    user_agent: str = ""
    referrer: str = ""
    parent: str = ""         # bölümün ait olduğu dizinin uid'si
    parent_name: str = ""
    season: int = 0
    episode: int = 0
    duration: int = 0
    key: str = ""            # arama anahtarı

    @property
    def uid(self) -> str:
        return f"{self.kind}:{self.id}"

    @property
    def quality(self) -> str:
        return quality_of(self.name)

    @property
    def is_hdr(self) -> bool:
        return bool(_RE_HDR.search(self.name))

    @property
    def is_hevc(self) -> bool:
        return bool(_RE_HEVC.search(self.name))

    @property
    def is_separator(self) -> bool:
        """'##### ULUSAL #####' gibi liste içi başlık satırları."""
        return bool(_RE_SEPARATOR.match(self.name))

    @property
    def is_adult(self) -> bool:
        return bool(_RE_ADULT.search(self.category) or _RE_ADULT.search(self.name))

    @property
    def display_name(self) -> str:
        """Kartlarda gösterilen ad: film/dizide yıl ve kalite ekleri ayıklanır (rozette zaten var)."""
        if self.kind == LIVE:
            return self.name
        name = _RE_YEAR.sub("", self.parent_name or self.name if self.kind == EPISODE else self.name).strip()
        while m := _RE_TAIL.search(name):
            name = name[:m.start()].strip()
        return name or self.name

    @property
    def episode_label(self) -> str:
        return f"{self.season}. Sezon {self.episode}. Bölüm" if self.kind == EPISODE else ""

    def finish(self) -> "MediaItem":
        if not self.year:
            m = _RE_YEAR.search(self.name)
            if m:
                self.year = m.group(1)
        self.key = fold(self.name)
        return self

    def to_dict(self) -> dict:
        defaults = _ITEM_DEFAULTS
        return {k: v for k in _ITEM_FIELDS if (v := getattr(self, k)) != defaults[k]}

    @classmethod
    def from_dict(cls, d: dict) -> "MediaItem":
        return cls(**{k: d.get(k, _ITEM_DEFAULTS[k]) for k in _ITEM_FIELDS})


_ITEM_FIELDS = tuple(f.name for f in fields(MediaItem))
_ITEM_DEFAULTS = {f.name: ("" if f.name in ("kind", "id", "name") else f.default) for f in fields(MediaItem)}


@dataclass(slots=True)
class Category:
    id: str
    name: str
    count: int = 0


@dataclass
class MediaDetails:
    plot: str = ""
    cast: str = ""
    director: str = ""
    genre: str = ""
    year: str = ""
    rating: float = 0.0
    duration: int = 0
    cover: str = ""
    backdrop: str = ""
    seasons: dict[int, list[MediaItem]] = field(default_factory=dict)


@dataclass(slots=True)
class Programme:
    title: str
    description: str
    start: int
    stop: int


@dataclass
class Account:
    name: str
    type: str                       # "xtream" | "m3u"
    server: str = ""
    username: str = ""
    password: str = ""
    source: str = ""                # M3U adresi veya dosya yolu
    user_agent: str = ""
    verify_tls: bool = True
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    @classmethod
    def from_dict(cls, d: dict) -> "Account":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in known})

    @property
    def fingerprint(self) -> str:
        """Bağlantı bilgisi değişince katalog önbelleğini geçersiz kılar."""
        raw = "|".join((self.type, self.server, self.username, self.password, self.source))
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


# --------------------------------------------------------------------------- #
#  Yerel JSON depolama
# --------------------------------------------------------------------------- #

class JsonFile:
    """Yarım kalan yazmada dosyayı bozmayan (geçici dosya + değiştir) küçük JSON deposu."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()

    def load(self, default: Any) -> Any:
        try:
            return _loads(self.path.read_bytes())
        except FileNotFoundError:
            return default
        except (ValueError, OSError) as exc:
            log.warning("%s okunamadı (%s); yedeklenip sıfırlanıyor", self.path.name, type(exc).__name__)
            try:
                os.replace(self.path, self.path.with_suffix(".bozuk"))
            except OSError:
                pass
            return default

    def save(self, obj: Any) -> None:
        raw = json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")
        with self._lock:
            tmp = self.path.with_suffix(".tmp")
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp.write_bytes(raw)
                os.replace(tmp, self.path)
            except OSError as exc:
                log.error("%s kaydedilemedi: %s", self.path.name, exc)


DEFAULT_SETTINGS: dict[str, Any] = {
    "buffer_secs": 30,          # cache-secs / demuxer-readahead-secs
    "cache_mb": 256,            # demuxer-max-bytes
    "prebuffer_secs": 0,        # kanal açılışında doldurulacak tampon
    "hwdec": "auto-safe",       # auto-safe | d3d11va | dxva2 | no
    "deinterlace": "auto",      # auto | yes | no
    "quality": "balanced",      # fast | balanced | high
    "user_agent": "",
    "live_format": "ts",        # ts | m3u8
    "network_timeout": 10,
    "reconnect": True,
    "reconnect_max": 12,
    "autoplay_next": True,
    "volume": 100,
    "muted": False,
    "aspect": "original",       # original | 16:9 | fill
    "active_account": "",
}


class Settings:
    def __init__(self, root: Optional[Path] = None):
        self._file = JsonFile((root or data_dir()) / "settings.json")
        stored = self._file.load({})
        self._data = dict(DEFAULT_SETTINGS)
        if isinstance(stored, dict):
            for k, v in stored.items():
                if k in DEFAULT_SETTINGS and isinstance(v, type(DEFAULT_SETTINGS[k])):
                    self._data[k] = v

    def __getitem__(self, key: str) -> Any:
        return self._data[key]

    def update(self, **values: Any) -> None:
        changed = {k: v for k, v in values.items() if k in DEFAULT_SETTINGS and self._data[k] != v}
        if changed:
            self._data.update(changed)
            self._file.save(self._data)

    def snapshot(self) -> dict[str, Any]:
        return dict(self._data)


class AccountStore:
    def __init__(self, root: Optional[Path] = None):
        self._file = JsonFile((root or data_dir()) / "accounts.json")
        raw = self._file.load([])
        self.accounts: list[Account] = []
        for entry in raw if isinstance(raw, list) else []:
            try:
                self.accounts.append(Account.from_dict(entry))
            except TypeError:
                log.warning("Geçersiz hesap kaydı atlandı")

    def get(self, account_id: str) -> Optional[Account]:
        return next((a for a in self.accounts if a.id == account_id), None)

    def upsert(self, account: Account) -> None:
        for i, existing in enumerate(self.accounts):
            if existing.id == account.id:
                self.accounts[i] = account
                break
        else:
            self.accounts.append(account)
        self._save()

    def remove(self, account_id: str) -> None:
        self.accounts = [a for a in self.accounts if a.id != account_id]
        self._save()
        for stale in (data_dir() / f"library_{account_id}.json", catalog_cache_path(account_id)):
            try:
                stale.unlink(missing_ok=True)
            except OSError:
                pass

    def _save(self) -> None:
        self._file.save([asdict(a) for a in self.accounts])


class Library:
    """Bir hesaba ait favoriler, izleme geçmişi ve kaldığı yer bilgisi."""

    HISTORY_LIMIT = 300

    def __init__(self, account_id: str, root: Optional[Path] = None):
        self._file = JsonFile((root or data_dir()) / f"library_{account_id}.json")
        raw = self._file.load({})
        raw = raw if isinstance(raw, dict) else {}
        self._favorites: dict[str, dict] = raw.get("favorites", {})
        self._history: dict[str, dict] = raw.get("history", {})

    def save(self) -> None:
        self._file.save({"favorites": self._favorites, "history": self._history})

    # -- Listem ------------------------------------------------------------- #
    def is_favorite(self, item: MediaItem) -> bool:
        return self._fav_uid(item) in self._favorites

    @staticmethod
    def _fav_uid(item: MediaItem) -> str:
        return item.parent if item.kind == EPISODE and item.parent else item.uid

    def toggle_favorite(self, item: MediaItem) -> bool:
        uid = self._fav_uid(item)
        if uid in self._favorites:
            del self._favorites[uid]
            added = False
        else:
            if item.kind == EPISODE:
                item = MediaItem(SERIES, uid.split(":", 1)[1], item.parent_name, logo=item.logo).finish()
            self._favorites[uid] = {"item": item.to_dict(), "ts": time.time()}
            added = True
        self.save()
        return added

    def favorites(self, kind: Optional[str] = None) -> list[MediaItem]:
        rows = sorted(self._favorites.values(), key=lambda r: r.get("ts", 0), reverse=True)
        items = [MediaItem.from_dict(r["item"]) for r in rows if r.get("item")]
        return [i for i in items if kind is None or i.kind == kind]

    # -- İzleme geçmişi ----------------------------------------------------- #
    def record_start(self, item: MediaItem) -> None:
        entry = self._history.setdefault(item.uid, {"pos": 0.0, "dur": 0.0, "count": 0})
        entry.update(item=item.to_dict(), ts=time.time(), count=entry.get("count", 0) + 1)
        if len(self._history) > self.HISTORY_LIMIT:
            for uid, _ in sorted(self._history.items(), key=lambda kv: kv[1].get("ts", 0))[:20]:
                del self._history[uid]
        self.save()

    def record_position(self, item: MediaItem, pos: float, dur: float, persist: bool = True) -> None:
        entry = self._history.get(item.uid)
        if entry is None or item.kind == LIVE or dur <= 0:
            return
        entry.update(pos=round(pos, 1), dur=round(dur, 1), ts=time.time())
        if persist:
            self.save()

    def resume_point(self, item: MediaItem) -> float:
        """Kaldığı saniye; başta (<15 sn) veya sonda (>%95) kalındıysa 0 döner."""
        e = self._history.get(item.uid)
        if not e or e.get("dur", 0) <= 0:
            return 0.0
        pos, dur = e.get("pos", 0.0), e["dur"]
        return pos if pos > 15 and pos / dur < 0.95 else 0.0

    def progress(self, item: MediaItem) -> float:
        e = self._history.get(item.uid)
        if not e or e.get("dur", 0) <= 0:
            return 0.0
        return max(0.0, min(1.0, e.get("pos", 0.0) / e["dur"]))

    def last_episode(self, series_uid: str) -> Optional[MediaItem]:
        best = None
        for e in self._history.values():
            if e.get("item", {}).get("parent") == series_uid and (best is None or e["ts"] > best["ts"]):
                best = e
        return MediaItem.from_dict(best["item"]) if best else None

    def recent(self, limit: int = 40) -> list[MediaItem]:
        rows = sorted(self._history.values(), key=lambda r: r.get("ts", 0), reverse=True)
        out: list[MediaItem] = []
        seen: set[str] = set()
        for r in rows:
            if not r.get("item"):
                continue
            item = MediaItem.from_dict(r["item"])
            group = item.parent or item.uid       # aynı dizinin yalnız son bölümü görünsün
            if group in seen:
                continue
            seen.add(group)
            out.append(item)
            if len(out) >= limit:
                break
        return out

    def most_watched(self, kind: str, limit: int) -> list[MediaItem]:
        rows = [r for r in self._history.values() if r.get("item", {}).get("kind") == kind]
        rows.sort(key=lambda r: r.get("count", 0), reverse=True)
        return [MediaItem.from_dict(r["item"]) for r in rows[:limit]]

    def clear_history(self) -> None:
        self._history.clear()
        self.save()


# --------------------------------------------------------------------------- #
#  Katalog
# --------------------------------------------------------------------------- #

@dataclass
class Catalog:
    items: dict[str, list[MediaItem]] = field(default_factory=lambda: {LIVE: [], MOVIE: [], SERIES: []})
    categories: dict[str, list[Category]] = field(default_factory=lambda: {LIVE: [], MOVIE: [], SERIES: []})
    episodes: dict[str, list[MediaItem]] = field(default_factory=dict)   # yalnızca M3U dizileri
    info: dict[str, Any] = field(default_factory=dict)
    fetched_at: float = 0.0

    def __post_init__(self) -> None:
        self._by_category: dict[tuple[str, str], list[MediaItem]] = {}
        self.home: dict[str, list[MediaItem]] = {}

    def build_home(self, library: Library) -> "Catalog":
        """Ana sayfa satırlarını hazırlar. Büyük listede yavaş olduğu için arka planda çağrılır."""
        self.home = {"popular": self.popular_channels(library), "uhd": self.uhd_channels(),
                     MOVIE: self.newest(MOVIE), SERIES: self.newest(SERIES), "featured": self.featured()}
        return self

    def index(self) -> "Catalog":
        """Kategori dizinini kurar ve boş kategorileri eler."""
        self._by_category = {}
        for kind, items in self.items.items():
            known = {c.id: c for c in self.categories[kind]}
            for c in self.categories[kind]:
                c.count = 0
            for it in items:
                cat = known.get(it.category_id)
                if cat is None:
                    cat = Category(it.category_id, it.category or "Diğer")
                    known[it.category_id] = cat
                    self.categories[kind].append(cat)
                it.category = cat.name
                cat.count += 1
                self._by_category.setdefault((kind, it.category_id), []).append(it)
            self.categories[kind] = [c for c in self.categories[kind] if c.count]
        return self

    def by_category(self, kind: str, category_id: Optional[str]) -> list[MediaItem]:
        if category_id is None:
            return self.items[kind]
        return self._by_category.get((kind, category_id), [])

    @property
    def total(self) -> int:
        return sum(len(v) for v in self.items.values())

    # -- Anlık arama -------------------------------------------------------- #
    def search(self, query: str, limit: int = 300) -> dict[str, list[MediaItem]]:
        tokens = fold(query).split()
        result: dict[str, list[MediaItem]] = {LIVE: [], MOVIE: [], SERIES: []}
        if not tokens:
            return result
        head, rest = tokens[0], tokens[1:]
        for kind, items in self.items.items():
            hits = [it for it in items if head in it.key]
            for t in rest:
                hits = [it for it in hits if t in it.key]
            joined = " ".join(tokens)
            hits.sort(key=lambda it: (not it.key.startswith(joined), f" {joined}" not in it.key, len(it.key)))
            result[kind] = hits[:limit]
        return result

    # -- Ana sayfa satırları ------------------------------------------------ #
    def popular_channels(self, library: Library, limit: int = 40) -> list[MediaItem]:
        """Sağlayıcılar izlenme verisi vermez: önce sizin en çok açtıklarınız, sonra ulusal kanallar."""
        live = [i for i in self.items[LIVE] if not i.is_separator and not i.is_adult]
        current = {i.uid: i for i in live}
        mine = [current[i.uid] for i in library.most_watched(LIVE, 12) if i.uid in current]
        national = [i for i in live if _RE_NATIONAL.search(i.category)]
        return _unique(mine, national, live, limit=limit)

    def uhd_channels(self, limit: int = 40) -> list[MediaItem]:
        live = [i for i in self.items[LIVE] if not i.is_separator and not i.is_adult]
        uhd = [i for i in live if i.quality == "4K" or _RE_4K.search(i.category)]
        uhd.sort(key=lambda i: not (_RE_SPORT.search(i.category) or _RE_SPORT.search(i.name)))
        sport = [i for i in live if _RE_SPORT.search(i.category)] if len(uhd) < 12 else []
        return _unique(uhd, sport, limit=limit)

    def newest(self, kind: str, limit: int = 60) -> list[MediaItem]:
        pool = [i for i in self.items[kind] if not i.is_adult and not i.is_separator]
        if any(i.added for i in pool):
            pool = sorted(pool, key=lambda i: i.added, reverse=True)
        return pool[:limit]

    def featured(self, limit: int = 6) -> list[MediaItem]:
        """Hero alanında dönen içerikler: yeni ve puanı yüksek film/dizi + 4K kanal."""
        def best(kind: str, n: int) -> list[MediaItem]:
            pool = [i for i in self.newest(kind, 80) if i.logo]
            return sorted(pool, key=lambda i: i.rating, reverse=True)[:n]

        groups = [best(MOVIE, 3), self.uhd_channels(2), best(SERIES, 2)]
        out: list[MediaItem] = []
        while any(groups) and len(out) < limit:
            for g in groups:
                if g:
                    out.append(g.pop(0))
        return out[:limit] or [i for i in self.items[LIVE] if not i.is_separator][:1]

    # -- Disk önbelleği ----------------------------------------------------- #
    def save_cache(self, account: Account) -> None:
        payload = {
            "v": 1, "fp": account.fingerprint, "ts": self.fetched_at, "info": self.info,
            "categories": {k: [[c.id, c.name] for c in v] for k, v in self.categories.items()},
            "items": {k: [i.to_dict() for i in v] for k, v in self.items.items()},
            "episodes": {k: [i.to_dict() for i in v] for k, v in self.episodes.items()},
        }
        path = catalog_cache_path(account.id)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        try:
            tmp.write_bytes(_dumps(payload))
            os.replace(tmp, path)
        except OSError as exc:
            log.warning("Katalog önbelleği yazılamadı: %s", exc)

    @classmethod
    def load_cache(cls, account: Account) -> Optional["Catalog"]:
        try:
            d = _loads(catalog_cache_path(account.id).read_bytes())
            if d.get("v") != 1 or d.get("fp") != account.fingerprint:
                return None
            cat = cls(
                items={k: [MediaItem.from_dict(i) for i in d["items"][k]] for k in (LIVE, MOVIE, SERIES)},
                categories={k: [Category(*c) for c in d["categories"][k]] for k in (LIVE, MOVIE, SERIES)},
                episodes={k: [MediaItem.from_dict(i) for i in v] for k, v in d.get("episodes", {}).items()},
                info=d.get("info", {}), fetched_at=d.get("ts", 0.0))
            return cat.index()
        except FileNotFoundError:
            return None
        except (ValueError, KeyError, TypeError, OSError) as exc:
            log.warning("Katalog önbelleği okunamadı: %s", type(exc).__name__)
            return None


def catalog_cache_path(account_id: str) -> Path:
    return data_dir() / "cache" / f"catalog_{account_id}.json"


def _unique(*groups: Iterable[MediaItem], limit: int) -> list[MediaItem]:
    seen: set[str] = set()
    out: list[MediaItem] = []
    for group in groups:
        for it in group:
            if it.uid not in seen:
                seen.add(it.uid)
                out.append(it)
                if len(out) >= limit:
                    return out
    return out


# --------------------------------------------------------------------------- #
#  HTTP
# --------------------------------------------------------------------------- #

ProgressFn = Callable[[str], None]


def _noop(_: str) -> None:
    return None


class HttpClient:
    """requests hatalarını, adres/şifre sızdırmayan Türkçe iletilere çevirir."""

    def __init__(self, user_agent: str, verify_tls: bool = True):
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": user_agent or DEFAULT_USER_AGENT, "Accept": "*/*"})
        self.session.verify = verify_tls
        if not verify_tls:
            requests.packages.urllib3.disable_warnings()  # type: ignore[attr-defined]

    def get(self, url: str, params: Optional[dict] = None, read_timeout: float = 90) -> bytes:
        try:
            resp = self.session.get(url, params=params, timeout=(10, read_timeout))
        except requests.exceptions.SSLError:
            raise ApiError("Güvenli bağlantı doğrulanamadı. Sunucunun sertifikası geçersiz; güveniyorsanız "
                           "hesap ayarından sertifika doğrulamasını kapatabilirsiniz.") from None
        except requests.exceptions.ConnectTimeout:
            raise ApiError("Sunucu yanıt vermiyor (bağlantı zaman aşımı).") from None
        except requests.exceptions.Timeout:
            raise ApiError("Sunucu çok yavaş yanıt veriyor (okuma zaman aşımı).") from None
        except (requests.exceptions.MissingSchema, requests.exceptions.InvalidSchema,
                requests.exceptions.InvalidURL):
            raise ApiError("Adres geçersiz. http:// veya https:// ile başlayan tam adresi girin.") from None
        except requests.exceptions.RequestException:
            raise ApiError("Sunucuya bağlanılamadı. Adresi, portu ve internet bağlantınızı kontrol edin.") from None
        if resp.status_code in (401, 403):
            raise ApiError(f"Sunucu erişimi reddetti (HTTP {resp.status_code}). Kullanıcı adı, şifre veya "
                           "User-Agent hatalı olabilir.")
        if resp.status_code == 404:
            raise ApiError("Adres bulunamadı (HTTP 404). Sunucu adresini kontrol edin.")
        if resp.status_code >= 400:
            raise ApiError(f"Sunucu hata döndürdü (HTTP {resp.status_code}).")
        return resp.content


# --------------------------------------------------------------------------- #
#  Sağlayıcılar
# --------------------------------------------------------------------------- #

class Provider(ABC):
    """Xtream ve M3U kaynaklarının arayüze sunduğu ortak sözleşme."""

    def __init__(self, account: Account, settings: Settings):
        self.account = account
        self.settings = settings
        self.catalog = Catalog()

    @abstractmethod
    def load_catalog(self, progress: ProgressFn = _noop) -> Catalog:
        """Kataloğu kaynaktan indirir, self.catalog'a yerleştirir ve diske yazar."""

    def stream_urls(self, item: MediaItem) -> list[str]:
        """İlk adres asıl yayın, sonrakiler yeniden bağlanmada denenecek yedekler."""
        return [item.url]

    def details(self, item: MediaItem) -> MediaDetails:
        return MediaDetails(plot=item.plot, year=item.year, rating=item.rating, cover=item.logo,
                            backdrop=item.backdrop, duration=item.duration)

    def short_epg(self, item: MediaItem) -> list[Programme]:
        return []

    @property
    def user_agent(self) -> str:
        return self.account.user_agent or self.settings["user_agent"] or DEFAULT_USER_AGENT


def normalize_server(url: str) -> str:
    """'host:8080', '.../player_api.php?...' gibi girdileri temel sunucu adresine indirger."""
    url = url.strip()
    if not url:
        return ""
    if "://" not in url:
        url = "http://" + url
    parts = urlsplit(url)
    path = re.sub(r"/(player_api\.php|get\.php|xmltv\.php|panel_api\.php|c)/?$", "", parts.path).rstrip("/")
    return f"{parts.scheme}://{parts.netloc}{path}"


def xtream_from_m3u_url(url: str) -> Optional[tuple[str, str, str]]:
    """get.php?username=..&password=.. adresinden (sunucu, kullanıcı, şifre) çıkarır."""
    parts = urlsplit(url.strip())
    if not parts.path.endswith("/get.php"):
        return None
    q = parse_qs(parts.query)
    user, pwd = q.get("username", [""])[0], q.get("password", [""])[0]
    return (normalize_server(url.split("?", 1)[0]), user, pwd) if user and pwd else None


class XtreamProvider(Provider):
    def __init__(self, account: Account, settings: Settings):
        super().__init__(account, settings)
        self.base = normalize_server(account.server)
        self.http = HttpClient(self.user_agent, account.verify_tls)

    # -- API ---------------------------------------------------------------- #
    def _call(self, action: Optional[str] = None, read_timeout: float = 90, **params: Any) -> Any:
        query = {"username": self.account.username, "password": self.account.password}
        if action:
            query["action"] = action
        query.update(params)
        raw = self.http.get(f"{self.base}/player_api.php", params=query, read_timeout=read_timeout)
        if not raw.strip():
            return []
        try:
            return _loads(raw)
        except ValueError:
            raise ApiError("Sunucu Xtream Codes yanıtı vermedi. Adresin doğru panel adresi olduğundan "
                           "emin olun.") from None

    def authenticate(self) -> dict[str, Any]:
        data = self._call(read_timeout=25)
        user = data.get("user_info") if isinstance(data, dict) else None
        if not isinstance(user, dict):
            raise ApiError("Sunucu hesap bilgisi döndürmedi. Adresi ve bilgilerinizi kontrol edin.")
        if _int(user.get("auth"), 1) == 0:
            raise ApiError("Kullanıcı adı veya şifre hatalı.")
        status = _text(user.get("status")) or "Active"
        if status.lower() in ("banned", "disabled", "expired"):
            names = {"banned": "engellenmiş", "disabled": "devre dışı", "expired": "süresi dolmuş"}
            raise ApiError(f"Bu hesap {names[status.lower()]}.")
        return {
            "status": status,
            "expires": _int(user.get("exp_date")),
            "max_connections": _int(user.get("max_connections")),
            "formats": [str(f) for f in user.get("allowed_output_formats") or []],
        }

    def load_catalog(self, progress: ProgressFn = _noop) -> Catalog:
        progress("Hesap doğrulanıyor…")
        info = self.authenticate()
        actions = {
            (LIVE, "cat"): "get_live_categories", (LIVE, "str"): "get_live_streams",
            (MOVIE, "cat"): "get_vod_categories", (MOVIE, "str"): "get_vod_streams",
            (SERIES, "cat"): "get_series_categories", (SERIES, "str"): "get_series",
        }
        progress("Kanallar, filmler ve diziler indiriliyor…")
        raw: dict[tuple[str, str], list] = {}
        errors: list[ApiError] = []
        with ThreadPoolExecutor(max_workers=3, thread_name_prefix="xtream") as pool:
            futures = {key: pool.submit(self._call, action) for key, action in actions.items()}
            for key, fut in futures.items():
                try:
                    raw[key] = _as_list(fut.result())
                except ApiError as exc:      # örn. yalnızca canlı yayın sunan paneller
                    log.warning("%s alınamadı: %s", actions[key], exc)
                    errors.append(exc)
                    raw[key] = []
        if errors and not any(raw[(k, "str")] for k in (LIVE, MOVIE, SERIES)):
            raise errors[0]

        progress("Liste hazırlanıyor…")
        catalog = Catalog(info=info, fetched_at=time.time())
        for kind in (LIVE, MOVIE, SERIES):
            catalog.categories[kind] = [
                Category(_text(c.get("category_id")), _text(c.get("category_name")) or "Diğer")
                for c in raw[(kind, "cat")] if isinstance(c, dict)]
        catalog.items[LIVE] = [self._live(s) for s in raw[(LIVE, "str")] if _valid(s, "stream_id")]
        catalog.items[MOVIE] = [self._movie(s) for s in raw[(MOVIE, "str")] if _valid(s, "stream_id")]
        catalog.items[SERIES] = [self._series(s) for s in raw[(SERIES, "str")] if _valid(s, "series_id")]
        self.catalog = catalog.index()
        self.catalog.save_cache(self.account)
        return self.catalog

    @staticmethod
    def _live(s: dict) -> MediaItem:
        return MediaItem(LIVE, _text(s["stream_id"]), _text(s.get("name")) or "Adsız kanal",
                         category_id=_text(s.get("category_id")), logo=_first_url(s.get("stream_icon")),
                         number=_int(s.get("num")), added=_int(s.get("added")),
                         epg_id=_text(s.get("epg_channel_id"))).finish()

    @staticmethod
    def _movie(s: dict) -> MediaItem:
        return MediaItem(MOVIE, _text(s["stream_id"]), _text(s.get("name")) or "Adsız film",
                         category_id=_text(s.get("category_id")), logo=_first_url(s.get("stream_icon")),
                         ext=_text(s.get("container_extension")) or "mp4", rating=_float(s.get("rating")),
                         added=_int(s.get("added")), year=_text(s.get("year"))[:4],
                         plot=_text(s.get("plot"))).finish()

    @staticmethod
    def _series(s: dict) -> MediaItem:
        year = _text(s.get("releaseDate") or s.get("release_date") or s.get("year"))[:4]
        return MediaItem(SERIES, _text(s["series_id"]), _text(s.get("name")) or "Adsız dizi",
                         category_id=_text(s.get("category_id")), logo=_first_url(s.get("cover")),
                         rating=_float(s.get("rating")), added=_int(s.get("last_modified")), year=year,
                         plot=_text(s.get("plot")), backdrop=_first_url(s.get("backdrop_path"))).finish()

    # -- Yayın adresleri ---------------------------------------------------- #
    def stream_urls(self, item: MediaItem) -> list[str]:
        cred = f"{quote(self.account.username, safe='')}/{quote(self.account.password, safe='')}"
        if item.kind == LIVE:
            order = ["ts", "m3u8"] if self.settings["live_format"] == "ts" else ["m3u8", "ts"]
            allowed = self.catalog.info.get("formats") or order
            exts = [e for e in order if e in allowed] or order
            return [f"{self.base}/live/{cred}/{item.id}.{e}" for e in exts]
        folder = "series" if item.kind == EPISODE else "movie"
        return [f"{self.base}/{folder}/{cred}/{item.id}.{item.ext or 'mp4'}"]

    # -- Ayrıntılar --------------------------------------------------------- #
    def details(self, item: MediaItem) -> MediaDetails:
        if item.kind == MOVIE:
            data = self._call("get_vod_info", read_timeout=25, vod_id=item.id)
            info = data.get("info") if isinstance(data, dict) else None
            return self._parse_info(item, info if isinstance(info, dict) else {})
        if item.kind == SERIES:
            data = self._call("get_series_info", read_timeout=40, series_id=item.id)
            data = data if isinstance(data, dict) else {}
            info = data.get("info")
            det = self._parse_info(item, info if isinstance(info, dict) else {})
            det.seasons = self._parse_episodes(item, data.get("episodes"), det)
            return det
        return super().details(item)

    @staticmethod
    def _parse_info(item: MediaItem, info: dict) -> MediaDetails:
        released = _text(info.get("releasedate") or info.get("releaseDate") or info.get("release_date"))
        return MediaDetails(
            plot=_text(info.get("plot") or info.get("description")) or item.plot,
            cast=_text(info.get("cast") or info.get("actors")),
            director=_text(info.get("director")), genre=_text(info.get("genre")),
            year=released[:4] or item.year, rating=_float(info.get("rating")) or item.rating,
            duration=_int(info.get("duration_secs")),
            cover=_first_url(info.get("movie_image") or info.get("cover_big") or info.get("cover")) or item.logo,
            backdrop=_first_url(info.get("backdrop_path")) or item.backdrop)

    @staticmethod
    def _parse_episodes(item: MediaItem, raw: Any, det: MediaDetails) -> dict[int, list[MediaItem]]:
        # Paneller bölümleri {"1": [...]}, [[...], [...]] veya düz liste olarak döndürebiliyor.
        flat: list[tuple[int, dict]] = []
        groups = raw.items() if isinstance(raw, dict) else enumerate(raw or [], start=1)
        for season, eps in groups:
            if isinstance(eps, dict) and "id" in eps:
                flat.append((_int(eps.get("season"), 1), eps))
                continue
            for ep in _as_list(eps):
                if isinstance(ep, dict) and ep.get("id"):
                    flat.append((_int(ep.get("season"), _int(season, 1)), ep))
        seasons: dict[int, list[MediaItem]] = {}
        for season, ep in flat:
            info = ep.get("info") if isinstance(ep.get("info"), dict) else {}
            num = _int(ep.get("episode_num"), len(seasons.get(season, [])) + 1)
            seasons.setdefault(season, []).append(MediaItem(
                EPISODE, _text(ep["id"]), _text(ep.get("title")) or f"{num}. Bölüm",
                category_id=item.category_id, category=item.category,
                logo=_first_url(info.get("movie_image")) or item.logo,
                ext=_text(ep.get("container_extension")) or "mp4", rating=_float(info.get("rating")),
                plot=_text(info.get("plot") or info.get("overview")), backdrop=det.backdrop,
                duration=_int(info.get("duration_secs")), parent=item.uid, parent_name=item.name,
                season=season, episode=num).finish())
        for eps in seasons.values():
            eps.sort(key=lambda e: e.episode)
        return dict(sorted(seasons.items()))

    def short_epg(self, item: MediaItem) -> list[Programme]:
        data = self._call("get_short_epg", read_timeout=12, stream_id=item.id, limit=6)
        rows = data.get("epg_listings") if isinstance(data, dict) else None
        out = []
        for r in _as_list(rows):
            if isinstance(r, dict):
                start, stop = _int(r.get("start_timestamp")), _int(r.get("stop_timestamp"))
                title = _b64(r.get("title"))
                if title and stop > start:
                    out.append(Programme(title, _b64(r.get("description")), start, stop))
        return sorted(out, key=lambda p: p.start)


def _as_list(value: Any) -> list:
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        return list(value.values())
    return []


def _valid(row: Any, id_key: str) -> bool:
    return isinstance(row, dict) and bool(_text(row.get(id_key)))


def _b64(value: Any) -> str:
    s = _text(value)
    try:
        return base64.b64decode(s, validate=True).decode("utf-8").strip()
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return s


# -- M3U -------------------------------------------------------------------- #

_RE_ATTR = re.compile(r'\s*([A-Za-z0-9_-]+)\s*=\s*"([^"]*)"')
_RE_EPISODE = re.compile(r"^(?P<show>.*?)[\s._\-|:]*\bS(?P<s>\d{1,2})[\s._-]*E(?P<e>\d{1,4})\b[\s._\-|:]*(?P<t>.*)$", re.I)
_VOD_EXT = {"mp4", "mkv", "avi", "mov", "wmv", "flv", "webm", "mpg", "mpeg", "m4v"}


def parse_m3u(text: str) -> Catalog:
    """M3U metnini canlı / film / dizi olarak ayrıştırır."""
    head = text[:4096]
    if "<html" in head.lower() or "<!doctype" in head.lower():
        raise ApiError("Adres bir M3U listesi yerine web sayfası döndürdü.")
    catalog = Catalog(fetched_at=time.time())
    cat_ids: dict[str, dict[str, str]] = {LIVE: {}, MOVIE: {}, SERIES: {}}
    shows: dict[str, MediaItem] = {}

    meta: Optional[tuple[dict[str, str], str]] = None
    group = ua = ref = ""
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("#EXTINF"):
            attrs: dict[str, str] = {}
            pos = re.match(r"#EXTINF:\s*-?[\d.]*", line).end()     # type: ignore[union-attr]
            while m := _RE_ATTR.match(line, pos):
                attrs[m.group(1).lower()] = m.group(2).strip()
                pos = m.end()
            comma = line.find(",", pos)
            meta = (attrs, line[comma + 1:].strip() if comma >= 0 else "")
            group = ua = ref = ""
            continue
        if line.startswith("#EXTGRP:"):
            group = line[8:].strip()
            continue
        if line.startswith("#EXTVLCOPT:"):
            key, _, val = line[11:].partition("=")
            if key.strip().lower() == "http-user-agent":
                ua = val.strip()
            elif key.strip().lower() in ("http-referrer", "http-referer"):
                ref = val.strip()
            continue
        if line.startswith("#"):
            continue

        url, _, tail = line.partition("|")               # url|User-Agent=..&Referer=..
        for pair in tail.split("&") if tail else ():
            k, _, v = pair.partition("=")
            if k.strip().lower() == "user-agent":
                ua = unquote(v)
            elif k.strip().lower() in ("referer", "referrer"):
                ref = unquote(v)
        attrs, name = meta or ({}, "")
        meta = None
        name = name or attrs.get("tvg-name") or unquote(url.rsplit("/", 1)[-1]) or "Adsız"
        group_name = attrs.get("group-title") or group or "Diğer"
        path = urlsplit(url).path.lower()
        ext = path.rsplit(".", 1)[-1] if "." in path.rsplit("/", 1)[-1] else ""
        uid = hashlib.sha1(url.encode("utf-8", "replace")).hexdigest()[:16]

        ep = _RE_EPISODE.match(name) if ("/series/" in path or ext in _VOD_EXT) else None
        kind = SERIES if ep and ep.group("show").strip() else (
            MOVIE if "/movie/" in path or "/series/" in path or ext in _VOD_EXT else LIVE)
        cid = cat_ids[kind].get(group_name)
        if cid is None:
            cid = cat_ids[kind][group_name] = str(len(cat_ids[kind]) + 1)
            catalog.categories[kind].append(Category(cid, group_name))
        base = dict(category_id=cid, category=group_name, logo=_first_url(attrs.get("tvg-logo")),
                    url=url, ext=ext, user_agent=ua, referrer=ref)
        if kind == SERIES and ep:
            show_name = ep.group("show").strip()
            show = shows.get(f"{cid}|{fold(show_name)}")
            if show is None:
                sid = hashlib.sha1(f"{group_name}|{fold(show_name)}".encode()).hexdigest()[:16]
                show = MediaItem(SERIES, sid, show_name, category_id=cid, category=group_name,
                                 logo=base["logo"], added=len(shows)).finish()
                shows[f"{cid}|{fold(show_name)}"] = show
                catalog.items[SERIES].append(show)
                catalog.episodes[show.uid] = []
            s, e = int(ep.group("s")), int(ep.group("e"))
            catalog.episodes[show.uid].append(MediaItem(
                EPISODE, uid, ep.group("t").strip() or f"{e}. Bölüm", parent=show.uid,
                parent_name=show_name, season=s, episode=e, **base).finish())
        else:
            catalog.items[kind].append(MediaItem(
                kind, uid, name, number=_int(attrs.get("tvg-chno")) or len(catalog.items[kind]) + 1,
                epg_id=attrs.get("tvg-id", ""), **base).finish())
    return catalog.index()


class M3UProvider(Provider):
    @property
    def is_remote(self) -> bool:
        return self.account.source.lower().startswith(("http://", "https://"))

    def load_catalog(self, progress: ProgressFn = _noop) -> Catalog:
        src = self.account.source.strip().strip('"')
        if self.is_remote:
            progress("Liste indiriliyor…")
            raw = HttpClient(self.user_agent, self.account.verify_tls).get(src, read_timeout=120)
        else:
            progress("Liste dosyası okunuyor…")
            try:
                raw = Path(src).expanduser().read_bytes()
            except FileNotFoundError:
                raise ApiError("Liste dosyası bulunamadı. Taşınmış veya silinmiş olabilir.") from None
            except OSError:
                raise ApiError("Liste dosyası açılamadı.") from None
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1254", "replace")       # eski Türkçe listeler
        progress("Liste ayrıştırılıyor…")
        if "#EXT-X-TARGETDURATION" in text[:4096] or "#EXT-X-STREAM-INF" in text[:4096]:
            item = MediaItem(LIVE, hashlib.sha1(src.encode()).hexdigest()[:16], self.account.name,
                             category_id="1", category="Yayın", url=src, number=1).finish()
            catalog = Catalog(fetched_at=time.time())    # liste değil, tek bir HLS yayını
            catalog.items[LIVE].append(item)
            catalog.index()
        else:
            catalog = parse_m3u(text)
        if not catalog.total:
            raise ApiError("Listede oynatılabilir yayın bulunamadı.")
        self.catalog = catalog
        catalog.save_cache(self.account)
        return catalog

    def details(self, item: MediaItem) -> MediaDetails:
        det = super().details(item)
        if item.kind == SERIES:
            for ep in self.catalog.episodes.get(item.uid, []):
                det.seasons.setdefault(ep.season, []).append(ep)
            for eps in det.seasons.values():
                eps.sort(key=lambda e: e.episode)
            det.seasons = dict(sorted(det.seasons.items()))
        return det


def make_provider(account: Account, settings: Settings) -> Provider:
    return (XtreamProvider if account.type == "xtream" else M3UProvider)(account, settings)
