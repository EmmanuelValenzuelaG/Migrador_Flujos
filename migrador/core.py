"""Configuración, estado compartido y construcción de la aplicación Flask."""
import logging
import os
import sys
import threading
from logging.handlers import RotatingFileHandler
from contextlib import contextmanager

__version__ = "5.1.1"
# Raíz del proyecto = carpeta padre del paquete migrador/ (este archivo vive en migrador/)
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def resource_path(rel):
    """Ruta a recursos DENTRO del bundle de PyInstaller (o raíz del proyecto en dev)."""
    base = getattr(sys, '_MEIPASS', _PROJECT_ROOT)
    return os.path.join(base, rel)
def exe_dir():
    """Directorio donde vive el .exe (o la raíz del proyecto en desarrollo)."""
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return _PROJECT_ROOT
def data_dir():
    """Carpeta 'data/' para archivos generados en runtime (json, llaves, cache).
    Se crea si no existe. Mantiene la raíz limpia."""
    d = os.path.join(exe_dir(), "data")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        return exe_dir()
    return d
def data_path(filename):
    """Ruta de un archivo de datos en 'data/'. RETROCOMPATIBLE: si el archivo aún
    existe en la raíz (instalación previa), usa ese para no perder configuración."""
    legacy = os.path.join(exe_dir(), filename)
    if os.path.isfile(legacy):
        return legacy
    return os.path.join(data_dir(), filename)
def template_dir():
    """Carpeta de plantillas: 'templates/' si existe; si no, la raíz (retrocompatible)."""
    t = resource_path("templates")
    return t if os.path.isdir(t) else resource_path(".")
log_dir = os.path.join(exe_dir(), "logs")
os.makedirs(log_dir, exist_ok=True)
log_handler = RotatingFileHandler(
    os.path.join(log_dir, "flow_app.log"),
    maxBytes=5*1024*1024, backupCount=3, encoding="utf-8"
)
class SecretFormatter(logging.Formatter):
    def format(self, record):
        text = super().format(record)
        for key in ("SOURCE_PAT_VALUE", "DEST_PAT_VALUE", "ORA_PASSWORD", "ORACLE_PASSWORD"):
            value = os.environ.get(key)
            if value:
                text = text.replace(value, "***")
        return text

log_handler.setFormatter(SecretFormatter(
    "%(asctime)s | %(levelname)-7s | %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
))
logger = logging.getLogger("FlowMigrator")
logger.setLevel(logging.DEBUG)
logger.propagate = False
if not logger.handlers:
    logger.addHandler(log_handler)
    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(SecretFormatter("%(levelname)s | %(message)s"))
    logger.addHandler(stream_handler)
logger.info("FlowMigrator v%s iniciado", __version__)
env_external = os.path.join(exe_dir(), ".env")
env_bundled  = resource_path(".env")
env_loaded   = None
try:
    from dotenv import load_dotenv
    if os.path.isfile(env_external):
        load_dotenv(env_external, override=True, interpolate=False)
        env_loaded = env_external
    elif os.path.isfile(env_bundled):
        load_dotenv(env_bundled, override=True, interpolate=False)
        env_loaded = env_bundled + " (empaquetado)"
except ImportError:
    for env_try in [env_external, env_bundled]:
        if os.path.isfile(env_try):
            with open(env_try, "r", encoding="utf-8") as ef:
                for line in ef:
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        k, v = line.split("=", 1)
                        os.environ.setdefault(k.strip(), v.strip())
            env_loaded = env_try
            break
try:
    from flask import Flask
except ImportError:
    print("ERROR: Falta Flask.  pip install flask")
    input("Enter..."); sys.exit(1)
try:
    import tableauserverclient as TSC
except ImportError:
    print("ERROR: Falta tableauserverclient.  pip install tableauserverclient")
    input("Enter..."); sys.exit(1)
