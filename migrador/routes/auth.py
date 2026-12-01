from flask import Blueprint
import threading
import time
from flask import jsonify, redirect, render_template, request, session
from ..core import MODULES, logger
from ..auth import current_user, invalidate_user_cache, verify_credentials

bp = Blueprint("auth", __name__)

_LOGIN_ATTEMPTS = {}
_LOGIN_LOCK = threading.Lock()

def _login_rate_limited(ip):
    now = time.time()
    with _LOGIN_LOCK:
        attempts = [x for x in _LOGIN_ATTEMPTS.get(ip, []) if now - x < 300]
        _LOGIN_ATTEMPTS[ip] = attempts
        return len(attempts) >= 5



def _record_login_failure(ip):
    with _LOGIN_LOCK:
        _LOGIN_ATTEMPTS.setdefault(ip, []).append(time.time())



@bp.route("/login")
def login_page():
    if current_user():
        return redirect("/")
    return render_template("login.html")



@bp.route("/api/setup_status")
def api_setup_status():
    """Sin sesión: solo indica si falta configurar Oracle (para ofrecer la importación)."""
    from ..auth import ORA
    return jsonify({"ok": True, "oracle_configured": bool(ORA.get("dsn") and ORA.get("user"))})



@bp.route("/api/login", methods=["POST"])
def api_login():
    data = request.json or {}
    login = (data.get("username", "") or "").strip()
    password = data.get("password", "") or ""
    client_ip = request.remote_addr or "local"
    if _login_rate_limited(client_ip):
        return jsonify({"ok": False, "error_kind": "RATE_LIMIT_ERROR",
                        "error": "Demasiados intentos. Espera cinco minutos."}), 429
    if not login or not password:
        return jsonify({"ok": False, "error": "Ingresa tu correo y clave."}), 400
    from .. import local_admin
    if local_admin.is_username(login):
        # Usuario local de configuración: no consulta Oracle (sirve justamente cuando Oracle no funciona).
        if not local_admin.check_password(password):
            _record_login_failure(client_ip)
            return jsonify({"ok": False, "error": "Correo o clave incorrectos."}), 401
        with _LOGIN_LOCK:
            _LOGIN_ATTEMPTS.pop(client_ip, None)
        session.clear()
        session["local_admin"] = True
        session.permanent = True
        logger.warning("Ingreso con el usuario local de configuración (adm).")
        return jsonify({"ok": True, "user": current_user()})
    try:
        row = verify_credentials(login, password)
    except Exception as exc:
        from ..auth import ORA
        from ..oracle_errors import describe_oracle_error
        kind, message = describe_oracle_error(exc, ORA.get("dsn", ""))
        logger.exception("Error login Oracle (%s)", kind)
        return jsonify({"ok": False, "error_kind": kind, "error": message}), 503
    if not row:
        _record_login_failure(client_ip)
        return jsonify({"ok": False, "error": "Correo o clave incorrectos."}), 401
    with _LOGIN_LOCK:
        _LOGIN_ATTEMPTS.pop(client_ip, None)
    session.clear()
    session["uid"] = int(row["id"])
    session.permanent = True
    invalidate_user_cache(int(row["id"]))   # sesión nueva → datos frescos
    return jsonify({"ok": True, "user": current_user()})



@bp.route("/api/logout", methods=["POST"])
def api_logout():
    uid = session.get("uid")
    session.clear()
    if uid:
        invalidate_user_cache(uid)
    return jsonify({"ok": True})



@bp.route("/api/me")
def api_me():
    u = current_user()
    if not u:
        return jsonify({"ok": False, "auth": False}), 401
    return jsonify({"ok": True, "user": u, "modules": MODULES})
