"""Ubicación de recursos, configuración y datos locales."""
import os
from pathlib import Path
import platform
import shutil
import sys
import tempfile

from flask import current_app, has_app_context

PROJECT_ROOT = Path(__file__).resolve().parents[1]
APP_NAME = "Migrador de Flujos"


def resource_path(relative):
    return Path(getattr(sys, "_MEIPASS", PROJECT_ROOT)) / relative


def exe_dir():
    if not getattr(sys, "frozen", False):
        return PROJECT_ROOT
    executable = Path(sys.executable).resolve()
    for parent in executable.parents:
        if parent.suffix == ".app":
            return parent.parent
    return executable.parent


def user_root():
    if override := os.environ.get("FLOW_DATA_DIR"):
        return Path(override).expanduser().resolve()
    home = Path.home()
    system = platform.system()
    if system == "Windows":
        return Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming") / APP_NAME
    if system == "Darwin":
        return home / "Library" / "Application Support" / APP_NAME
    return Path(os.environ.get("XDG_DATA_HOME") or home / ".local" / "share") / APP_NAME


def runtime_root():
    if has_app_context() and current_app.config.get("FLOW_DATA_DIR"):
        return Path(current_app.config["FLOW_DATA_DIR"])
    return user_root()


def data_dir():
    path = runtime_root() / "data"
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def data_path(filename):
    return data_dir() / filename


def _copy_legacy_file(source, destination, *, sanitize=False):
    from .logging_setup import redact

    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=destination.parent)
    try:
        with os.fdopen(fd, "wb") as out, source.open("rb") as original:
            if sanitize:
                for line in original:
                    out.write(redact(line.decode("utf-8", errors="replace")).encode("utf-8"))
            else:
                shutil.copyfileobj(original, out)
        os.replace(temporary, destination)
    finally:
        Path(temporary).unlink(missing_ok=True)


def migrate_directories(legacy, root, *, force=False):
    """Copia archivos de la instalación anterior una vez y conserva los destinos existentes.

    Con ``force`` (importación pedida explícitamente) se ignora la marca de "ya importado";
    los archivos que ya existen en el destino nunca se reemplazan."""
    legacy, root = Path(legacy), Path(root)
    marker = root / ".archivos-v5-importados"
    if legacy.resolve() == root.resolve() or (marker.exists() and not force):
        return []
    migrated = []
    for name in ("data", "logs"):
        old = legacy / name
        if not old.is_dir() or old.is_symlink():
            continue
        for source in old.rglob("*"):
            if source.is_symlink() or not source.is_file() or source.name == "graph_token_cache.bin":
                continue
            destination = root / name / source.relative_to(old)
            if not destination.exists():
                _copy_legacy_file(source, destination, sanitize=name == "logs" or source.suffix == ".log")
                if name not in migrated:
                    migrated.append(name)
    # Algunas instalaciones antiguas conservaban estos archivos en la raíz.
    for name in ("secret.key", "user_preferences.sqlite3", "operations.sqlite3"):
        source = legacy / name
        destination = root / "data" / name
        if source.is_file() and not source.is_symlink() and not destination.exists():
            _copy_legacy_file(source, destination)
            if "data" not in migrated:
                migrated.append("data")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    marker.touch()
    return migrated


def safe_filename(name, fallback="descarga"):
    """Normaliza nombres recibidos de Tableau o de una descarga local."""
    import re

    name = str(name).replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).rstrip(" .")[:180].rstrip(" .")
    if re.fullmatch(r"(?i)CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³]", name.split(".")[0].rstrip(" ")):
        name = "_" + name
    return name or fallback
