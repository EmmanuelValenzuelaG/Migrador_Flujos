"""Prepara la aplicación para un proceso local, bajo el bloqueo de instancia."""
import os
from pathlib import Path
import secrets

from .auth import _reload_runtime_config
from .config import RuntimeConfig
from .core import __version__, create_app
from .logging_setup import configure_logging, logger
from .graph import configure_graph_cache
from .paths import migrate_directories
from .secret_store import system_secret_store
from .tls import configure_tls


def _signing_key(root):
    path = root / "data" / "secret.key"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_file():
        value = path.read_text(encoding="utf-8").strip()
        if len(value) >= 64:
            return value
    value = secrets.token_hex(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(value)
    return value


def prepare_runtime(root, legacy):
    root, legacy = Path(root), Path(legacy)
    config = RuntimeConfig(root / ".env", system_secret_store())
    values = config.load(legacy / ".env")
    migrated = migrate_directories(legacy, root)
    configure_logging(root / "logs")
    if config.imported_legacy:
        logger.info("Configuración importada desde la instalación anterior.")
    if config.migrated_secrets:
        logger.info("Secreto migrado al almacén seguro.")
    if config.store is None:
        logger.warning("Almacén seguro no disponible. Se leerán credenciales de la configuración existente.")
    for directory in migrated:
        logger.info("Archivos de %s importados desde la instalación anterior.", directory)
    configure_tls()
    _reload_runtime_config(values, reset=False)
    configure_graph_cache(config.store)
    logger.info("Migrador de Flujos %s iniciado.", __version__)
    app = create_app({
        "FLOW_DATA_DIR": root,
        "RUNTIME_CONFIG": config,
        "SECRET_KEY": _signing_key(root),
        "MAX_CONTENT_LENGTH": int(values.get("MAX_REQUEST_BYTES") or "20971520"),
        "SESSION_COOKIE_SECURE": values.get("SESSION_COOKIE_SECURE") == "1",
    })
    return app, values
