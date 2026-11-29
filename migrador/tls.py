"""Confianza TLS del sistema y CA explícita opcional para Tableau."""
import os
from pathlib import Path
import ssl

from .core import CONFIG, exe_dir


def configure_tls():
    """Inyecta la confianza del sistema antes de abrir sesiones HTTP."""
    import truststore
    truststore.inject_into_ssl()


def tableau_tls_verify():
    configured = (CONFIG.get("TABLEAU_CA_BUNDLE") or "").strip()
    if not configured:
        return True
    path = Path(os.path.expandvars(configured)).expanduser()
    if not path.is_absolute():
        path = Path(exe_dir()) / path
    if not path.is_file():
        raise ValueError("No existe el archivo indicado en TABLEAU_CA_BUNDLE.")
    ssl.create_default_context(cafile=str(path))
    return str(path)
