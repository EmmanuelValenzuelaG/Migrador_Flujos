"""Bitácora funcional de cambios de permisos."""
from threading import Lock

from .logging_setup import logger, redact
from .paths import data_path

_AUDIT_LOCK = Lock()


def _perm_audit(entry):
    """Escribe una línea de bitácora de permisos con trazabilidad completa."""
    try:
        with _AUDIT_LOCK:
            with open(data_path("perm_audit.log"), "a", encoding="utf-8") as f:
                f.write(redact(entry) + "\n")
    except Exception:
        logger.warning("No se pudo escribir perm_audit.log")