app = Flask(
    __name__,
    template_folder=template_dir(),
    static_folder=resource_path("static"),
    static_url_path="/static",
)
app.config.update(
    PERMANENT_SESSION_LIFETIME=__import__("datetime").timedelta(hours=8),
    MAX_CONTENT_LENGTH=int(os.environ.get("MAX_REQUEST_BYTES", str(20 * 1024 * 1024))),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Strict",
    SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE", "0") == "1",
)
logging.getLogger("werkzeug").setLevel(logging.WARNING)
CONFIG = {
    "TABLEAU_CA_BUNDLE": os.environ.get("TABLEAU_CA_BUNDLE", "").strip(),
    "SOURCE_SERVER":    os.environ.get("SOURCE_SERVER", "").strip().rstrip("/"),
    "SOURCE_SITE":      os.environ.get("SOURCE_SITE", "").strip(),
    "SOURCE_PAT_NAME":  os.environ.get("SOURCE_PAT_NAME", "").strip(),
    "SOURCE_PAT_VALUE": os.environ.get("SOURCE_PAT_VALUE", "").strip(),
    "DEST_SERVER":      os.environ.get("DEST_SERVER", "").strip().rstrip("/"),
    "DEST_SITE":        os.environ.get("DEST_SITE", "").strip(),
    "DEST_PAT_NAME":    os.environ.get("DEST_PAT_NAME", "").strip(),
    "DEST_PAT_VALUE":   os.environ.get("DEST_PAT_VALUE", "").strip(),
    "DEST_PROJECT":     os.environ.get("DEST_PROJECT", "").strip(),
    "OUTPUT_PROJECT":   os.environ.get("OUTPUT_PROJECT", "").strip(),
    "SOURCE_HOST":      os.environ.get("SOURCE_HOST", "").strip(),
    "DEST_HOST":        os.environ.get("DEST_HOST", "").strip(),
    "DB_SOURCE_HOST":   os.environ.get("DB_SOURCE_HOST", "").strip(),
    "DB_DEST_HOST":     os.environ.get("DB_DEST_HOST", "").strip(),
    "MIN_API_VERSION":  os.environ.get("MIN_API_VERSION", "3.25").strip(),
    # ── Microsoft Graph (OneDrive/SharePoint) ──
    "GRAPH_CLIENT_ID":  os.environ.get("GRAPH_CLIENT_ID", "").strip(),
    "GRAPH_TENANT_ID":  os.environ.get("GRAPH_TENANT_ID", "organizations").strip(),
}
state = {"source_server": None, "flows": [], "projects": [], "connected": False}
_TB_LOCK = threading.RLock()
_TB_POOL = {}
_OPERATION_LOCK = threading.Lock()
_ACTIVE_OPERATIONS = set()
CLOUD_ACCOUNT = "informes_bi@pfalimentos.cl"
MODULES = [
    {"key": "migracion", "label": "Migración de flujos", "icon": "bi-rocket-takeoff"},
    {"key": "fuentes",   "label": "Migrar fuentes de datos", "icon": "bi-database"},
    {"key": "libros",    "label": "Migrar libros", "icon": "bi-journal-text"},
]
MODULE_KEYS = [m["key"] for m in MODULES]

class OperationConflict(RuntimeError):
    """El mismo contenido ya está siendo procesado."""

@contextmanager
def operation_guard(key):
    """Evita publicar dos veces el mismo contenido desde pestañas o usuarios distintos."""
    with _OPERATION_LOCK:
        if key in _ACTIVE_OPERATIONS or "__configuration__" in _ACTIVE_OPERATIONS or (key == "__configuration__" and _ACTIVE_OPERATIONS):
            raise OperationConflict("Esta operación ya se está ejecutando. Espera a que finalice.")
        _ACTIVE_OPERATIONS.add(key)
    try:
        yield
    finally:
        with _OPERATION_LOCK:
            _ACTIVE_OPERATIONS.discard(key)
