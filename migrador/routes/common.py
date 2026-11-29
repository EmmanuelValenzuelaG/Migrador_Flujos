from flask import jsonify
from ..errors import api_error

def _json_error(exc, resource=""):
    """Respuesta de error uniforme para todos los controladores de la SPA."""
    payload, status = api_error(exc, resource)
    return jsonify(payload), status
