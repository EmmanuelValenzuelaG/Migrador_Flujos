"""Clasificación centralizada de errores y auditoría técnica saneada."""
import logging
import os
import xml.etree.ElementTree as ET
from defusedxml.ElementTree import fromstring as safe_fromstring, parse as safe_parse
from datetime import datetime
from logging.handlers import RotatingFileHandler

from flask import jsonify, request
from .core import (OperationConflict, CONFIG, app, data_path, logger)

ERROR_TAXONOMY_MSG = {
    "AUTH_ERROR": "Error de autenticación: token inválido o sesión expirada.",
    "PERMISSION_ERROR": "Permisos insuficientes para realizar esta operación.",
    "NOT_FOUND": "El recurso solicitado no existe o no está disponible.",
    "CONFLICT": "Conflicto: el permiso o dato ya existe.",
    "VALIDATION_ERROR": "Datos incompletos o inválidos en la solicitud.",
    "TABLEAU_SERVER_ERROR": "Tableau devolvió un error interno (500). Recurso omitido.",
    "TLS_ERROR": "No se pudo verificar el certificado HTTPS de Tableau. Revisa la CA corporativa o los certificados de Windows.",
    "NETWORK_ERROR": "Error de conexión o DNS con el servidor de Tableau.",
    "TIMEOUT_ERROR": "La operación superó el tiempo máximo de espera.",
    "RATE_LIMIT_ERROR": "Demasiadas solicitudes a Tableau (429).",
    "PARTIAL_FAILURE": "Algunas operaciones fallaron y otras fueron exitosas.",
    "UNKNOWN_ERROR": "Error no clasificado.",
}

ERROR_TIP = {
    "AUTH_ERROR": "Reconéctate; si persiste revisa el PAT en Configuración.",
    "PERMISSION_ERROR": "Verifica que el PAT/usuario tenga rol de administrador.",
    "NOT_FOUND": "Actualiza los datos; el recurso pudo moverse o eliminarse.",
    "CONFLICT": "No requiere acción: ya estaba aplicado.",
    "VALIDATION_ERROR": "Revisa la selección y los campos obligatorios.",
    "TABLEAU_SERVER_ERROR": "Reintenta más tarde; si sigue, reporta al administrador de Tableau.",
    "TLS_ERROR": "Configura TABLEAU_CA_BUNDLE con el PEM corporativo o instala la CA en Windows. Reinicia la aplicación.",
    "NETWORK_ERROR": "Revisa la conexión de red/VPN al servidor.",
    "TIMEOUT_ERROR": "Reintenta; el servidor pudo estar ocupado.",
    "RATE_LIMIT_ERROR": "Espera unos segundos y reintenta solo los fallidos.",
    "UNKNOWN_ERROR": "Revisa los logs técnicos para el detalle.",
}

RECOVERABLE_KINDS = {"TABLEAU_SERVER_ERROR", "NETWORK_ERROR", "TIMEOUT_ERROR", "RATE_LIMIT_ERROR"}
ERROR_HTTP_STATUS = {
    "AUTH_ERROR": 401,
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
    if isinstance(exc, OperationConflict):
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
        "error": str(exc) if info["kind"] == "VALIDATION_ERROR" else _friendly_error(info, resource),
        "recoverable": info["kind"] in RECOVERABLE_KINDS,
        "recommendation": ERROR_TIP.get(info["kind"], ERROR_TIP["UNKNOWN_ERROR"]),
    }
    payload.update(extra)
    return payload, error_http_status(info)

_tech_logger = None

def _get_tech_logger():
    global _tech_logger
    if _tech_logger is None:
        lg = logging.getLogger("tableau.tech")
        lg.setLevel(logging.INFO)
        lg.propagate = False
        try:
            h = RotatingFileHandler(data_path("tech.log"),
                                    maxBytes=2_000_000, backupCount=3, encoding="utf-8")
            h.setFormatter(logging.Formatter("%(message)s"))
            lg.addHandler(h)
        except Exception:
            pass
        _tech_logger = lg
    return _tech_logger

def _sanitize(text):
    """Oculta secretos (PATs, password Oracle) antes de registrar."""
    if text is None:
        return None
    t = str(text)
    for secret in (CONFIG.get("SOURCE_PAT_VALUE"), CONFIG.get("DEST_PAT_VALUE"),
                   os.environ.get("ORA_PASSWORD"), os.environ.get("ORACLE_PASSWORD")):
        if secret and len(str(secret)) > 3:
            t = t.replace(str(secret), "***")
    return t

def _tech_log(**kw):
    """Log técnico saneado, una línea con formato 'ts | k=v | ...'. Nunca registra tokens."""
    fields = {"ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    fields.update(kw)
    line = " | ".join(f"{k}={_sanitize(v)}" for k, v in fields.items() if v is not None)
    try:
        _get_tech_logger().info(line)
    except Exception:
        pass

@app.after_request
def _security_headers(response):
    """Cabeceras defensivas sin modificar los contratos JSON existentes."""
    if response.status_code == 401 and response.is_json and response.get_json().get("auth") is False:
        response.headers["X-App-Session-Expired"] = "1"
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if request.path.startswith("/api/") or (response.content_type and "text/html" in response.content_type):
        response.headers.setdefault("Cache-Control", "no-store")
    return response

@app.errorhandler(413)
def _payload_too_large(_exc):
    return jsonify({"ok": False, "error_kind": "VALIDATION_ERROR",
                    "error": "La solicitud supera el tamaño máximo permitido."}), 413

@app.errorhandler(500)
def _unhandled_500(exc):
    logger.exception("Error interno no controlado", exc_info=exc)
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "error_kind": "UNKNOWN_ERROR",
                        "error": "Ocurrió un error interno. Revisa la bitácora técnica."}), 500
    return "Error interno", 500
