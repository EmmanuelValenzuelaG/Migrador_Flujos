"""Preferencias personales persistentes; no cambia el esquema de Oracle."""
import os
import sqlite3
from contextlib import contextmanager

from flask import Blueprint, current_app, jsonify, request
from .core import data_path, logger
from .auth import current_user, login_required

bp = Blueprint("preferences", __name__)
THEMES = frozenset(('light', 'dark'))


@contextmanager
def _database():
    path = current_app.config.get('PREFERENCES_DB_PATH') or data_path('user_preferences.sqlite3')
    connection = sqlite3.connect(path, timeout=10)
    try:
        if os.name != 'nt':
            os.chmod(path, 0o600)
        connection.execute('CREATE TABLE IF NOT EXISTS user_preferences ('
                           'user_id INTEGER PRIMARY KEY, theme TEXT NOT NULL '
                           'CHECK(theme IN (\'light\', \'dark\')))')
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def read_theme(user_id):
    with _database() as connection:
        row = connection.execute('SELECT theme FROM user_preferences WHERE user_id = ?', (int(user_id),)).fetchone()
    return row[0] if row and row[0] in THEMES else 'light'


def write_theme(user_id, theme):
    if theme not in THEMES:
        raise ValueError('Tema inválido.')
    with _database() as connection:
        connection.execute('INSERT INTO user_preferences (user_id, theme) VALUES (?, ?) '
                           'ON CONFLICT(user_id) DO UPDATE SET theme=excluded.theme', (int(user_id), theme))


@bp.route('/api/preferences', methods=['GET', 'POST'])
@login_required
def api_preferences():
    # La identidad siempre proviene de la sesión Oracle validada, nunca del body.
    user_id = current_user()['id']
    try:
        if request.method == 'POST':
            body = request.get_json()
            if not isinstance(body, dict) or set(body) != {'theme'} or not isinstance(body['theme'], str) or body['theme'] not in THEMES:
                return jsonify(ok=False, error='Selecciona un tema válido: claro u oscuro.'), 400
            write_theme(user_id, body['theme'])
        return jsonify(ok=True, theme=read_theme(user_id))
    except (OSError, sqlite3.Error):
        logger.exception('No se pudo leer o guardar la preferencia visual del usuario.')
        return jsonify(ok=False, error='No se pudo guardar o leer el tema. Revisa los permisos de la carpeta data.'), 503


@bp.app_context_processor
def _initial_theme():
    if request.path != '/':
        return {}
    user = current_user()
    if not user:
        return {}
    try:
        return {'user_theme': read_theme(user['id'])}
    except (OSError, sqlite3.Error):
        logger.warning('No se pudo cargar el tema inicial; se usará el tema claro.')
        return {'user_theme': 'light'}
