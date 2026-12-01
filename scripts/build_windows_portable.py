"""Arma, desde macOS o Linux, un instalador de Windows que no necesita administrador ni internet.

Contenido del ZIP resultante (dist/MigradorDeFlujos-<versión>-Windows.zip):
  Instalar.cmd                 copia la app a %LOCALAPPDATA%\\Programs y crea accesos directos
  LEEME.txt
  payload/python/              Python 3.12 embebido para Windows x64 + dependencias ya instaladas
  payload/app/                 código del migrador (migrador/, templates/, static/)
  payload/Desinstalar.cmd, migrador.ico

Genera también dist/MigradorDeFlujos-Setup-<versión>.exe (instalador por usuario, sin administrador).

Uso:  python3 scripts/build_windows_portable.py              (solo arma dist/)
      python3 scripts/build_windows_portable.py --publicar   (arma y sube a la Release v<versión> en GitHub)
      python3 scripts/build_windows_portable.py --con-claves (instalador especial con las claves del Llavero
                                                               de este equipo; NUNCA se publica)
Todos los instaladores incluyen packaging/empresa.env (configuración de empresa sin claves).
Requiere uv (ruedas win_amd64), npm (interfaz) y makensis (brew install makensis).
--publicar requiere gh con sesión iniciada y que todo esté commiteado y subido a origin/main.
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


REPO = "EmmanuelValenzuelaG/Migrador_Flujos"


def _output(*args):
    return subprocess.run(list(map(str, args)), cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()


def write_initial_credentials(target: Path):
    """Copia la clave de Oracle y los PAT del almacén seguro de ESTE equipo al instalador especial.

    Corre en un proceso aparte con el Python del proyecto; los valores nunca se imprimen."""
    code = (
        "import sys\n"
        "from pathlib import Path\n"
        "from migrador.config import write_env\n"
        "from migrador.secret_store import system_secret_store\n"
        "store = system_secret_store()\n"
        "if store is None: sys.exit('No se pudo abrir el almacén seguro (Llavero) de este equipo.')\n"
        "keys = ('ORA_PASSWORD', 'SOURCE_PAT_VALUE', 'DEST_PAT_VALUE')\n"
        "values = {key: store.get(key) for key in keys}\n"
        "missing = [key for key, value in values.items() if not value]\n"
        "if missing: sys.exit('Faltan en el almacén seguro: ' + ', '.join(missing))\n"
        "write_env(Path(sys.argv[1]), values)\n")
    venv = ROOT / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    python = venv if venv.is_file() else Path(sys.executable)
    subprocess.run([str(python), "-c", code, str(target)], cwd=ROOT, check=True)


# .NET Framework rechaza cargar Python.Runtime.dll (ventana de escritorio) si Windows marcó los archivos como
# descargados de internet. Esta configuración del ejecutable lo permite para los archivos de la propia app.
DOTNET_CONFIG = """<?xml version="1.0" encoding="utf-8"?>
<configuration>
  <runtime>
    <loadFromRemoteSources enabled="true"/>
  </runtime>
