"""Clasificación centralizada de errores y auditoría técnica saneada."""
from defusedxml.ElementTree import fromstring as safe_fromstring
from datetime import datetime

from flask import jsonify, request, current_app
from werkzeug.exceptions import HTTPException
from .logging_setup import redact
from .core import (OperationConflict, logger)

ERROR_TAXONOMY_MSG = {
    "AUTH_ERROR": "Error de autenticación: token inválido o sesión expirada.",
    "PAT_INVALID": "Tableau rechazó el PAT configurado.",
    "PERMISSION_ERROR": "Permisos insuficientes para realizar esta operación.",
    "NOT_FOUND": "El recurso solicitado no existe o no está disponible.",
    "CONFLICT": "Conflicto: el permiso o dato ya existe.",
    "VALIDATION_ERROR": "Datos incompletos o inválidos en la solicitud.",
    "TABLEAU_SERVER_ERROR": "Tableau devolvió un error interno (500). Recurso omitido.",
    "TLS_ERROR": "No se pudo verificar el certificado HTTPS. Revisa la CA corporativa en el almacén de certificados del sistema.",
    "NETWORK_ERROR": "Error de conexión o DNS con el servidor de Tableau.",
    "TIMEOUT_ERROR": "La operación superó el tiempo máximo de espera.",
    "RATE_LIMIT_ERROR": "Demasiadas solicitudes a Tableau (429).",
    "PARTIAL_FAILURE": "Algunas operaciones fallaron y otras fueron exitosas.",
    "UNKNOWN_ERROR": "Error no clasificado.",
}

ERROR_TIP = {
    "AUTH_ERROR": "Reconéctate; si persiste revisa el PAT en Configuración.",
    "PAT_INVALID": "Genera un PAT nuevo en Tableau (Mi configuración de cuenta) y actualízalo en Configuración.",
    "PERMISSION_ERROR": "Verifica que el PAT/usuario tenga rol de administrador.",
    "NOT_FOUND": "Actualiza los datos; el recurso pudo moverse o eliminarse.",
    "CONFLICT": "No requiere acción: ya estaba aplicado.",
    "VALIDATION_ERROR": "Revisa la selección y los campos obligatorios.",
    "TABLEAU_SERVER_ERROR": "Reintenta más tarde; si sigue, reporta al administrador de Tableau.",
    "TLS_ERROR": "Instala la CA corporativa en el almacén del sistema y reinicia la aplicación. Para Tableau también puedes configurar TABLEAU_CA_BUNDLE.",
    "NETWORK_ERROR": "Revisa la conexión de red/VPN al servidor.",
    "TIMEOUT_ERROR": "Reintenta; el servidor pudo estar ocupado.",
    "RATE_LIMIT_ERROR": "Espera unos segundos y reintenta solo los fallidos.",
    "UNKNOWN_ERROR": "Revisa los logs técnicos para el detalle.",
}

RECOVERABLE_KINDS = {"TABLEAU_SERVER_ERROR", "NETWORK_ERROR", "TIMEOUT_ERROR", "RATE_LIMIT_ERROR"}
ERROR_HTTP_STATUS = {
    "AUTH_ERROR": 401,
    "PAT_INVALID": 401,
    "PERMISSION_ERROR": 403,
    "NOT_FOUND": 404,
    "CONFLICT": 409,
    "VALIDATION_ERROR": 400,
    "RATE_LIMIT_ERROR": 429,
    "TIMEOUT_ERROR": 504,
    "TLS_ERROR": 502,
    "NETWORK_ERROR": 503,
    "TABLEAU_SERVER_ERROR": 502,
    "PARTIAL_FAILURE": 207,
    "UNKNOWN_ERROR": 500,
}

