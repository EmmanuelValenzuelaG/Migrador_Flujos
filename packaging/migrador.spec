"""Receta PyInstaller para Windows y macOS."""
from pathlib import Path
import sys

from PyInstaller.utils.hooks import collect_data_files

root = Path(SPECPATH).resolve().parent
assets = root / "packaging"
windows = sys.platform == "win32"
mac = sys.platform == "darwin"
name = "Migrador de Flujos"

hidden = []
if windows:
    hidden += ["keyring.backends.Windows", "webview.platforms.edgechromium",
               "webview.platforms.winforms", "clr"]
elif mac:
    hidden += ["keyring.backends.macOS", "webview.platforms.cocoa"]

a = Analysis(
    [str(assets / "entrypoint.py")],
    pathex=[str(root)],
    binaries=[],
    datas=[(str(root / "templates"), "templates"), (str(root / "static"), "static")]
          + collect_data_files("webview", includes=["js/**", "lib/**"]),
    hiddenimports=hidden,
    excludes=["keyring.backends.fail", "keyring.backends.null"],
    noarchive=False,
)
pyz = PYZ(a.pure)
icon_path = assets / ("migrador.ico" if windows else "migrador.icns")
icon = str(icon_path) if icon_path.is_file() else None

if mac:
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name=name, console=False)
    files = COLLECT(exe, a.binaries, a.datas, name=name)
    app = BUNDLE(files, name=f"{name}.app", icon=icon,
                 bundle_identifier="cl.pfalimentos.migrador-flujos",
                 info_plist={"CFBundleShortVersionString": "6.1.2"})
else:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, name=name, console=False, icon=icon)