</configuration>
"""


def write_dotnet_config(python_dir: Path):
    for exe in ("python.exe", "pythonw.exe"):
        (python_dir / f"{exe}.config").write_text(DOTNET_CONFIG, encoding="utf-8")


def check_payload(app_dir: Path, python_dir: Path | None = None):
    """Falla el armado si falta algo que la app necesita para mostrar la interfaz."""
    import json
    manifest = app_dir / "static" / "vue" / ".vite" / "manifest.json"
    if not manifest.is_file():
        raise SystemExit("Falta static/vue/.vite/manifest.json en el instalador: la interfaz no cargaría.")
    entry = json.loads(manifest.read_text(encoding="utf-8"))["index.html"]
    for asset in [entry["file"], *entry.get("css", [])]:
        if not (app_dir / "static" / "vue" / asset).is_file():
            raise SystemExit(f"Falta static/vue/{asset} en el instalador: la interfaz no cargaría.")
    for name in ("templates/login.html", "templates/vue.html"):
        if not (app_dir / name).is_file():
            raise SystemExit(f"Falta {name} en el instalador.")
    if python_dir is not None:
        for exe in ("python.exe", "pythonw.exe"):
            if "loadFromRemoteSources" not in (python_dir / f"{exe}.config").read_text(encoding="utf-8"):
                raise SystemExit(f"Falta python/{exe}.config: la ventana de escritorio podría no abrir.")


def check_publishable():
    """La Release debe salir de un commit que ya esté en GitHub: nada sin commitear ni sin subir."""
    if _output("git", "status", "--porcelain", "--untracked-files=no"):
        raise SystemExit("Hay cambios sin commitear. Haz commit y push antes de publicar.")
    local = _output("git", "rev-parse", "HEAD")
    remote = _output("gh", "api", f"repos/{REPO}/commits/main", "--jq", ".sha")
    if local != remote:
        raise SystemExit("Tu main local no coincide con GitHub (origin/main). Haz push o pull antes de publicar.")
    if _output("gh", "repo", "view", REPO, "--json", "visibility", "--jq", ".visibility") != "PRIVATE":
        raise SystemExit("El repositorio debe ser privado. No se publicó nada.")


def publish(app_version, files):
    tag = f"v{app_version}"
    exists = subprocess.run(["gh", "release", "view", tag, "--repo", REPO], cwd=ROOT,
                            capture_output=True).returncode == 0
    if exists:
        run("gh", "release", "upload", tag, *files, "--repo", REPO, "--clobber")
    else:
        notes = ("Instalador para Windows 11, sin permisos de administrador. Descarga "
                 f"MigradorDeFlujos-Setup-{app_version}.exe y ejecútalo; instala encima de la versión "
                 "anterior y conserva los datos. Si el equipo bloquea los .exe, usa el .zip y ejecuta "
                 "Instalar.cmd. Cambios en docs/CAMBIOS.md.")
        run("gh", "release", "create", tag, *files, "--repo", REPO, "--target", "main",
            "--title", f"Migrador de Flujos {app_version}", "--notes", notes)
    print(f"Publicado: https://github.com/{REPO}/releases/tag/{tag}")


def main():
    publicar = "--publicar" in sys.argv[1:]
    con_claves = "--con-claves" in sys.argv[1:]
    if publicar and con_claves:
        raise SystemExit("El instalador con claves nunca se publica. Usa --con-claves sin --publicar.")
    if publicar:
        check_publishable()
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
    # OJO: no excluir static/vue/.vite: su manifest.json es lo que carga la interfaz.
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store")
    for name in ("migrador", "templates", "static"):
        shutil.copytree(ROOT / name, app_dir / name, ignore=ignore)
    write_dotnet_config(payload / "python")
    check_payload(app_dir, payload / "python")
    shutil.copy2(ROOT / "packaging" / "empresa.env", app_dir / "empresa.env")
    credentials = app_dir / "credenciales-iniciales.env"
    if con_claves:
        write_initial_credentials(credentials)

    templates = ROOT / "packaging" / "windows"
    shutil.copy2(ROOT / "packaging" / "migrador.ico", payload / "migrador.ico")
    shutil.copy2(templates / "Desinstalar.cmd", payload / "Desinstalar.cmd")
    (payload / "VERSION.txt").write_text(app_version + "\n", encoding="ascii")

    DIST.mkdir(exist_ok=True)
    nsis = ROOT / "packaging" / "windows"
    icon = ROOT / "packaging" / "migrador.ico"
    run("makensis", "-V2", f"-DVERSION={app_version}", f"-DICON={icon}",
        f"-DOUTFILE={payload / 'Migrador de Flujos.exe'}", nsis / "launcher.nsi")
    suffix = "-CON-CLAVES" if con_claves else ""
    setup = DIST / f"MigradorDeFlujos-Setup-{app_version}{suffix}.exe"
    setup.unlink(missing_ok=True)
    try:
        run("makensis", "-V2", f"-DVERSION={app_version}", f"-DPAYLOAD={payload}", f"-DOUTFILE={setup}",
            nsis / "setup.nsi")
    finally:
        credentials.unlink(missing_ok=True)  # no dejar claves en build/
    print(f"Listo: {setup} ({setup.stat().st_size / 1_048_576:.1f} MB)")
    if con_claves:
        print("ATENCIÓN: este instalador contiene la clave de Oracle y los PAT. No lo subas a GitHub ni lo "
              "compartas por correo; cópialo directo al equipo y bórralo después de instalar.")
        return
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
    if publicar:
        publish(app_version, [setup, output])


if __name__ == "__main__":
    sys.exit(main())
