"""Bitácora rotativa y redacción centralizada."""
from contextvars import ContextVar
from functools import wraps
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
from threading import RLock
from uuid import uuid4

logger = logging.getLogger("FlowMigrator")
_operation_id = ContextVar("operation_id", default="-")
_secret_lock = RLock()
_known_secrets = set()
SECRET_FIELDS = ("SOURCE_PAT_VALUE", "DEST_PAT_VALUE", "ORA_PASSWORD", "ORACLE_PASSWORD")
_CREDENTIAL = re.compile(
    r"""(?i)(access_token|refresh_token|id_token|client_secret|device_code|x-tableau-auth|authorization|password)(['"]?\s*[:=]\s*['"]?(?:Bearer\s+)?)[^\s'",;}]+""")
_BEARER = re.compile(r"(?i)\bBearer\s+[^\s',;\"}]+")
_JWT = re.compile(r"\beyJ[\w-]+\.[\w-]+\.[\w-]+")


def remember_secret(value):
    if isinstance(value, str) and value:
        with _secret_lock:
            _known_secrets.add(value)


def redact(value):
    with _secret_lock:
        secrets = _known_secrets | {os.environ[key] for key in SECRET_FIELDS if os.environ.get(key)}
    value = _CREDENTIAL.sub(r"\1\2***", str(value))
    value = _BEARER.sub("Bearer ***", value)
    value = _JWT.sub("***", value)
    from .core import CONFIG
    secrets.update(CONFIG[key] for key in SECRET_FIELDS if CONFIG.get(key))
    for secret in sorted(secrets, key=len, reverse=True):
        value = value.replace(secret, "***")
    return value


class SecretFormatter(logging.Formatter):
    def format(self, record):
        record.operation_id = _operation_id.get()
        return redact(super().format(record))


def configure_logging(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    for handler in logger.handlers[:]:
        logger.removeHandler(handler)
        handler.close()
    handler = RotatingFileHandler(directory / "flow_app.log", maxBytes=5 * 1024 * 1024,
                                  backupCount=3, encoding="utf-8")
    handler.setFormatter(SecretFormatter(
        "%(asctime)s | %(levelname)s | operación=%(operation_id)s | %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False


def log_operation(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if _operation_id.get() != "-":
            return fn(*args, **kwargs)
        operation_id = uuid4().hex
        token = _operation_id.set(operation_id)
        try:
            logger.info("Comienza %s", fn.__name__)
            result = fn(*args, **kwargs)
            from flask import make_response
            response = make_response(result)
            response.headers["X-Operation-ID"] = operation_id
            payload = response.get_json(silent=True)
            for entry in (payload or {}).get("logs", []):
                logger.info("%s | %s", entry.get("type"), entry.get("msg"))
            logger.info("Finaliza %s (HTTP %s)", fn.__name__, response.status_code)
            return response
        except Exception:
            logger.exception("Falló %s", fn.__name__)
            raise
        finally:
            _operation_id.reset(token)
    return wrapped
