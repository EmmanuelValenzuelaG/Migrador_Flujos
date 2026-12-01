from flask import Blueprint
from flask import jsonify, request
from ..core import MODULES, MODULE_KEYS, logger, operation_guard
from .. import auth as auth_config
from ..config import ENV_SCHEMA, current_config
from ..auth import MODULE_ROLE_ID, _is_active, _reload_runtime_config, current_user, invalidate_user_cache, ora_transaction, ora_query, require_admin, require_config_admin
from ..flow_analysis import _FLOW_ANALYSIS_CACHE

bp = Blueprint("admin", __name__)

@bp.route("/api/admin/users", methods=["POST"])
@require_admin
def api_admin_users():
    """Usuarios de WEB_NODE.USERS (búsqueda por nombre/correo) con sus módulos actuales."""
    data = request.json or {}
    q = (data.get("q", "") or "").strip()
    try:
        if q:
            rows = ora_query(
                "SELECT * FROM (SELECT ID, NAME, EMAIL, STATUS FROM WEB_NODE.USERS "
                "WHERE UPPER(NAME) LIKE UPPER(:q) OR UPPER(EMAIL) LIKE UPPER(:q) "
                "ORDER BY NAME) WHERE ROWNUM <= 200", {"q": "%" + q + "%"})
        else:
            rows = ora_query(
                "SELECT * FROM (SELECT ID, NAME, EMAIL, STATUS FROM WEB_NODE.USERS "
                "ORDER BY NAME) WHERE ROWNUM <= 200")
        ids = [int(r["id"]) for r in rows if r.get("id") is not None]
        roles_by_user = {}
        if ids:
            # roles de módulo activos por usuario
            mod_ids = ",".join(str(int(x)) for x in MODULE_ROLE_ID.values()) + "," + str(int(auth_config.ADMIN_ROLE_ID))
            id_list = ",".join(str(i) for i in ids)
            for rr in ora_query(f"SELECT USER_ID, ROLE_ID, STATUS FROM WEB_NODE.USER_ROLES "
                                f"WHERE USER_ID IN ({id_list}) AND ROLE_ID IN ({mod_ids})"):
                if not _is_active(rr.get("status")):
                    continue
                roles_by_user.setdefault(int(rr["user_id"]), set()).add(str(int(rr["role_id"])))
        users = []
        for r in rows:
            uid = int(r["id"])
            rset = roles_by_user.get(uid, set())
            mods = [m for m, rid in MODULE_ROLE_ID.items() if str(rid) in rset]
            users.append({
                "id": uid, "name": r.get("name"), "email": r.get("email"),
                "active": _is_active(r.get("status")),
                "is_admin": bool(rset & auth_config.ORA["admin_role_ids"]), "modules": mods,
            })
        return jsonify({"ok": True, "users": users, "modules": MODULES, "count": len(users)})
    except Exception as e:
        logger.exception("Error admin users")
        return jsonify({"ok": False, "error": "La operación Oracle falló. Revisa la bitácora técnica."}), 500



@bp.route("/api/admin/user/roles", methods=["POST"])
@require_admin
def api_admin_user_roles():
    """Otorga/revoca roles de módulo a un usuario en WEB_NODE.USER_ROLES (soft via STATUS)."""
    data = request.json or {}
    me = current_user()
    try:
        uid = int(data.get("user_id"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Usuario inválido."}), 400
    mods = [m for m in (data.get("modules") or []) if m in MODULE_KEYS]
    want_admin = bool(data.get("admin"))
    desired = set(str(MODULE_ROLE_ID[m]) for m in mods)
    if want_admin:
        desired.add(str(auth_config.ADMIN_ROLE_ID))
    managed = set([str(auth_config.ADMIN_ROLE_ID)] + [str(v) for v in MODULE_ROLE_ID.values()])
    try:
        current = {}
        for rr in ora_query("SELECT ROLE_ID, STATUS FROM WEB_NODE.USER_ROLES WHERE USER_ID = :id",
                            {"id": uid}):
            if rr.get("role_id") is not None:
                current[str(int(rr["role_id"]))] = rr.get("status")
        changed = 0
        statements = []
        for rid in managed:
            active_now = rid in current and _is_active(current[rid])
            want = rid in desired
            if want and not active_now:
                if rid in current:   # existe pero inactivo → reactivar
                    statements.append((
                        "UPDATE WEB_NODE.USER_ROLES SET STATUS=1, MODIFICATION_DATE=SYSDATE, "
                        "MODIFIED_BY=:modified_by WHERE USER_ID=:u AND ROLE_ID=:r",
                        {"modified_by": me["id"], "u": uid, "r": int(rid)}))
                else:                # no existe → insertar
                    statements.append((
                        "INSERT INTO WEB_NODE.USER_ROLES "
                        "(USER_ID, ROLE_ID, STATUS, CREATION_DATE, CREATED_BY) "
                        "VALUES (:u, :r, 1, SYSDATE, :created_by)",
                        {"u": uid, "r": int(rid), "created_by": me["id"]}))
                changed += 1
            elif not want and active_now:
                statements.append((
                    "UPDATE WEB_NODE.USER_ROLES SET STATUS=0, MODIFICATION_DATE=SYSDATE, "
                    "MODIFIED_BY=:modified_by WHERE USER_ID=:u AND ROLE_ID=:r",
                    {"modified_by": me["id"], "u": uid, "r": int(rid)}))
                changed += 1
        if statements:
            ora_transaction(statements)
        invalidate_user_cache(uid)   # que el usuario vea sus nuevos permisos de inmediato
        return jsonify({"ok": True, "changed": changed})
    except Exception as e:
        logger.exception("Error guardando roles de usuario")
        return jsonify({"ok": False, "error": "La operación Oracle falló. Revisa la bitácora técnica."}), 500



@bp.route("/api/admin/env")
@require_config_admin
def api_admin_env():
    config = current_config()
    values, configured = config.public_values()
    return jsonify(ok=True, schema=ENV_SCHEMA, values=values, configured=configured, path=str(config.path))



@bp.route("/api/admin/env/save", methods=["POST"])
@require_config_admin
def api_admin_env_save():
    data = request.json or {}
    updates = data.get("vars") or {}
    if not isinstance(updates, dict):
        return jsonify({"ok": False, "error": "vars debe ser un objeto."}), 400
    clean = {}
    allowed = {field[0] for group in ENV_SCHEMA for field in group["fields"]}
    for k, v in updates.items():
        if str(k) not in allowed:
            continue
        clean[str(k)] = str(v if v is not None else "").replace("\n", " ").replace("\r", " ")
    if not clean:
        return jsonify({"ok": False, "error": "No hay variables para guardar."}), 400
    for k, value in clean.items():
        if k.startswith("ROLE_") and (not value.isdigit() or int(value) <= 0):
            return jsonify({"ok": False, "error": "Los roles deben ser enteros positivos."}), 400
    try:
        with operation_guard("__configuration__"):
            values = current_config().save(clean)
            _reload_runtime_config(values)
            _FLOW_ANALYSIS_CACHE.clear()
        return jsonify({"ok": True, "count": len(clean)})
    except Exception as e:
        logger.exception("Error guardando .env")
        return jsonify({"ok": False, "error": "No se pudo guardar la configuración. Revisa el almacén seguro y la bitácora."}), 500
