"""Autenticación Oracle, sesiones y autorización por roles."""
import functools
import json
import os
import secrets
import threading
import time

import bcrypt
import oracledb
from flask import jsonify, session
from .core import (CONFIG, MODULE_KEYS, app, data_path, exe_dir, logger, state)
from .tableau import _tb_reset

ORA = {
    # Easy Connect (host:puerto/servicio) o alias de tnsnames. Acepta ORA_* o ORACLE_*.
    "user":     (os.environ.get("ORA_USER") or os.environ.get("ORACLE_USER") or "").strip(),
    "password": (os.environ.get("ORA_PASSWORD") or os.environ.get("ORACLE_PASSWORD") or "").strip(),
    "dsn":      (os.environ.get("ORA_TNS_ALIAS") or os.environ.get("ORACLE_DSN") or "").strip(),
    "tns_admin": os.environ.get("TNS_ADMIN", "").strip(),
    "login_field": (os.environ.get("ORACLE_LOGIN_FIELD", "EMAIL").strip().upper() or "EMAIL"),
    "admin_role_ids": set(x.strip() for x in os.environ.get("ORACLE_ADMIN_ROLE_IDS", "").split(",") if x.strip()),
}

if ORA["tns_admin"]:
    os.environ["TNS_ADMIN"] = ORA["tns_admin"]

if ORA["login_field"] not in ("NAME", "EMAIL"):
    ORA["login_field"] = "EMAIL"

ADMIN_ROLE_ID = (os.environ.get("ROLE_ADMIN") or "224").strip()

MODULE_ROLE_ID = {
    "migracion": (os.environ.get("ROLE_MIGRACION") or "225").strip(),
    "fuentes":   (os.environ.get("ROLE_FUENTES")   or "226").strip(),
    "libros":    (os.environ.get("ROLE_LIBROS")    or "227").strip(),
}

ROLE_ID_MODULE = {v: k for k, v in MODULE_ROLE_ID.items()}   # inverso

ORA["admin_role_ids"].add(ADMIN_ROLE_ID)

ROLE_MAP_PATH = data_path("role_modules.json")

def _secret_key():
    p = data_path("secret.key")
    if os.path.isfile(p):
        try:
            with open(p, "r", encoding="utf-8") as handle:
                value = handle.read().strip()
            if len(value) >= 64:
                return value
        except Exception:
            pass
    k = secrets.token_hex(32)
    try:
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(k)
        os.chmod(p, 0o600)
    except Exception:
        pass
    return k

_ora_pool = None

_ora_lock = threading.Lock()

def _ora_pool_get():
    global _ora_pool
    if not ORA["dsn"]:
        raise RuntimeError("Oracle no configurado (define ORACLE_USER/ORACLE_PASSWORD/ORACLE_DSN en el .env).")
    if _ora_pool is None:
        with _ora_lock:
            if _ora_pool is None:
                pool_max = max(2, min(16, int(os.environ.get("ORA_POOL_MAX", "8"))))
                _ora_pool = oracledb.create_pool(
                    user=ORA["user"], password=ORA["password"], dsn=ORA["dsn"],
                    min=1, max=pool_max, increment=1,
                    ping_interval=60, timeout=60, wait_timeout=10_000)
                logger.info("Pool Oracle creado (dsn=%s).", ORA["dsn"])
    return _ora_pool

def ora_query(sql, params=None, one=False):
    pool = _ora_pool_get()
    con = pool.acquire()
    try:
        with con.cursor() as cur:
            cur.execute(sql, params or {})
            cols = [d[0].lower() for d in cur.description] if cur.description else []
            rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    finally:
        pool.release(con)
    if one:
        return rows[0] if rows else None
    return rows

def load_role_map():
    if os.path.isfile(ROLE_MAP_PATH):
        try:
            return json.load(open(ROLE_MAP_PATH, encoding="utf-8"))
        except Exception:
            pass
    return {}

def save_role_map(m):
    json.dump(m, open(ROLE_MAP_PATH, "w", encoding="utf-8"), indent=2, ensure_ascii=False)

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

def ora_exec(sql, params=None):
    """Ejecuta DML (INSERT/UPDATE) y hace commit."""
    pool = _ora_pool_get()
    con = pool.acquire()
    try:
        with con.cursor() as cur:
            cur.execute(sql, params or {})
        con.commit()
    finally:
        pool.release(con)

