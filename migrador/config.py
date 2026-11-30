"""Configuración local y edición atómica de los parámetros del servicio."""
import os
from pathlib import Path
import tempfile

from dotenv import dotenv_values
from dotenv.parser import parse_stream
from flask import current_app

from .logging_setup import SECRET_FIELDS, logger, remember_secret

ENV_SCHEMA = [
    {"group": "Tableau — Origen (Test)", "fields": [
        ["SOURCE_SERVER", "Servidor (URL)", False],
        ["SOURCE_SITE", "Sitio (vacío: sitio predeterminado)", False],
        ["SOURCE_PAT_NAME", "Nombre del PAT", False],
        ["SOURCE_PAT_VALUE", "Secreto del PAT", True],
    ]},
    {"group": "Tableau — Destino (Producción)", "fields": [
        ["DEST_SERVER", "Servidor (URL)", False],
        ["DEST_SITE", "Sitio (vacío: sitio predeterminado)", False],
        ["DEST_PAT_NAME", "Nombre del PAT", False],
        ["DEST_PAT_VALUE", "Secreto del PAT", True],
    ]},
    {"group": "Certificados y Microsoft (OneDrive)", "fields": [
        ["TABLEAU_CA_BUNDLE", "Certificado de la CA corporativa, .pem (vacío: usa el del sistema)", False],
        ["GRAPH_CLIENT_ID", "ID de la aplicación (Client ID)", False],
        ["GRAPH_TENANT_ID", "ID del inquilino (Tenant ID)", False],
    ]},
    {"group": "Carpetas y servidores", "fields": [
        ["DEST_PROJECT", "Carpeta predeterminada de los flujos", False],
        ["OUTPUT_PROJECT", "Carpeta predeterminada de las salidas", False],
        ["SOURCE_HOST", "Servidor Tableau de Test (se reemplaza)", False],
        ["DEST_HOST", "Servidor Tableau de Producción (reemplazo)", False],
        ["DB_SOURCE_HOST", "Servidor de base de datos de Test (se reemplaza)", False],
        ["DB_DEST_HOST", "Servidor de base de datos de Producción (reemplazo)", False],
        ["MIN_API_VERSION", "Versión mínima de la API de Tableau", False],
    ]},
    {"group": "Oracle (inicio de sesión)", "fields": [
        ["ORA_TNS_ALIAS", "Conexión (host:puerto/servicio o alias)", False],
        ["ORA_USER", "Usuario", False],
        ["ORA_PASSWORD", "Clave", True],
        ["TNS_ADMIN", "Carpeta de tnsnames.ora (opcional)", False],
        ["ORACLE_LOGIN_FIELD", "Ingresar con (NAME: usuario, EMAIL: correo)", False],
    ]},
    {"group": "Roles de Oracle por módulo", "fields": [
        ["ROLE_ADMIN", "Rol de administrador", False],
        ["ROLE_MIGRACION", "Rol para migrar flujos", False],
        ["ROLE_FUENTES", "Rol para migrar fuentes de datos", False],
        ["ROLE_LIBROS", "Rol para migrar libros", False],
        ["ORACLE_ADMIN_ROLE_IDS", "Otros roles administradores (IDs separados por coma)", False],
    ]},
]


_DEFAULTS = {
    "MIN_API_VERSION": "3.25",
    "GRAPH_TENANT_ID": "organizations",
    "TABLEAU_KEEPALIVE_SECONDS": "0",
    "TABLEAU_DESCRIPTION_MAX_CHARS": "8000",
    "CONTENT_PERM_CACHE_TTL": "120",
    "GROUP_MEMBERS_CACHE_TTL": "600",
    "PERMISSION_SCAN_CACHE_TTL": "180",
    "PERMISSION_SCAN_WORKERS": "4",
    "ORA_POOL_MAX": "8",
}
_SERVICE_KEYS = (
    'TABLEAU_CA_BUNDLE', 'SOURCE_SERVER', 'SOURCE_SITE',
    'SOURCE_PAT_NAME', 'SOURCE_PAT_VALUE', 'DEST_SERVER',
    'DEST_SITE', 'DEST_PAT_NAME', 'DEST_PAT_VALUE',
    'DEST_PROJECT', 'OUTPUT_PROJECT', 'SOURCE_HOST',
    'DEST_HOST', 'DB_SOURCE_HOST', 'DB_DEST_HOST',
    'MIN_API_VERSION', 'GRAPH_CLIENT_ID', 'GRAPH_TENANT_ID',
) + tuple(key for key in _DEFAULTS if key not in ("MIN_API_VERSION", "GRAPH_TENANT_ID"))


