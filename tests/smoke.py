"""Uçtan uca deneme: gerçek pencere + gerçek libmpv + yerel yayın sunucusu.

Çalıştırma:  python tests/smoke.py [ekran görüntüsü klasörü]
Sunucu canlı yayını dosya bitince kapatır; böylece yeniden bağlanma da sınanır.
"""
import http.server
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SHOTS = Path(sys.argv[1]) if len(sys.argv) > 1 else None
os.environ["KADRAJ_HOME"] = tempfile.mkdtemp(prefix="kadraj Öğle Işık ")      # boşluklu ve Türkçe yol
sys.path.insert(0, str(HERE.parent))
sys.stdout.reconfigure(encoding="utf-8")


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a):
        super().__init__(*a, directory=str(HERE / "ornek"))

    def log_message(self, *a):
        pass


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{server.server_address[1]}"

from PyQt6.QtCore import QEventLoop, Qt                                          # noqa: E402
from PyQt6.QtTest import QTest                                                   # noqa: E402
from PyQt6.QtWidgets import QApplication                                         # noqa: E402

import main as M                                                                 # noqa: E402

playlist = Path(os.environ["KADRAJ_HOME"]) / "liste.m3u"
playlist.write_text(f"""#EXTM3U
#EXTINF:-1 group-title="Ulusal",Deneme TV
{base}/canli.ts
#EXTINF:-1 group-title="Spor",Deneme Spor 4K HDR
{base}/4k-hevc-hdr.ts
#EXTINF:-1 group-title="Filmler",Deneme Film (2026)
{base}/film.mp4
""", encoding="utf-8")

M.setup_logging()
app = QApplication(["kadraj"])
M.apply_theme(app, M.data_dir() / "cache" / "ui")
M.install_crash_guard()
problems: list[str] = []


def wait(seconds: float) -> None:
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 10)
        time.sleep(0.003)


def check(name: str, cond, timeout: float = 60) -> bool:
    end = time.time() + timeout
    ok = bool(cond())
    while not ok and time.time() < end:
        wait(0.05)
        ok = bool(cond())
    print(("TAMAM  " if ok else "HATA   ") + name, flush=True)
    if not ok:
        problems.append(name)
    return ok


def shot(name: str) -> None:
    if SHOTS:
        SHOTS.mkdir(parents=True, exist_ok=True)
        app.primaryScreen().grabWindow(0).save(str(SHOTS / f"{name}.png"))


M.AccountStore().upsert(M.Account(name="Deneme", type="m3u", source=str(playlist)))
win = M.MainWindow()
win.show()
pl = win.player
states: list[str] = []
notes: list[str] = []
pl.engine.stateChanged.connect(states.append)
pl.engine.notify.connect(lambda _, t: notes.append(t))

check("liste yüklendi", lambda: win.catalog.total == 3)
check("libmpv hazır", lambda: pl.engine._mpv is not None and pl.engine_error is None and pl.engine._get("mpv-version"))
print("       ", pl.engine_error or pl.engine._get("mpv-version"))
wait(1.5)
shot("1-ana-sayfa")

live = {i.name: i for i in win.catalog.items["live"]}
win.play(live["Deneme TV"])
check("canlı yayın oynuyor", lambda: pl.state == "playing")
check("vo=gpu etkin", lambda: pl.engine._get("current-vo") == "gpu")
check("1. yayın bilgisi", lambda: (pl.engine._info.codec, pl.engine._info.height) == ("h264", 360))
wait(1)
pl.osd.poke()
wait(0.5)
shot("2-oynatici")
QTest.keyClick(win, Qt.Key.Key_F11)
check("tam ekran", lambda: win.isFullScreen(), 10)
wait(1)
QTest.keyClick(pl, Qt.Key.Key_Escape)
check("tam ekrandan çıkış", lambda: not win.isFullScreen(), 10)
check("kopunca yeniden bağlanıyor", lambda: any("yeniden bağlandı" in n for n in notes))

win.play(live["Deneme Spor 4K HDR"])
check("4K HEVC HDR10 60 fps tanındı", lambda: pl.engine._info.badges() == ["4K", "HDR10", "60 FPS", "HEVC"])
print("        çözücü:", pl.engine._info.hwdec or "işlemci")
pl.osd.poke()
wait(0.5)
shot("3-4k-hdr")

film = win.catalog.items["movie"][0]
win.play(film)
check("film oynuyor", lambda: pl.state == "playing" and pl.item is film and pl._dur > 50)
pl.engine.seek_to(30)
check("sarma", lambda: pl._pos >= 29, 20)
wait(1)
pl.leave()
wait(0.5)
check("kaldığı yer kaydedildi", lambda: win.library.resume_point(film) >= 29, 5)
shot("4-geri")

win.close()
check("temiz kapanış", lambda: not pl.engine._thread.is_alive(), 5)
text = (M.data_dir() / "kadraj.log").read_text(encoding="utf-8")
check("yakalanmayan hata yok", lambda: "CRITICAL" not in text, 0)
print("durumlar:", states)
if problems:
    print("\n".join(text.splitlines()[-60:]))
    sys.exit("Başarısız: " + ", ".join(problems))