def ora_transaction(statements):
    """Ejecuta varias sentencias como una sola unidad: commit total o rollback total."""
    pool = _ora_pool_get()
    con = pool.acquire()
    try:
        with con.cursor() as cur:
            for sql, params in statements:
                cur.execute(sql, params or {})
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        pool.release(con)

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
    try:
        row = ora_query("SELECT ID, NAME, EMAIL, STATUS FROM WEB_NODE.USERS WHERE ID = :id",
                        {"id": uid}, one=True)
    except Exception:
        return None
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
    uid = session.get("uid")
    if not uid:
        return None
    # 1) Memo por request: si ya se resolvió en esta misma petición, reutiliza (0 consultas).
    try:
        from flask import g
        if getattr(g, "_cur_uid", None) == uid:
            return g._cur_user
    except Exception:
        g = None
    # 2) Caché TTL por uid: no consulta Oracle si es reciente.
    now = time.time()
    with _USER_LOCK:
        hit = _USER_CACHE.get(uid)
    if hit and hit[0] > now:
        data = hit[1]
    else:
        data = _load_user_from_oracle(uid)
        with _USER_LOCK:
            _USER_CACHE[uid] = (now + _USER_CACHE_TTL, data)
    if g is not None:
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

app.secret_key = _secret_key()

ENV_PATH = os.path.join(exe_dir(), ".env")

ENV_SCHEMA = [
    {"group": "Tableau — Origen (Test)", "fields": [
        ["SOURCE_SERVER", "Servidor (URL)", False],
        ["SOURCE_SITE", "Site", False],
        ["SOURCE_PAT_NAME", "PAT — nombre", False],
        ["SOURCE_PAT_VALUE", "PAT — valor", True],
    ]},
    {"group": "Tableau — Destino (Producción)", "fields": [
        ["DEST_SERVER", "Servidor (URL)", False],
        ["DEST_SITE", "Site", False],
        ["DEST_PAT_NAME", "PAT — nombre", False],
        ["DEST_PAT_VALUE", "PAT — valor", True],
    ]},
    {"group": "TLS y Microsoft Graph", "fields": [
        ["TABLEAU_CA_BUNDLE", "Archivo PEM de CA corporativa (vacío: confianza del sistema)", False],
        ["GRAPH_CLIENT_ID", "Microsoft Graph Client ID", False],
        ["GRAPH_TENANT_ID", "Microsoft Graph Tenant ID", False],
    ]},
    {"group": "Proyectos y hosts", "fields": [
        ["DEST_PROJECT", "Proyecto del flujo", False],
        ["OUTPUT_PROJECT", "Proyecto de salidas", False],
        ["SOURCE_HOST", "Host origen (remapeo)", False],
        ["DEST_HOST", "Host destino (remapeo)", False],
        ["DB_SOURCE_HOST", "Host BD origen", False],
        ["DB_DEST_HOST", "Host BD destino", False],
        ["MIN_API_VERSION", "Versión mínima de API", False],
    ]},
    {"group": "Oracle (autenticación)", "fields": [
        ["ORA_TNS_ALIAS", "Conexión (host:puerto/servicio o alias)", False],
        ["ORA_USER", "Usuario", False],
        ["ORA_PASSWORD", "Clave", True],
        ["TNS_ADMIN", "TNS_ADMIN (carpeta tnsnames, opcional)", False],
        ["ORACLE_LOGIN_FIELD", "Campo de login (NAME / EMAIL)", False],
    ]},
    {"group": "Roles ↔ módulos", "fields": [
        ["ROLE_ADMIN", "Rol admin total", False],
        ["ROLE_MIGRACION", "Rol migración de flujos", False],
        ["ROLE_FUENTES", "Rol fuentes de datos", False],
        ["ROLE_LIBROS", "Rol libros", False],
        ["ORACLE_ADMIN_ROLE_IDS", "Roles admin extra (coma)", False],
    ]},
]

def _env_lines():
    if os.path.isfile(ENV_PATH):
        return open(ENV_PATH, "r", encoding="utf-8").read().splitlines()
    return []

def _env_values():
    from dotenv import dotenv_values
    return dict(dotenv_values(ENV_PATH, interpolate=False)) if os.path.isfile(ENV_PATH) else {}