def service_config(values):
    return {
        key: (values.get(key) if values.get(key) is not None else _DEFAULTS.get(key, "")).strip()
        for key in _SERVICE_KEYS
    }


CONFIG = service_config({})


def read_env(path):
    return dict(dotenv_values(path, interpolate=False, verbose=False)) if path.is_file() else {}


def write_env(path, updates, *, source=None):
    """Reemplaza asignaciones completas, incluso con export o valores multilínea."""
    source = source or path
    remaining = dict(updates)
    parts = []

    def assignment(key, value):
        value = str(value).replace("\\", "\\\\").replace("'", "\\'")
        return f"{key}='{value}'\n"

    if source.is_file():
        with source.open(encoding="utf-8") as handle:
            for binding in parse_stream(handle):
                if binding.key in updates:
                    if binding.key in remaining:
                        parts.append(assignment(binding.key, remaining.pop(binding.key)))
                else:
                    parts.append(binding.original.string)
    content = "".join(parts)
    if content and not content.endswith("\n"):
        content += "\n"
    content += "".join(assignment(key, value) for key, value in remaining.items())
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".configuracion-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def canonical_secret(key):
    return "ORA_PASSWORD" if key == "ORACLE_PASSWORD" else key


def _secret_candidates(raw):
    secrets = {}
    for key in ("ORA_PASSWORD", "ORACLE_PASSWORD", "SOURCE_PAT_VALUE", "DEST_PAT_VALUE"):
        if value := raw.get(key):
            secrets.setdefault(canonical_secret(key), value)
    return secrets


