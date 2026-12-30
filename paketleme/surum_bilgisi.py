"""PyInstaller için Windows sürüm bilgisi üretir. Sürüm numarası api_client.py içindedir."""
import re
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
version = re.search(r'^APP_VERSION = "([\d.]+)"', (root / "api_client.py").read_text(encoding="utf-8"), re.M).group(1)
nums = tuple(int(x) for x in version.split(".")) + (0,)
if len(sys.argv) > 1:
    Path(sys.argv[1]).write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={nums}, prodvers={nums}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[StringFileInfo([StringTable('041F04B0', [
          StringStruct('FileDescription', 'KADRAJ'), StringStruct('ProductName', 'KADRAJ'),
          StringStruct('FileVersion', '{version}'), StringStruct('ProductVersion', '{version}'),
          StringStruct('OriginalFilename', 'KADRAJ.exe')])]),
        VarFileInfo([VarStruct('Translation', [0x041F, 1200])])])
""", encoding="utf-8")
print(version)
