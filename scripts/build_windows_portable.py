"""Arma, desde macOS o Linux, un instalador de Windows que no necesita administrador ni internet.

Contenido del ZIP resultante (dist/MigradorDeFlujos-<versión>-Windows.zip):
  Instalar.cmd                 copia la app a %LOCALAPPDATA%\\Programs y crea accesos directos
  LEEME.txt
  payload/python/              Python 3.12 embebido para Windows x64 + dependencias ya instaladas
  payload/app/                 código del migrador (migrador/, templates/, static/)
  payload/Desinstalar.cmd, migrador.ico

Uso:  python3 scripts/build_windows_portable.py
Requiere uv (ruedas win_amd64), npm (interfaz) y makensis (brew install makensis) para los .exe.\nGenera también dist/MigradorDeFlujos-Setup-<versión>.exe (instalador por usuario, sin administrador).
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build" / "windows"
DIST = ROOT / "dist"
PYTHON_VERSION = "3.12.10"
PYTHON_URL = f"https://www.python.org/ftp/python/{PYTHON_VERSION}/python-{PYTHON_VERSION}-embed-amd64.zip"
# Puros-Python publicados sólo como sdist: se convierten a rueda localmente.
SDIST_ONLY = {"proxy-tools"}


def run(*args, cwd=ROOT):
    print("+", " ".join(map(str, args)), flush=True)
    subprocess.run(list(map(str, args)), cwd=cwd, check=True)


def version():
    text = (ROOT / "migrador" / "core.py").read_text(encoding="utf-8")
    return re.search(r'__version__\s*=\s*"([^"]+)"', text).group(1)


def resolve_wheels(wheels: Path):
    requirements = BUILD / "requirements-win.txt"
    run("uv", "pip", "compile", ROOT / "requirements.txt", "--python-platform", "x86_64-pc-windows-msvc",
        "--python-version", "3.12", "-q", "-o", requirements)
    lines = [line.strip() for line in requirements.read_text().splitlines()
             if line.strip() and not line.lstrip().startswith("#")]
    if not any(line.lower().startswith("colorama==") for line in lines):
        lines.append("colorama==0.4.6")  # click la usa en Windows
    binary = [line for line in lines if line.split("==")[0].lower() not in SDIST_ONLY]
    sdist = [line for line in lines if line.split("==")[0].lower() in SDIST_ONLY]
    (BUILD / "req-bin.txt").write_text("\n".join(binary) + "\n")
    run("uvx", "pip", "download", "-q", "--only-binary=:all:", "--no-deps", "--platform", "win_amd64",
        "--python-version", "3.12", "--implementation", "cp", "-d", wheels, "-r", BUILD / "req-bin.txt")
    for spec in sdist:
        run("uvx", "pip", "wheel", "-q", "--no-deps", spec, "-w", wheels)
    found = len(list(wheels.glob("*.whl")))
    if found != len(lines):
        raise SystemExit(f"Se esperaban {len(lines)} ruedas y hay {found}.")


def install_wheel(wheel: Path, site: Path):
    with zipfile.ZipFile(wheel) as archive:
        for member in archive.namelist():
            parts = Path(member).parts
            if len(parts) > 2 and parts[0].endswith(".data") and parts[1] in ("purelib", "platlib"):
                target = site.joinpath(*parts[2:])
            elif parts and parts[0].endswith(".data"):
                continue  # scripts/headers: no se usan en la app
            else:
                target = site / member
            if member.endswith("/"):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(member))


def main():
    app_version = version()
    shutil.rmtree(BUILD / "payload", ignore_errors=True)
    wheels = BUILD / "wheels"
    shutil.rmtree(wheels, ignore_errors=True)
    wheels.mkdir(parents=True)
    payload = BUILD / "payload"
    python_dir = payload / "python"
    app_dir = payload / "app"
    site = python_dir / "Lib" / "site-packages"

    run("npm", "--prefix", "frontend", "run", "build")
    resolve_wheels(wheels)

    embed = BUILD / f"python-{PYTHON_VERSION}-embed-amd64.zip"
    if not embed.is_file():
        print("+ descargando", PYTHON_URL, flush=True)
        urllib.request.urlretrieve(PYTHON_URL, embed)
    with zipfile.ZipFile(embed) as archive:
        archive.extractall(python_dir)
    pth = next(python_dir.glob("python3*._pth"))
    zip_name = next(python_dir.glob("python3*.zip")).name
    pth.write_text(f"{zip_name}\n.\nLib\\site-packages\n..\\app\nimport site\n", encoding="ascii")

    site.mkdir(parents=True)
    for wheel in sorted(wheels.glob("*.whl")):
        install_wheel(wheel, site)

    app_dir.mkdir(parents=True)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store", ".vite")
    for name in ("migrador", "templates", "static"):
        shutil.copytree(ROOT / name, app_dir / name, ignore=ignore)

    templates = ROOT / "packaging" / "windows"
    shutil.copy2(ROOT / "packaging" / "migrador.ico", payload / "migrador.ico")
    shutil.copy2(templates / "Desinstalar.cmd", payload / "Desinstalar.cmd")
    (payload / "VERSION.txt").write_text(app_version + "\n", encoding="ascii")

    DIST.mkdir(exist_ok=True)
    nsis = ROOT / "packaging" / "windows"
    icon = ROOT / "packaging" / "migrador.ico"
    run("makensis", "-V2", f"-DVERSION={app_version}", f"-DICON={icon}",
        f"-DOUTFILE={payload / 'Migrador de Flujos.exe'}", nsis / "launcher.nsi")
    setup = DIST / f"MigradorDeFlujos-Setup-{app_version}.exe"
    setup.unlink(missing_ok=True)
    run("makensis", "-V2", f"-DVERSION={app_version}", f"-DPAYLOAD={payload}", f"-DOUTFILE={setup}",
        nsis / "setup.nsi")
    print(f"Listo: {setup} ({setup.stat().st_size / 1_048_576:.1f} MB)")
    folder = f"MigradorDeFlujos-{app_version}-Windows"
    output = DIST / f"{folder}.zip"
    output.unlink(missing_ok=True)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in ("Instalar.cmd", "LEEME.txt"):
            archive.write(templates / name, f"{folder}/{name}")
        for path in sorted(payload.rglob("*")):
            if path.is_file():
                archive.write(path, f"{folder}/payload/{path.relative_to(payload).as_posix()}")
    print(f"Listo: {output} ({output.stat().st_size / 1_048_576:.1f} MB)")


if __name__ == "__main__":
    sys.exit(main())