class RuntimeConfig:
    def __init__(self, path, store=None):
        self.path = Path(path)
        self.store = store
        self.legacy_fallback = {}
        self.company_defaults = {}
        self.values = {}
        self.imported_legacy = False
        self.migrated_secrets = False

    def load(self, legacy_path=None):
        legacy_path = Path(legacy_path) if legacy_path is not None else None
        imported = self.path.with_name(".configuracion-v5-importada")
        first_import = not self.path.exists() and legacy_path and legacy_path.is_file()
        legacy_source = legacy_path if first_import or imported.exists() else None
        configured_paths = [path for path in (legacy_source, self.path)
                            if path and path.is_file() and not path.is_symlink()]
        for source in dict.fromkeys(configured_paths):
            self._migrate_secrets(source)
        if first_import:
            write_env(self.path, dict.fromkeys(SECRET_FIELDS, ""), source=legacy_source)
            imported.touch()
            self.imported_legacy = True
        if self.store is None:
            logger.warning("Almacén seguro no disponible. Se leerán credenciales de la configuración existente.")
        return self.refresh()

    def import_legacy(self, legacy_path):
        """Completa esta configuración con la de una instalación 5.1.1.

        Solo rellena lo que falta: nunca pisa un valor existente ni modifica el
        archivo de origen. Las claves van al almacén seguro. Devuelve los campos importados."""
        legacy_path = Path(legacy_path)
        if not legacy_path.is_file() or legacy_path.is_symlink():
            raise FileNotFoundError("No se encontró el archivo .env de la versión anterior.")
        if self.path.exists() and legacy_path.resolve() == self.path.resolve():
            return []
        raw = read_env(legacy_path)
        ordinary = self._missing_ordinary(raw, read_env(self.path))
        resolved = self.values or self.refresh()
        secrets = {key: value for key, value in _secret_candidates(raw).items() if not resolved.get(key)}
        if secrets and self.store is None:
            raise RuntimeError("El almacén seguro del sistema no está disponible para guardar las claves.")
        for key, value in secrets.items():
            remember_secret(value)
            self.store.set(key, value)
        if ordinary:
            write_env(self.path, ordinary)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path.with_name(".configuracion-v5-importada").touch()
        imported = sorted([*ordinary, *secrets])
        self.imported_legacy = self.imported_legacy or bool(imported)
        self.refresh()
        return imported

    @staticmethod
    def _missing_ordinary(raw, current):
        return {key: value for key, value in raw.items()
                if key not in SECRET_FIELDS and value and not (current.get(key) or "").strip()}

    def apply_company_defaults(self, path):
        if path.is_symlink() or not path.is_file():
            return
        current = read_env(self.path)
        defaults = self._missing_ordinary(read_env(path), current)
        if any(current.get(key) for key in SECRET_FIELDS):
            # Si quedaron credenciales en el archivo, evita copiarlas al temporal de write_env.
            self.company_defaults = defaults
        elif defaults:
            write_env(self.path, defaults)

    def import_initial_credentials(self, path):
        """Importa las claves del instalador y devuelve el aviso de arranque si hace falta."""
        try:
            if path.is_symlink() or not path.is_file():
                return None
            raw = read_env(path)
        except (OSError, UnicodeError):
            return "No se pudo leer el archivo de credenciales iniciales."

        for key in SECRET_FIELDS:
            remember_secret(raw.get(key))
        unavailable = self.store is None
        effective = {}
        for key, value in _secret_candidates(raw).items():
            try:
                secured = self.store.get(key) if self.store is not None else None
                if not secured and self.store is not None:
                    self.store.set(key, value)
                    self.migrated_secrets = True
                effective[key] = secured or value
            except Exception:
                unavailable = True
                effective[key] = self.values.get(key) or value
        if unavailable:
            for key, value in effective.items():
                self.legacy_fallback.setdefault(key, value)
            return ("No se pudo completar el guardado de las credenciales iniciales en el almacén seguro. "
                    "Se conservó el archivo y las claves pendientes se usarán solo en esta ejecución.")
        try:
            path.unlink(missing_ok=True)
        except OSError:
            return "No se pudo borrar el archivo de credenciales iniciales."
        return None

    def _migrate_secrets(self, source):
        raw = read_env(source)
        plaintext = {key: raw[key] for key in SECRET_FIELDS if raw.get(key)}
        for value in plaintext.values():
            remember_secret(value)
        if not plaintext:
            return
        if self.store is not None:
            try:
                for key, value in plaintext.items():
                    if key == "ORACLE_PASSWORD" and plaintext.get("ORA_PASSWORD"):
                        continue
                    self.store.set(canonical_secret(key), value)
                # Only scrub our own .env. A previous installation's file is never modified:
                # the 5.1.1 app may still be in use and needs its credentials.
                if Path(source).resolve() == self.path.resolve():
                    write_env(source, dict.fromkeys(plaintext, ""))
                self.migrated_secrets = True
                return
            except Exception:
                self.store = None
        self.legacy_fallback.update(plaintext)

    def refresh(self):
        current = read_env(self.path)
        values = {**os.environ, **{k: v for k, v in current.items() if v is not None}}
        values.update(self._missing_ordinary(self.company_defaults, current))
        for key in SECRET_FIELDS:
            if not values.get(key):
                values[key] = self.legacy_fallback.get(key) or os.environ.get(key, "")
        if self.store is not None:
            for key in ("SOURCE_PAT_VALUE", "DEST_PAT_VALUE", "ORA_PASSWORD"):
                try:
                    secured = self.store.get(key)
                except Exception:
                    logger.warning("No se pudo consultar el almacén seguro.")
                    continue
                if secured:
                    values[key] = secured
        for key in SECRET_FIELDS:
            remember_secret(values.get(key))
        self.values = values
        return values

    def save(self, updates):
        secrets = {canonical_secret(k): v for k, v in updates.items() if k in SECRET_FIELDS and v}
        if secrets and self.store is None:
            raise RuntimeError("El almacén seguro debe estar disponible para reemplazar credenciales.")
        ordinary = {key: val for key, val in updates.items() if key not in SECRET_FIELDS}
        if ordinary or secrets:
            self._migrate_secrets(self.path)
            if self.store is None and (secrets or self.legacy_fallback and any(
                    read_env(self.path).get(key) for key in SECRET_FIELDS)):
                raise RuntimeError("El almacén seguro debe estar disponible para editar este archivo.")
            previous = {key: self.store.get(key) for key in secrets}
            written = []
            try:
                for key, value in secrets.items():
                    remember_secret(value)
                    self.store.set(key, value)
                    written.append(key)
                write_env(self.path, {**ordinary, **dict.fromkeys(
                    (key for key in SECRET_FIELDS if canonical_secret(key) in secrets), "")})
            except Exception:
                for key in reversed(written):
                    try:
                        if previous[key] is None:
                            self.store.delete(key)
                        else:
                            self.store.set(key, previous[key])
                    except Exception:
                        logger.warning("No se pudo restaurar una credencial en el almacén seguro.")
                raise
        return self.refresh()

    def public_values(self):
        fields = {field[0] for group in ENV_SCHEMA for field in group["fields"] if not field[2]}
        values = {key: self.values.get(key, "") for key in fields}
        values["ORA_USER"] = values["ORA_USER"] or self.values.get("ORACLE_USER", "")
        values["ORA_TNS_ALIAS"] = values["ORA_TNS_ALIAS"] or self.values.get("ORACLE_DSN", "")
        configured = {key: bool(self.values.get(key)) for key in SECRET_FIELDS}
        configured["ORA_PASSWORD"] |= configured["ORACLE_PASSWORD"]
        return values, configured


def current_config():
    return current_app.extensions["migrador_config"]