def classify_tableau_error(exc):
    """Clasifica una excepción en la taxonomía. Devuelve {kind, http, code, summary, detail}."""
    import requests
    http = None
    code = getattr(exc, "code", None)
    summary = getattr(exc, "summary", "") or ""
    detail = getattr(exc, "detail", "") or ""
    if isinstance(code, int):
        http = code if code < 1000 else int(str(code)[:3])
    elif isinstance(code, str) and code[:3].isdigit():
        http = int(code[:3])
    if http is None and isinstance(exc, requests.exceptions.RequestException):
        resp = getattr(exc, "response", None)
        if resp is not None:
            http = getattr(resp, "status_code", None)
    if getattr(exc, "server_key", None) and http == 401:
        kind = "PAT_INVALID"
    elif isinstance(exc, OperationConflict):
        kind = "CONFLICT"
    elif isinstance(exc, (ValueError, TypeError)):
        kind = "VALIDATION_ERROR"
    elif isinstance(exc, requests.exceptions.Timeout):
        kind = "TIMEOUT_ERROR"
    elif isinstance(exc, requests.exceptions.SSLError):
        kind = "TLS_ERROR"
    elif isinstance(exc, requests.exceptions.ConnectionError):
        kind = "NETWORK_ERROR"
    elif http == 401:
        kind = "AUTH_ERROR"
    elif http == 403:
        kind = "PERMISSION_ERROR"
    elif http == 404:
        kind = "NOT_FOUND"
    elif http == 409:
        kind = "CONFLICT"
    elif http == 429:
        kind = "RATE_LIMIT_ERROR"
    elif http == 400:
        kind = "VALIDATION_ERROR"
    elif http and 500 <= http <= 599:
        kind = "TABLEAU_SERVER_ERROR"
    else:
        kind = "UNKNOWN_ERROR"
    if not detail and getattr(exc, "content", None):
        try:
            root = safe_fromstring(exc.content)
            detail = next((x.text or "" for x in root.iter() if x.tag.endswith("detail")), "")
            summary = summary or next((x.text or "" for x in root.iter() if x.tag.endswith("summary")), "")
        except Exception:
            detail = str(exc.content)[:2000]
    return {"kind": kind, "http": http, "code": code,
            "summary": summary or str(exc), "detail": detail}

def _friendly_error(info, resource=""):
    base = ERROR_TAXONOMY_MSG.get(info["kind"], info["kind"])
    if resource:
        return f'{base} — "{resource}"'
    return base

def error_http_status(info, default=500):
    """Código HTTP estable para el frontend, sin propagar códigos internos de Tableau."""
    return ERROR_HTTP_STATUS.get((info or {}).get("kind"), default)

def api_error(exc, resource="", **extra):
    """Normaliza una excepción al contrato JSON común de la SPA."""
    info = classify_tableau_error(exc)
    payload = {
        "ok": False,
        "error_kind": info["kind"],
        "error": str(exc) if info["kind"] in ("VALIDATION_ERROR", "PAT_INVALID")
                 else _friendly_error(info, resource),
        "recoverable": info["kind"] in RECOVERABLE_KINDS,
        "recommendation": ERROR_TIP.get(info["kind"], ERROR_TIP["UNKNOWN_ERROR"]),
    }
    payload.update(extra)
    return payload, error_http_status(info)

def _sanitize(text):
    return redact(text) if text is not None else None


def _safe_json(value):
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {key: _safe_json(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_safe_json(item) for item in value]
    return value


def _tech_log(**kw):
    """Log técnico saneado, una línea con formato 'ts | k=v | ...'. Nunca registra tokens."""
    fields = {"ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    fields.update(kw)
    line = " | ".join(f"{k}={_sanitize(v)}" for k, v in fields.items() if v is not None)
    logger.info(line)

def _security_headers(response):
    """Cabeceras defensivas sin modificar los contratos JSON existentes."""
    if response.is_json:
        payload = response.get_json()
        if isinstance(payload, dict):
            response.set_data(current_app.json.dumps(_safe_json(payload)))
    if response.status_code == 401 and response.is_json and response.get_json().get("auth") is False:
        response.headers["X-App-Session-Expired"] = "1"
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if request.path.startswith("/api/") or (response.content_type and "text/html" in response.content_type):
        response.headers.setdefault("Cache-Control", "no-store")
    return response

def _payload_too_large(_exc):
    return jsonify({"ok": False, "error_kind": "VALIDATION_ERROR",
                    "error": "La solicitud supera el tamaño máximo permitido."}), 413

def _unhandled_error(exc):
    if isinstance(exc, HTTPException) and exc.code < 500:
        return exc
    original = getattr(exc, "original_exception", None) or exc
    logger.error("Error interno no controlado",
                 exc_info=(type(original), original, original.__traceback__))
    return jsonify({"ok": False, "error_kind": "UNKNOWN_ERROR",
                    "error": "Ocurrió un error interno. Revisa la bitácora técnica."}), 500
