"""Autenticación Oracle, sesiones y autorización por roles."""
import functools
import threading
import time

import bcrypt
import oracledb
from flask import g, jsonify, session
from .core import (CONFIG, MODULE_KEYS, logger, state)
from .tableau import _tb_reset

ORA = {"user": "", "password": "", "dsn": "", "tns_admin": "",
       "login_field": "EMAIL", "admin_role_ids": {"224"}}
ADMIN_ROLE_ID = "224"
MODULE_ROLE_ID = {"migracion": "225", "fuentes": "226", "libros": "227"}

_ora_pool = None

_ora_lock = threading.Lock()

def _ora_pool_get():
    global _ora_pool
    if not ORA["dsn"]:
        raise RuntimeError("Oracle no configurado (define ORACLE_USER/ORACLE_PASSWORD/ORACLE_DSN en el .env).")
    with _ora_lock:
        if _ora_pool is None:
            pool_max = max(2, min(16, int(CONFIG["ORA_POOL_MAX"])))
            _ora_pool = oracledb.create_pool(
                user=ORA["user"], password=ORA["password"], dsn=ORA["dsn"],
                min=1, max=pool_max, increment=1,
                ping_interval=30, ping_timeout=5_000, timeout=60,
                getmode=oracledb.POOL_GETMODE_TIMEDWAIT, wait_timeout=10_000,
                tcp_connect_timeout=10, retry_count=0,
                config_dir=ORA["tns_admin"] or None)
            logger.info("Pool Oracle creado (dsn=%s).", ORA["dsn"])
        return _ora_pool


_DISCONNECT_CODES = ("DPY-4011", "ORA-03113", "ORA-03114", "DPY-1001")


def close_oracle_pool(expected=None):
    global _ora_pool
    with _ora_lock:
        if expected is not None and _ora_pool is not expected:
            return
        pool, _ora_pool = _ora_pool, None
    if pool is not None:
        try:
            pool.close(force=True)
        except Exception:
            logger.warning("Oracle no confirmó el cierre del pool.")


def _oracle_call(action, *, write=False):
    for attempt in range(2):
        pool = connection = None
        committing = False
        try:
            pool = _ora_pool_get()
            connection = pool.acquire()
            connection.call_timeout = 30_000
            result = action(connection)
            if write:
                committing = True
                connection.commit()
            return result
        except Exception as exc:
            if write and connection is not None:
                try:
                    connection.rollback()
                except Exception:
                    logger.warning("Oracle no confirmó la reversión de la transacción.")
            if not any(code in str(exc) for code in _DISCONNECT_CODES):
                raise
            if pool is not None:
                close_oracle_pool(expected=pool)
            if attempt or committing:
                raise
            logger.warning("Conexión Oracle perdida. Renovando el pool.")
        finally:
            if connection is not None:
                try:
                    pool.release(connection)
                except Exception:
                    # El pool desconectado puede haber cerrado la conexión.
                    logger.debug("Oracle no pudo liberar una conexión cerrada.")


def ora_query(sql, params=None, one=False):
    def query(connection):
        with connection.cursor() as cur:
            cur.execute(sql, params or {})
            cols = [d[0].lower() for d in cur.description] if cur.description else []
            rows = [dict(zip(cols, row)) for row in cur.fetchall()]
        return (rows[0] if rows else None) if one else rows

    return _oracle_call(query)

def _is_active(status):
    """Activo si STATUS es nulo o 1 (0 = inactivo)."""
    return status is None or str(status).strip() in ("", "1")

def _user_roles(user_id):
    rows = ora_query("SELECT ROLE_ID, STATUS FROM WEB_NODE.USER_ROLES WHERE USER_ID = :id",
                     {"id": user_id})
    return [str(int(r["role_id"])) for r in rows if r.get("role_id") is not None and _is_active(r.get("status"))]

def perms_for_roles(role_ids):
    rs = set(str(r) for r in role_ids)
    admin = bool(rs & ORA["admin_role_ids"])
    mods = set(mod for mod, rid in MODULE_ROLE_ID.items() if str(rid) in rs)
    if admin:
        mods = set(MODULE_KEYS)
    return sorted(mods), admin

def ora_transaction(statements):
    """Ejecuta DML en una transacción. Un commit incierto se informa al llamador."""
    statements = tuple(statements)

    def execute(connection):
        with connection.cursor() as cur:
            for sql, params in statements:
                cur.execute(sql, params or {})

    return _oracle_call(execute, write=True)


def verify_credentials(login, password):
    field = ORA["login_field"]
    row = ora_query(
        f"SELECT ID, NAME, EMAIL, PASSWORD, STATUS FROM WEB_NODE.USERS "
        f"WHERE UPPER({field}) = UPPER(:v)", {"v": login}, one=True)
    if not row or not _is_active(row.get("status")):
        return None
    pw = row.get("password") or ""
    try:
        if not bcrypt.checkpw(str(password).encode("utf-8"), str(pw).encode("utf-8")):
            return None
    except Exception:
        return None
    return row

def _load_user_from_oracle(uid):
    """Las 2 consultas Oracle reales (USERS + USER_ROLES) para un uid."""
    row = ora_query("SELECT ID, NAME, EMAIL, STATUS FROM WEB_NODE.USERS WHERE ID = :id",
                    {"id": uid}, one=True)
    if not row or not _is_active(row.get("status")):
        return None
    roles = _user_roles(uid)
    perms, admin = perms_for_roles(roles)
    return {
        "id": int(row["id"]), "username": row.get("name") or row.get("email"),
        "email": row.get("email"), "is_admin": admin, "active": True,
        "must_change": False, "perms": perms, "roles": roles,
    }


