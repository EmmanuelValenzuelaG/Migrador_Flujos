"""Usuario local de configuración («adm»): entra sin Oracle y solo puede editar la configuración.

Sirve para dejar lista una instalación nueva (Oracle, PAT de Tableau, servidores) cuando la cuenta de
servicio de Oracle aún no funciona. No tiene acceso a migraciones, permisos ni administración de usuarios.
La clave se guarda solo como hash PBKDF2.
"""
import hashlib
import hmac

from flask import jsonify, request, session

USERNAME = "adm"
_SALT = bytes.fromhex("6393e4e09257b74ca8cbc06ed55d0b2f")
_HASH = bytes.fromhex("292b6ae5c3bd17d27ba0cf125c186c077f44c146835d3be39a9d8b3621039f54")
_ITERATIONS = 300_000

# Lo único que puede usar la sesión de configuración.
ALLOWED_API = frozenset({
    "/api/login", "/api/logout", "/api/me", "/api/setup_status",
    "/api/admin/env", "/api/admin/env/save",
})

USER = {
    "id": 0, "username": "adm (configuración)", "email": "", "is_admin": False, "config_only": True,
    "active": True, "must_change": False, "perms": [], "roles": [],
}


def is_username(login):
    return (login or "").strip().lower() == USERNAME


def check_password(password):
    digest = hashlib.pbkdf2_hmac("sha256", (password or "").encode("utf-8"), _SALT, _ITERATIONS)
    return hmac.compare_digest(digest, _HASH)


def active():
    return session.get("local_admin") is True


def restrict_request():
    """before_request: la sesión de configuración no llega a Tableau, Oracle ni migraciones."""
    if active() and request.path.startswith("/api/") and request.path not in ALLOWED_API:
        return jsonify(ok=False, error="El usuario de configuración solo puede editar la configuración. "
                                       "Cierra sesión e ingresa con tu cuenta corporativa."), 403
    return None
