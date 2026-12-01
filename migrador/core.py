"""Estado compartido y fábrica de la aplicación Flask."""
from contextlib import contextmanager
from datetime import timedelta
import os
from time import monotonic
from pathlib import Path
import secrets
import threading

from flask import Flask

from .cache import SharedState
from .config import CONFIG, RuntimeConfig
from .logging_setup import logger
from .paths import data_dir, data_path, exe_dir, resource_path, user_root

__version__ = "6.1.5"

state = SharedState({"connected": False}, ttl={
    "flows": 120, "projects": 300, "dest_ds_full": 120,
    "users_source": 120, "users_dest": 120, "source_ds_items": 120,
    "source_wb_items": 120,
})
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


def create_app(config=None):
    """Construye Flask sin cargar archivos de configuración ni abrir conexiones."""
    from .errors import _payload_too_large, _security_headers, _unhandled_error
    from .routes import register_blueprints
    from .local_admin import restrict_request as restrict_local_admin
    from .safety import attach_simulation, validate_request

    app = Flask(__name__, template_folder=str(resource_path("templates")),
                static_folder=str(resource_path("static")), static_url_path="/static")
    app.config.update(
        SECRET_KEY=secrets.token_hex(32),
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        MAX_CONTENT_LENGTH=int(os.environ.get("MAX_REQUEST_BYTES", "20971520")),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
        SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE", "0") == "1",
    )
    app.config.update(config or {})
    app.extensions["migrador_config"] = app.config.get("RUNTIME_CONFIG") or RuntimeConfig(
        Path(app.config.get("FLOW_DATA_DIR") or user_root()) / ".env")
    app.extensions["last_request"] = monotonic()
    app.before_request(lambda: app.extensions.__setitem__("last_request", monotonic()))
    app.before_request(validate_request)
    app.before_request(restrict_local_admin)
    app.after_request(_security_headers)
    app.after_request(attach_simulation)
    app.register_error_handler(413, _payload_too_large)
    app.register_error_handler(Exception, _unhandled_error)
    register_blueprints(app)
    return app
