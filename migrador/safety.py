"""Validación HTTP y aprobación temporal de una simulación del mismo payload."""
import hashlib
import json
import secrets
import sqlite3
import time
from urllib.parse import urlsplit
from flask import g, jsonify, request, session
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from werkzeug.exceptions import BadRequest, UnsupportedMediaType
from .core import app, CONFIG, data_path

MIGRATIONS = {'/api/migrate', '/api/ds/migrate', '/api/wb/migrate', '/api/patch_display_settings'}

def _fingerprint(data):
    payload = {k: v for k, v in data.items() if k not in ('dry_run', 'simulation_token')}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()

def _serializer():
    return URLSafeTimedSerializer(app.secret_key, salt='migration-preflight-v1')

def _invalid(message, status=400):
    return jsonify(ok=False, error_kind='VALIDATION_ERROR', error=message), status

@app.before_request
def validate_request():
    if not request.path.startswith('/api/') or request.method not in ('POST', 'PUT', 'DELETE', 'PATCH'):
        return
    origin = request.headers.get('Origin')
    if origin and urlsplit(origin).netloc != request.host:
        return _invalid('Origen de solicitud no permitido.', 403)
    if request.headers.get('Sec-Fetch-Site') == 'cross-site':
        return _invalid('Solicitud entre sitios no permitida.', 403)
    try:
        data = request.get_json()
    except (BadRequest, UnsupportedMediaType):
        return _invalid('Se requiere un objeto JSON válido.')
    if not isinstance(data, dict):
        return _invalid('El cuerpo JSON debe ser un objeto.')
    strings = ('username', 'password', 'flow', 'id', 'kind', 'dest_project', 'output_project', 'note', 'q', 'source', 'server', 'schedule_id', 'content_id', 'content_type')
    for key in strings:
        if key in data and not isinstance(data[key], str):
            return _invalid(f'{key} debe ser texto.')
    for key in ('cloud', 'display_settings', 'good_settings', 'display_settings_json'):
        if key in data and data[key] is not None and not isinstance(data[key], dict):
            return _invalid(f'{key} debe ser un objeto.')
    for key in ('dry_run', 'force', 'admin', 'fix_display_settings', 'copy_groups'):
        if key in data and not isinstance(data[key], bool):
            return _invalid(f'{key} debe ser booleano.')
    for key in ('viewers', 'modules', 'excel_replacements', 'ds_rebind', 'wb_rebind', 'targets', 'only'):
        if key in data and not isinstance(data[key], list):
            return _invalid(f'{key} debe ser una lista.')
    for key in ('excel_replacements', 'ds_rebind', 'wb_rebind'):
        if any(not isinstance(x, dict) for x in data.get(key, [])):
            return _invalid(f'Los elementos de {key} deben ser objetos.')
    if any(not isinstance(x, str) for k in ('viewers', 'targets', 'only', 'modules') for x in data.get(k, [])):
        return _invalid('Los identificadores de usuarios deben ser texto.')
    if 'filter_perms' in data and (not isinstance(data['filter_perms'], dict) or any(
            not isinstance(v, list) or any(not isinstance(x, str) for x in v) for v in data['filter_perms'].values())):
        return _invalid('filter_perms debe contener listas de identificadores.')
    if request.path == '/api/patch_display_settings' and 'flow' not in data:
        return
    if request.path not in MIGRATIONS:
        return
    if not session.get('uid'):
        return # La autorización del endpoint devuelve 401.
    for key in (('flow', 'dest_project', 'output_project') if request.path in ('/api/migrate', '/api/patch_display_settings') else ('id', 'dest_project')):
        if not data.get(key, '').strip():
            return _invalid(f'Falta {key}.')
    binding = {'uid': session['uid'], 'path': request.path, 'payload': _fingerprint(data), 'config': _fingerprint(CONFIG)}
    g.simulation_binding = binding
    if not data.get('dry_run', False):
        try:
            token = data.get('simulation_token')
            decoded = _serializer().loads(token, max_age=600) if isinstance(token, str) else {}
            if {k: v for k, v in decoded.items() if k != 'nonce'} != binding:
                return _invalid('Debes simular estos mismos parámetros antes de publicar.', 409)
            with sqlite3.connect(data_path('operations.sqlite3'), timeout=10) as db:
                db.execute('CREATE TABLE IF NOT EXISTS consumed (token TEXT PRIMARY KEY, expires REAL NOT NULL)')
                db.execute('DELETE FROM consumed WHERE expires < ?', (time.time(),))
                try:
                    db.execute('INSERT INTO consumed VALUES (?, ?)', (hashlib.sha256(token.encode()).hexdigest(), time.time() + 660))
                except sqlite3.IntegrityError:
                    return _invalid('Esta publicación ya fue enviada. Comprueba su resultado antes de simular nuevamente.', 409)
        except (BadSignature, SignatureExpired):
            return _invalid('La simulación venció o es inválida. Simula nuevamente.', 409)

@app.after_request
def attach_simulation(response):
    if request.path in MIGRATIONS and response.is_json and response.status_code < 300:
        payload = response.get_json()
        if payload.get('ok') and payload.get('dry_run') and hasattr(g, 'simulation_binding'):
            payload['simulation_token'] = _serializer().dumps({**g.simulation_binding, 'nonce': secrets.token_hex(16)})
            response.set_data(app.json.dumps(payload))
    return response
