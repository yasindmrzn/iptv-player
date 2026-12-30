"""Windows olmadan kurulum klasörü hazırlar: Python + paketler + libmpv, yalnızca gereken dosyalar.

Kullanım:  python paketleme/tasinabilir.py <hedef klasör> <indirilenler klasörü>
İndirilenler klasöründe şunlar bulunmalı:
  py.tgz         python-build-standalone, x86_64-pc-windows-msvc install_only_stripped (Python 3.12)
  whl/*.whl      PyQt6, PyQt6-Qt6, PyQt6-sip, python-mpv, requests ve bağımlılıkları, orjson (win_amd64)
  libmpv-2.dll   shinchiro/mpv-winbuild-cmake
  vulkan-1.dll   KhronosGroup/Vulkan-Loader
  KADRAJ.exe     x86_64-w64-mingw32-windres baslatici.rc -O coff -o r.res
                 x86_64-w64-mingw32-gcc -municode -mwindows -O2 -s -static baslatici.c r.res -o KADRAJ.exe
Ardından:  ISCC /DSurum=1.0.0 /DKaynak=<hedef klasör> paketleme\\kadraj.iss
"""
import sys, tarfile, zipfile, shutil
from pathlib import Path
W, REPO = Path(sys.argv[2]), Path(__file__).resolve().parent.parent; OUT = Path(sys.argv[1]); SYS = OUT / "sistem"; PY = SYS / "python"; SP = PY / "Lib" / "site-packages"
assert not OUT.exists(), "hedef zaten var"
SP.mkdir(parents=True)
SKIP = ("Scripts/", "include/", "libs/", "tcl/", "Lib/site-packages/", "Lib/test/", "Lib/idlelib/", "Lib/tkinter/", "Lib/turtledemo/",
        "Lib/ensurepip/", "Lib/lib2to3/", "Lib/pydoc_data/", "Lib/venv/", "DLLs/tcl", "DLLs/tk", "DLLs/_tkinter", "DLLs/_test")
with tarfile.open(W / "py.tgz") as t:
    for m in t.getmembers():
        rel = m.name.removeprefix("python/")
        if m.isfile() and not rel.startswith(SKIP) and "__pycache__" not in rel:
            dst = PY / rel; dst.parent.mkdir(parents=True, exist_ok=True); dst.write_bytes(t.extractfile(m).read())
BIN = {"Qt6Core.dll", "Qt6Gui.dll", "Qt6Widgets.dll", "Qt6Svg.dll", "d3dcompiler_47.dll"}
PYD = {"QtCore.pyd", "QtGui.pyd", "QtWidgets.pyd", "QtSvg.pyd"}
def want(n):
    if not n.startswith("PyQt6/"): return True
    p = n.split("/"); f = p[-1]
    if len(p) == 2: return f in PYD or f == "__init__.py" or f.startswith("sip.")
    if n.startswith("PyQt6/Qt6/bin/"): return f in BIN or f.startswith(("msvcp140", "vcruntime140"))
    if n.startswith("PyQt6/Qt6/plugins/"):
        return p[3] in ("platforms", "styles", "imageformats", "iconengines") and f not in ("qpdf.dll", "qdirect2d.dll", "qminimal.dll", "qoffscreen.dll")
    return "LICENSE" in f.upper()
for w in sorted((W / "whl").glob("*.whl")):
    with zipfile.ZipFile(w) as z:
        for n in z.namelist():
            if not n.endswith("/") and want(n): z.extract(n, SP)
app = SYS / "uygulama"; app.mkdir()
for f in (REPO / n for n in ("main.py", "ui_styles.py", "api_client.py", "player_engine.py")): shutil.copy(f, app)
for n in ("libmpv-2.dll", "vulkan-1.dll"):
    shutil.copy(W / n, app)
shutil.copy(W / "KADRAJ.exe", OUT)
print(sum(f.stat().st_size for f in OUT.rglob("*") if f.is_file()) // 2**20, "MB", sum(1 for _ in OUT.rglob("*")), "dosya")