# Caché de usuario: evita golpear Oracle en CADA request (los decoradores + los handlers
# llamaban current_user() 2-4 veces por petición = 4-8 round-trips a pf5010). Ahora hay
# memo por-request (flask.g) + caché TTL corta por uid.
_USER_CACHE = {}          # uid -> (expira_ts, data)
_USER_CACHE_TTL = 45      # segundos (roles/estado casi nunca cambian dentro de una sesión)
_USER_LOCK = threading.Lock()


def invalidate_user_cache(uid=None):
    """Limpia la caché de usuario (al hacer login/logout o cambiar roles)."""
    with _USER_LOCK:
        if uid is None:
            _USER_CACHE.clear()
        else:
            _USER_CACHE.pop(uid, None)


def current_user():
    if session.get("local_admin") is True:
        from .local_admin import USER
        return dict(USER)
    uid = session.get("uid")
    if not uid:
        return None
    # 1) Memo por request: si ya se resolvió en esta misma petición, reutiliza (0 consultas).
    if getattr(g, "_cur_uid", None) == uid:
        return g._cur_user
    # 2) Caché TTL por uid: no consulta Oracle si es reciente.
    now = time.time()
    with _USER_LOCK:
        hit = _USER_CACHE.get(uid)
    if hit and hit[0] > now:
        data = hit[1]
    else:
        data = _load_user_from_oracle(uid)
        if data is not None:
            with _USER_LOCK:
                _USER_CACHE[uid] = (now + _USER_CACHE_TTL, data)
    g._cur_uid = uid
    g._cur_user = data
    return data

def login_required(fn):
    @functools.wraps(fn)
    def wrap(*a, **kw):
        if not current_user():
            return jsonify({"ok": False, "error": "No autenticado.", "auth": False}), 401
        return fn(*a, **kw)
    return wrap

def require_module(mod):
    def deco(fn):
        @functools.wraps(fn)
        def wrap(*a, **kw):
            u = current_user()
            if not u:
                return jsonify({"ok": False, "error": "No autenticado.", "auth": False}), 401
            if not (u["is_admin"] or mod in u["perms"]):
                return jsonify({"ok": False, "error": f"Sin permiso para el módulo '{mod}'."}), 403
            return fn(*a, **kw)
        return wrap
    return deco

def require_admin(fn):
    @functools.wraps(fn)
    def wrap(*a, **kw):
        u = current_user()
        if not u:
            return jsonify({"ok": False, "error": "No autenticado.", "auth": False}), 401
        if not u["is_admin"]:
            return jsonify({"ok": False, "error": "Requiere administrador."}), 403
        return fn(*a, **kw)
    return wrap

def require_config_admin(fn):
    """Administrador de la app o usuario local de configuración (adm)."""
    @functools.wraps(fn)
    def wrap(*a, **kw):
        u = current_user()
        if not u:
            return jsonify({"ok": False, "error": "No autenticado.", "auth": False}), 401
        if not (u["is_admin"] or u.get("config_only")):
            return jsonify({"ok": False, "error": "Requiere administrador."}), 403
        return fn(*a, **kw)
    return wrap

def _reload_runtime_config(values, *, reset=True):
    """Aplica parámetros al proceso y renueva conexiones cuando se editan."""
    global ADMIN_ROLE_ID
    from .config import service_config

    g = values.get
    config = service_config(values)
    for prefix in ("SOURCE", "DEST"):
        key = f"{prefix}_SERVER"
        config[key] = config[key].rstrip("/")
    graph_changed = any(CONFIG[key] != config[key] for key in ("GRAPH_CLIENT_ID", "GRAPH_TENANT_ID"))
    CONFIG.update(config)
    ORA.update(
        user=(g("ORA_USER") or g("ORACLE_USER") or "").strip(),
        password=(g("ORA_PASSWORD") or g("ORACLE_PASSWORD") or "").strip(),
        dsn=(g("ORA_TNS_ALIAS") or g("ORACLE_DSN") or "").strip(),
        tns_admin=(g("TNS_ADMIN") or "").strip(),
        login_field=(g("ORACLE_LOGIN_FIELD") or "EMAIL").strip().upper(),
    )
    if ORA["login_field"] not in ("NAME", "EMAIL"):
        ORA["login_field"] = "EMAIL"
    ADMIN_ROLE_ID = (g("ROLE_ADMIN") or "224").strip()
    MODULE_ROLE_ID.update(
        migracion=(g("ROLE_MIGRACION") or "225").strip(),
        fuentes=(g("ROLE_FUENTES") or "226").strip(),
        libros=(g("ROLE_LIBROS") or "227").strip(),
    )
    ORA["admin_role_ids"] = {ADMIN_ROLE_ID} | {
        role.strip() for role in (g("ORACLE_ADMIN_ROLE_IDS") or "").split(",") if role.strip()
    }
    if reset:
        close_oracle_pool()
        from .scheduler import sched_state
        if graph_changed:
            from .config import current_config
            from .graph import configure_graph_cache
            configure_graph_cache(current_config().store)
        sched_state["connected"] = False
        _tb_reset("source")
        _tb_reset("dest")
        state["connected"] = False
        invalidate_user_cache()
