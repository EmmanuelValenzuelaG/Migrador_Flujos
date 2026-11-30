"""Prepara la aplicación para un proceso local, bajo el bloqueo de instancia."""
import os
from pathlib import Path
import secrets

from .auth import _reload_runtime_config
from .config import RuntimeConfig
from .core import __version__, create_app
from .logging_setup import configure_logging, logger
from .graph import configure_graph_cache
from .paths import exe_dir, migrate_directories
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


def import_previous_installation(config, root, folder):
    """Importa a pedido una instalación 5.1.1: completa la configuración y copia sus datos.

    Devuelve (campos importados, carpetas copiadas). Nunca pisa valores ni archivos existentes."""
    folder = Path(folder)
    if not (folder / ".env").is_file():
        raise FileNotFoundError(
            "En esa carpeta no está la configuración de la versión 5.1.1 (archivo .env). "
            "Elige la carpeta donde está instalada la versión anterior.")
    fields = config.import_legacy(folder / ".env")
    copied = migrate_directories(folder, Path(root), force=True)
    return fields, copied


def prepare_runtime(root, legacy, *, explicit_import=False, bundle_dir=None):
    root, legacy = Path(root), Path(legacy)
    bundle_dir = exe_dir() if bundle_dir is None else Path(bundle_dir)
    config = RuntimeConfig(root / ".env", system_secret_store())
    config.load(legacy / ".env")
    import_error = None
    if explicit_import and not config.imported_legacy:
        # La casilla del instalador o --importar: completa lo que falte aunque ya exista configuración.
        try:
            config.import_legacy(legacy / ".env")
        except (OSError, RuntimeError) as exc:
            import_error = exc
    config.apply_company_defaults(bundle_dir / "empresa.env")
    credentials_warning = config.import_initial_credentials(bundle_dir / "credenciales-iniciales.env")
    values = config.refresh()
    migrated = migrate_directories(legacy, root, force=explicit_import)
    configure_logging(root / "logs")
    if credentials_warning:
        logger.warning(credentials_warning)
    if import_error is not None:
        logger.warning("No se pudo importar la configuración de %s: %s", legacy, import_error)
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