def _env_write(updates):
    """Actualiza claves existentes (conservando comentarios/orden) y añade las nuevas."""
    updates = {k: "'" + str(v).replace("\\", "\\\\").replace("'", "\\'") + "'" for k, v in updates.items()}
    lines = _env_lines()
    seen = set(); out = []
    for ln in lines:
        s = ln.strip()
        if s and not s.startswith("#") and "=" in s:
            k = s.split("=", 1)[0].strip()
            if k in updates:
                out.append(f"{k}={updates[k]}")
                seen.add(k)
                continue
        out.append(ln)
    extra = [k for k in updates if k not in seen]
    if extra:
        out.append("")
        for k in extra:
            out.append(f"{k}={updates[k]}")
    import tempfile
    fd, temporary = tempfile.mkstemp(dir=os.path.dirname(ENV_PATH), prefix=".env-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(out) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, ENV_PATH)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)

def _reload_runtime_config():
    """Recarga en caliente CONFIG (Tableau) y Oracle tras editar el .env."""
    global _ora_pool, ADMIN_ROLE_ID
    g = os.environ.get
    CONFIG["TABLEAU_CA_BUNDLE"] = g("TABLEAU_CA_BUNDLE", "").strip()
    CONFIG["GRAPH_CLIENT_ID"] = g("GRAPH_CLIENT_ID", "").strip()
    CONFIG["GRAPH_TENANT_ID"] = g("GRAPH_TENANT_ID", "organizations").strip()
    ROLE_ID_MODULE.clear()
    CONFIG["SOURCE_SERVER"] = g("SOURCE_SERVER", "").strip().rstrip("/")
    CONFIG["SOURCE_SITE"] = g("SOURCE_SITE", "").strip()
    CONFIG["SOURCE_PAT_NAME"] = g("SOURCE_PAT_NAME", "").strip()
    CONFIG["SOURCE_PAT_VALUE"] = g("SOURCE_PAT_VALUE", "").strip()
    CONFIG["DEST_SERVER"] = g("DEST_SERVER", "").strip().rstrip("/")
    CONFIG["DEST_SITE"] = g("DEST_SITE", "").strip()
    CONFIG["DEST_PAT_NAME"] = g("DEST_PAT_NAME", "").strip()
    CONFIG["DEST_PAT_VALUE"] = g("DEST_PAT_VALUE", "").strip()
    CONFIG["DEST_PROJECT"] = g("DEST_PROJECT", "").strip()
    CONFIG["OUTPUT_PROJECT"] = g("OUTPUT_PROJECT", "").strip()
    CONFIG["SOURCE_HOST"] = g("SOURCE_HOST", "").strip()
    CONFIG["DEST_HOST"] = g("DEST_HOST", "").strip()
    CONFIG["DB_SOURCE_HOST"] = g("DB_SOURCE_HOST", "").strip()
    CONFIG["DB_DEST_HOST"] = g("DB_DEST_HOST", "").strip()
    CONFIG["MIN_API_VERSION"] = g("MIN_API_VERSION", "3.25").strip()
    # Oracle
    ORA["user"] = (g("ORA_USER") or g("ORACLE_USER") or "").strip()
    ORA["password"] = (g("ORA_PASSWORD") or g("ORACLE_PASSWORD") or "").strip()
    ORA["dsn"] = (g("ORA_TNS_ALIAS") or g("ORACLE_DSN") or "").strip()
    ORA["login_field"] = (g("ORACLE_LOGIN_FIELD", "EMAIL").strip().upper() or "EMAIL")
    if ORA["login_field"] not in ("NAME", "EMAIL"):
        ORA["login_field"] = "EMAIL"
    ADMIN_ROLE_ID = (g("ROLE_ADMIN") or "224").strip()
    MODULE_ROLE_ID["migracion"] = (g("ROLE_MIGRACION") or "225").strip()
    MODULE_ROLE_ID["fuentes"] = (g("ROLE_FUENTES") or "226").strip()
    MODULE_ROLE_ID["libros"] = (g("ROLE_LIBROS") or "227").strip()
    ORA["admin_role_ids"] = set(x.strip() for x in g("ORACLE_ADMIN_ROLE_IDS", "").split(",") if x.strip())
    ORA["admin_role_ids"].add(ADMIN_ROLE_ID)
    if g("TNS_ADMIN", "").strip():
        os.environ["TNS_ADMIN"] = g("TNS_ADMIN").strip()
    # recrear pool Oracle con nuevas credenciales
    try:
        if _ora_pool:
            _ora_pool.close(force=True)
    except Exception:
        pass
    _ora_pool = None
    ROLE_ID_MODULE.update({v: k for k, v in MODULE_ROLE_ID.items()})
    ORA["tns_admin"] = g("TNS_ADMIN", "").strip()
    from .scheduler import sched_state
    sched_state.update(server=None, connected=False)
    # reset conexiones / cachés Tableau
    _tb_reset("source")
    _tb_reset("dest")
    state["source_server"] = None
    state["connected"] = False
    for key in list(state):
        if key not in ("source_server", "connected"):
            state.pop(key, None)
    state.update({"flows": [], "projects": []})
    from .permissions import _content_perm_invalidate, _GMEMBERS_CACHE
    _content_perm_invalidate()
    _GMEMBERS_CACHE.clear()
    invalidate_user_cache()
