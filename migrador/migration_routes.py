"""Controladores HTTP de autenticación, administración, permisos y migraciones."""
import copy
import json
import os
import re
import shutil
import socket
import tempfile
import threading
import time
import zipfile
from datetime import datetime

import tableauserverclient as TSC
from flask import jsonify, redirect, render_template, request, session
from .core import (CONFIG, MODULES, MODULE_KEYS, OperationConflict, __version__, app, logger, operation_guard, resource_path, state)
from . import auth as auth_config
from .auth import (ADMIN_ROLE_ID, ENV_PATH, ENV_SCHEMA, MODULE_ROLE_ID, _env_values, _env_write, _is_active, _reload_runtime_config, current_user, invalidate_user_cache, login_required, ora_transaction, ora_query, require_admin, require_module, verify_credentials)
from .errors import (_friendly_error, api_error, classify_tableau_error)
from .tableau import (_dest_ds_full, _dest_users, _download_content, _download_flow, _server_conn, _server_users, _tb_reset, build_project_paths, ensure_source_connected, find_project, tb_call, tb_disconnect)
from .flows import (_attach_sheets, apply_display_settings_to_tflx, compare_display_settings, compare_flows, extract_cloud_template, extract_display_settings_from_tflx, extract_flow_json_from_tflx, find_excel_connections, find_sqlproxy_refs, fix_negative_ordinals, inspect_display_settings, inspect_nodes, patch_tflx)
from .permissions import (_apply_prod_extras, _content_current_viewers, _content_permissions_full, _prod_note, _snapshot_prod_content, copy_user_permissions, perm_apply, perm_preview, perm_source_load)
from .workbooks import (_ds_repo_id, _migrate_content, _read_twb_bytes, find_workbook_ds_deps, find_workbook_filters, load_filter_perms)
from .graph import (GRAPH_SCOPES, _graph_app, _graph_cache_path, _graph_get, _graph_item_dict, _graph_save_cache, _graph_token_silent, graph_state)
from .scheduler import (_assign_ds_to_schedule, _assign_flow_to_schedule, _assign_wb_to_schedule, _ds_to_dict, _flow_to_dict, _schedule_to_dict, sched_connect, sched_ensure, sched_state)

_LOGIN_ATTEMPTS = {}
_LOGIN_LOCK = threading.Lock()
_FLOW_ANALYSIS_CACHE = {}
_FLOW_ANALYSIS_LOCK = threading.RLock()

def _json_error(exc, resource=""):
    """Respuesta de error uniforme para todos los controladores de la SPA."""
    payload, status = api_error(exc, resource)
    return jsonify(payload), status

def _login_rate_limited(ip):
    now = time.time()
    with _LOGIN_LOCK:
        attempts = [x for x in _LOGIN_ATTEMPTS.get(ip, []) if now - x < 300]
        _LOGIN_ATTEMPTS[ip] = attempts
        return len(attempts) >= 5

def _record_login_failure(ip):
    with _LOGIN_LOCK:
        _LOGIN_ATTEMPTS.setdefault(ip, []).append(time.time())

def _flow_item_by_name(name):
    candidates = [flow for flow in (state.get("flows") or []) if flow.name.casefold() == (name or "").casefold()]
    if len(candidates) > 1:
        raise ValueError("Hay flujos con nombres duplicados en origen; asigna nombres únicos antes de migrar.")
    return candidates[0] if candidates else None

def _cached_flow_json(flow, force=False):
    """Descarga y parsea el paquete una vez; Excel y fuentes reutilizan el resultado."""
    now = time.time()
    with _FLOW_ANALYSIS_LOCK:
        cached = _FLOW_ANALYSIS_CACHE.get(flow.id)
        if cached and cached[0] > now and not force:
            return cached[1]
        temp_dir = tempfile.mkdtemp()
        try:
            server = ensure_source_connected()
            path = _download_flow(server, flow.id, temp_dir)
            flow_json, _ = extract_flow_json_from_tflx(path)
            _FLOW_ANALYSIS_CACHE[flow.id] = (now + 120, flow_json)
            return flow_json
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

@app.route("/login")
def login_page():
    if current_user():
        return redirect("/")
    return render_template("login.html")

@app.route("/api/login", methods=["POST"])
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
    try:
        row = verify_credentials(login, password)
    except RuntimeError as e:
        return jsonify({"ok": False, "error": str(e)}), 500
    except Exception as e:
        logger.exception("Error login Oracle")
        return jsonify({"ok": False, "error": "No se pudo conectar a Oracle. Revisa la configuración y la bitácora técnica."}), 500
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

@app.route("/api/logout", methods=["POST"])
def api_logout():
    uid = session.get("uid")
    session.clear()
    if uid:
        invalidate_user_cache(uid)
    return jsonify({"ok": True})

@app.route("/api/me")
def api_me():
    u = current_user()
    if not u:
        return jsonify({"ok": False, "auth": False}), 401
    return jsonify({"ok": True, "user": u, "modules": MODULES})

@app.route("/api/admin/users", methods=["POST"])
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

@app.route("/api/admin/user/roles", methods=["POST"])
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
                        "MODIFIED_BY=:by WHERE USER_ID=:u AND ROLE_ID=:r",
                        {"by": me["id"], "u": uid, "r": int(rid)}))
                else:                # no existe → insertar
                    statements.append((
                        "INSERT INTO WEB_NODE.USER_ROLES "
                        "(USER_ID, ROLE_ID, STATUS, CREATION_DATE, CREATED_BY) "
                        "VALUES (:u, :r, 1, SYSDATE, :by)",
                        {"u": uid, "r": int(rid), "by": me["id"]}))
                changed += 1
            elif not want and active_now:
                statements.append((
                    "UPDATE WEB_NODE.USER_ROLES SET STATUS=0, MODIFICATION_DATE=SYSDATE, "
                    "MODIFIED_BY=:by WHERE USER_ID=:u AND ROLE_ID=:r",
                    {"by": me["id"], "u": uid, "r": int(rid)}))
                changed += 1
        if statements:
            ora_transaction(statements)
        invalidate_user_cache(uid)   # que el usuario vea sus nuevos permisos de inmediato
        return jsonify({"ok": True, "changed": changed})
    except Exception as e:
        logger.exception("Error guardando roles de usuario")
        return jsonify({"ok": False, "error": "La operación Oracle falló. Revisa la bitácora técnica."}), 500

@app.route("/api/admin/env")
@require_admin
def api_admin_env():
    return jsonify({"ok": True, "schema": ENV_SCHEMA, "values": _env_values(), "path": ENV_PATH})

@app.route("/api/admin/env/save", methods=["POST"])
@require_admin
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
            _env_write(clean)
            for k, v in clean.items():
                os.environ[k] = v
            _reload_runtime_config()
            with _FLOW_ANALYSIS_LOCK:
                _FLOW_ANALYSIS_CACHE.clear()
        return jsonify({"ok": True, "count": len(clean)})
    except Exception as e:
        logger.exception("Error guardando .env")
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/")
def index():
    if not current_user():
        return redirect("/login")
    manifest_path = resource_path(os.path.join("static", "vue", ".vite", "manifest.json"))
    try:
        with open(manifest_path, "r", encoding="utf-8") as fh:
            manifest = json.load(fh)
        entry = manifest["index.html"]
        return render_template("vue.html", version=__version__,
                               vue_js="/static/vue/" + entry["file"],
                               vue_css=["/static/vue/" + x for x in entry.get("css", [])])
    except (OSError, KeyError, ValueError):
        logger.error("Build Vue no disponible o incompleto")
        return (
            "La interfaz no está compilada. Ejecuta «npm run build» en frontend.",
            503,
            {"Content-Type": "text/plain; charset=utf-8"},
        )

@app.route("/legacy")
@login_required
def legacy_index():
    """Compatibilidad de marcadores antiguos."""
    return redirect("/")

@app.route("/api/config")
@login_required
def api_config():
    safe = {k: v for k, v in CONFIG.items() if "PAT_VALUE" not in k}
    safe["connected"] = state["connected"]
    return jsonify(safe)

@app.route("/api/projects", methods=["POST"])
@login_required
def api_projects():
    """Carpetas (proyectos) del servidor destino, para el árbol de carpetas."""
    try:
        if not state.get("projects"):
            dt = _server_conn("dest")
            try:
                state["projects"] = build_project_paths(dt)
            finally:
                tb_disconnect(dt)
        return jsonify({"ok": True, "projects": state["projects"]})
    except Exception as e:
        logger.exception("Error cargando carpetas de Tableau")
        return _json_error(e)

@app.route("/api/dest_users", methods=["GET", "POST"])
@login_required
def api_dest_users():
    """Usuarios de Tableau (destino) para el multiselección de permisos de visualización."""
    try:
        return jsonify({"ok": True, "users": _dest_users()})
    except Exception as e:
        logger.exception("Error cargando usuarios de Producción")
        return _json_error(e)

@app.route("/api/perm_users", methods=["GET", "POST"])
@require_admin
def api_perm_users():
    """Usuarios de un servidor (Test/Prod) para copiar permisos."""
    data = (request.json or {}) if request.method == "POST" else {}
    server = (request.args.get("server") or data.get("server") or "dest").strip()
    if server not in ("source", "dest"):
        server = "dest"
    force = bool(data.get("force")) or request.args.get("force") in ("1", "true")
    try:
        return jsonify({"ok": True, "users": _server_users(server, force=force), "server": server})
    except Exception as e:
        logger.exception("Error cargando usuarios para permisos")
        return _json_error(e)

@app.route("/api/copy_permissions", methods=["POST"])
@require_admin
def api_copy_permissions():
    """Copia permisos de un usuario padre a un usuario hijo en el servidor elegido."""
    data = request.json or {}
    server = (data.get("server") or "dest").strip()
    if server not in ("source", "dest"):
        server = "dest"
    parent = data.get("parent", "")
    child = data.get("child", "")
    if not parent or not child:
        return jsonify({"ok": False, "error": "Falta el usuario padre o hijo."}), 400
    if parent == child:
        return jsonify({"ok": False, "error": "El padre y el hijo no pueden ser el mismo usuario."}), 400
    try:
        return jsonify(copy_user_permissions(server, parent, child, data.get("dry_run", False)))
    except Exception as e:
        logger.exception("Error copiando permisos")
        return _json_error(e)

def _perm_params(data):
    server = (data.get("server") or "dest").strip()
    if server not in ("source", "dest"):
        server = "dest"
    source = (data.get("source") or "").strip()
    targets = [t for t in (data.get("targets") or []) if t and t != source]
    # de-dup conservando orden
    seen = set(); targets = [t for t in targets if not (t in seen or seen.add(t))]
    return server, source, targets

@app.route("/api/perm/preview", methods=["POST"])
@require_admin
def api_perm_preview():
    """Previsualiza los permisos del origen y su estado (nuevo/existente) por destino."""
    server, source, targets = _perm_params(request.json or {})
    if not source or not targets:
        return jsonify({"ok": False, "error": "Elige un usuario origen y al menos un destino."}), 400
    try:
        return jsonify(perm_preview(server, source, targets))
    except Exception as e:
        logger.exception("Error en previsualización de permisos")
        return _json_error(e)

@app.route("/api/perm/apply", methods=["POST"])
@require_admin
def api_perm_apply():
    """Aplica los permisos del origen a los destinos, con bitácora de auditoría."""
    data = request.json or {}
    server, source, targets = _perm_params(data)
    if not source or not targets:
        return jsonify({"ok": False, "error": "Elige un usuario origen y al menos un destino."}), 400
    _u = current_user() or {}
    ex = _u.get("username") or _u.get("email") or "usuario"
    only_ids = [x for x in (data.get("only") or []) if x]
    try:
        return jsonify(perm_apply(server, source, targets, executor=ex,
                                  copy_groups=data.get("copy_groups", True),
                                  only_ids=only_ids or None))
    except Exception as e:
        logger.exception("Error aplicando permisos")
        payload, status = api_error(e, state="FAILED")
        return jsonify(payload), status

@app.route("/api/perm/source", methods=["POST"])
@require_admin
def api_perm_source():
    """Permisos directos del usuario origen (Copiar Usuario: trae la info del usuario)."""
    data = request.json or {}
    server = (data.get("server") or "dest").strip()
    if server not in ("source", "dest"):
        server = "dest"
    source = (data.get("source") or "").strip()
    if not source:
        return jsonify({"ok": False, "error_kind": "VALIDATION_ERROR",
                        "error": "Elige un usuario origen."}), 400
    try:
        return jsonify(perm_source_load(server, source))
    except Exception as e:
        logger.exception("Error consultando permisos del origen")
        return _json_error(e)

def _production_content_id(kind, source_id_or_name, dest_project=""):
    """Resuelve el contenido equivalente en Producción por nombre exacto.
    El ID de Test nunca debe usarse contra Prod: los LUID son distintos por servidor."""
    if kind == "flow" and not re.match(r"^[0-9a-fA-F-]{30,}$", source_id_or_name or ""):
        source_name = source_id_or_name
    else:
        source_ep = {"flow": "flows", "ds": "datasources", "wb": "workbooks"}[kind]
        source_name = tb_call("source", lambda s: getattr(s, source_ep).get_by_id(source_id_or_name).name)
    ep_name = {"flow": "flows", "ds": "datasources", "wb": "workbooks"}[kind]
    dest = _server_conn("dest")
    project_id = find_project(dest, dest_project).id if dest_project else None
    candidates = [x for x in TSC.Pager(getattr(dest, ep_name))
                  if (x.name or "").casefold() == (source_name or "").casefold()
                  and (not project_id or x.project_id == project_id)]
    if len(candidates) > 1:
        raise ValueError("Selecciona la carpeta destino para resolver contenido con nombres duplicados.")
    return (candidates[0].id if candidates else None), source_name

@app.route("/api/content_viewers", methods=["POST"])
@login_required
def api_content_viewers():
    """Nombres de usuarios que ya tienen permiso de Ver sobre el contenido (para reflejarlos)."""
    data = request.json or {}
    kind = (data.get("kind") or "").strip()
    cid = (data.get("id") or "").strip()
    if kind not in ("flow", "ds", "wb") or not cid:
        return jsonify({"ok": False, "error": "Parámetros inválidos."}), 400
    try:
        prod_id, _name = _production_content_id(kind, cid, data.get("dest_project", ""))
        if not prod_id:
            return jsonify({"ok": True, "names": [], "description": "", "exists": False})
        info = _content_current_viewers(kind, prod_id, "dest")
        return jsonify({"ok": True, "names": info["names"], "description": info["description"]})
    except Exception as e:
        return _json_error(e)

@app.route("/api/content_permissions", methods=["POST"])
@login_required
def api_content_permissions():
    """Permisos existentes (normalizados) + descripción del contenido a reemplazar."""
    data = request.json or {}
    kind = (data.get("kind") or "").strip()
    cid = (data.get("id") or "").strip()
    if kind not in ("flow", "ds", "wb") or not cid:
        return jsonify({"ok": False, "error": "Parámetros inválidos."}), 400
    try:
        prod_id, source_name = _production_content_id(kind, cid, data.get("dest_project", ""))
        if not prod_id:
            return jsonify({"ok": True, "permissions": [], "description": "",
                            "name": source_name, "viewers": [], "exists": False})
        return jsonify({"ok": True, "exists": True,
                        **_content_permissions_full(kind, prod_id, "dest")})
    except Exception as e:
        return _json_error(e)

@app.route("/api/connect", methods=["POST"])
@require_module("migracion")
def api_connect():
    try:
        data = request.json or {}
        force = bool(data.get("force"))
        now = time.time()
        # Actualizar refresca los catálogos, pero NO cierra la sesión compartida:
        # otro usuario podría estar publicando en ese mismo instante.
        if force:
            state["flows"] = []
            state["flows_loaded_at"] = 0
            state["dest_datasources"] = None
            state["dest_ds_full"] = None
            with _FLOW_ANALYSIS_LOCK:
                _FLOW_ANALYSIS_CACHE.clear()
        state["source_server"] = _server_conn("source")
        av = state["source_server"].version
        if not state.get("flows") or now - state.get("flows_loaded_at", 0) > 120:
            state["flows"] = tb_call("source", lambda s: list(TSC.Pager(s.flows)))
            state["flows_loaded_at"] = now
        fn = sorted([f.name for f in state["flows"]])
        try:
            if not state.get("projects") or now - state.get("projects_loaded_at", 0) > 300:
                dt = _server_conn("dest")
                state["projects"] = build_project_paths(dt)
                state["projects_loaded_at"] = now
                tb_disconnect(dt)
        except Exception:
            state["projects"] = []
        state["connected"] = True
        return jsonify({
            "ok": True, "api_version": av,
            "flows": fn, "flow_count": len(fn),
            "projects": state["projects"], "project_count": len(state["projects"])
        })
    except Exception as e:
        logger.exception("Error al conectar")
        return _json_error(e)

@app.route("/api/disconnect", methods=["POST"])
@require_module("migracion")
def api_disconnect():
    try:
        with operation_guard("__configuration__"):
            _tb_reset("source")
            _tb_reset("dest")
            state.update(source_server=None, flows=[], projects=[], connected=False)
        return jsonify({"ok": True})
    except OperationConflict as exc:
        return jsonify(ok=False, error=str(exc)), 409

@app.route("/api/inspect", methods=["POST"])
@require_module("migracion")
def api_inspect():
    data = request.json
    fn = data.get("flow", "")
    try:
        flow = _flow_item_by_name(fn)
    except ValueError as exc:
        return _json_error(exc)
    if not flow:
        return jsonify({"ok": False, "error": f"Flujo '{fn}' no encontrado."}), 404
    td = tempfile.mkdtemp()
    try:
        server = ensure_source_connected()
        path = _download_flow(server, flow.id, td)
        sz = os.path.getsize(path)
        if sz < 100:
            raise ValueError(f"Archivo muy pequeño ({sz} bytes). Reconecta.")
        results = []
        with zipfile.ZipFile(path, "r") as zf:
            for item in zf.infolist():
                try:
                    text = zf.read(item.filename).decode("utf-8")
                    if item.filename.lower() in ("flow", "flow.json"):
                        results = inspect_nodes(json.loads(text))
                except Exception:
                    pass
        return jsonify({"ok": True, "nodes": results, "file": os.path.basename(path)})
    except zipfile.BadZipFile:
        return jsonify({"ok": False, "error": "Archivo corrupto. Desconecta y vuelve a conectar."}), 500
    except Exception as e:
        logger.exception("Error en inspección")
        return jsonify({"ok": False, "error": str(e)}), 500
    finally:
        shutil.rmtree(td, ignore_errors=True)

@app.route("/api/detect_excel", methods=["POST"])
@require_module("migracion")
def api_detect_excel():
    data = request.json
    fn = data.get("flow", "")
    flow = _flow_item_by_name(fn)
    if not flow:
        return jsonify({"ok": False, "error": f"Flujo '{fn}' no encontrado."}), 404
    try:
        flow_json = _cached_flow_json(flow)
        ec = find_excel_connections(flow_json)
        _attach_sheets(flow_json, ec)
        return jsonify({"ok": True, "excel_connections": ec, "count": len(ec)})
    except Exception as e:
        logger.exception("Error detectando Excel")
        return _json_error(e, data.get("flow", ""))

@app.route("/api/check_datasources", methods=["POST"])
@require_module("migracion")
def api_check_datasources():
    """
    Revisa las fuentes de datos publicadas que usa un flujo y las VERIFICA contra
    el servidor DESTINO, para detectar antes de migrar las que romperían la relación.
    Body: { "flow": "nombre" }
    """
    from collections import Counter
    data = request.json or {}
    fn = data.get("flow", "")
    flow = _flow_item_by_name(fn)
    if not flow:
        return jsonify({"ok": False, "error": f"Flujo '{fn}' no encontrado."}), 404
    try:
        fj = _cached_flow_json(flow)
        refs = find_sqlproxy_refs(fj)
        if not refs:
            return jsonify({"ok": True, "refs": [], "count": 0, "summary": {}, "dups_in_flow": []})

        import difflib
        namec = Counter(r["datasourceName"] for r in refs)
        full = _dest_ds_full()               # [{name, project, content_url}]
        np_count = {}
        by_name = {}                         # name.lower() -> [(name, project, content_url), ...]
        for d in full:
            nm = d["name"]; pr = d["project"]; cu = d["content_url"]
            np_count[(nm.lower(), pr.lower())] = np_count.get((nm.lower(), pr.lower()), 0) + 1
            by_name.setdefault(nm.lower(), []).append((nm, pr, cu))
        all_names = [d["name"] for d in full]

        def sug(t):
            return {"name": t[0], "project": t[1], "content_url": t[2]}

        out = []
        for r in refs:
            nm = (r["datasourceName"] or "").lower()
            pr = (r["projectName"] or "").lower()
            matches = by_name.get(nm, [])
            mnp = [m for m in matches if m[1].lower() == pr]
            suggestion = None
            if len(mnp) == 1:
                status = "ok"
                suggestion = sug(mnp[0])
            elif len(mnp) > 1:
                status = "ambiguous"
                suggestion = sug(mnp[0])
            elif len(matches) == 1:
                status = "other_project"
                suggestion = sug(matches[0])
            elif len(matches) > 1:
                status = "ambiguous"
                suggestion = sug(matches[0])
            else:
                status = "missing"
                close = difflib.get_close_matches(r["datasourceName"] or "", all_names, n=1, cutoff=0.6)
                if close:
                    t = next((d for d in full if d["name"] == close[0]), None)
                    if t:
                        suggestion = {"name": t["name"], "project": t["project"], "content_url": t["content_url"]}
            r2 = dict(r)
            r2["status"] = status
            r2["dup_in_flow"] = namec[r["datasourceName"]]
            r2["dest_matches_name"] = len(matches)
            r2["suggestion"] = suggestion
            out.append(r2)

        summ = Counter(x["status"] for x in out)
        all_ds = sorted([{"name": d["name"], "project": d["project"], "content_url": d["content_url"]}
                         for d in full], key=lambda x: x["name"].lower())
        return jsonify({
            "ok": True, "refs": out, "count": len(out),
            "summary": dict(summ),
            "dups_in_flow": sorted([k for k, v in namec.items() if v > 1]),
            "all_datasources": all_ds,
        })
    except Exception as e:
        logger.exception("Error revisando fuentes de datos")
        return _json_error(e, data.get("flow", ""))

@app.route("/api/extract_cloud_template", methods=["POST"])
@require_module("migracion")
def api_extract_cloud_template():
    """
    Extrae el bloque de conexión OneDrive/SharePoint de un flujo MODELO
    (uno donde la conexión de nube ya funciona) para reutilizarlo como plantilla.
    Body: { "flow": "nombre del flujo modelo" }
    Devuelve: { connectionType, connectionAttributes, path_fields: [...] }
    """
    data = request.json or {}
    fn = data.get("flow", "")
    try:
        flow = _flow_item_by_name(fn)
    except ValueError as exc:
        return _json_error(exc)
    if not flow:
        return jsonify({"ok": False, "error": f"Flujo modelo '{fn}' no encontrado."}), 404
    td = tempfile.mkdtemp()
    try:
        server = ensure_source_connected()
        path = _download_flow(server, flow.id, td)
        fj, _ = extract_flow_json_from_tflx(path)
        tpl = extract_cloud_template(fj)
        if not tpl:
            return jsonify({
                "ok": False,
                "error": "Ese flujo no tiene una conexión OneDrive/SharePoint. "
                         "Elige uno que ya use la nube."
            }), 404
        # Campos candidatos que podrían guardar la ruta/archivo (para el selector de la UI).
        attrs = tpl.get("connectionAttributes", {})
        path_fields = [k for k in attrs
                       if any(t in k.lower() for t in ("file", "path", "name", "item", "url"))]
        return jsonify({
            "ok": True,
            "connection_type": (attrs.get("class") or tpl.get("connectionType") or "onedrive"),
            "template": tpl,
            "path_fields": path_fields or ["filename"],
        })
    except Exception as e:
        logger.exception("Error extrayendo plantilla de nube")
        return jsonify({"ok": False, "error": str(e)}), 500
    finally:
        shutil.rmtree(td, ignore_errors=True)

@app.route("/api/onedrive/status", methods=["POST"])
@require_module("migracion")
def api_od_status():
    try:
        tok, user = _graph_token_silent()
        if tok:
            return jsonify({"ok": True, "logged_in": True, "account": user})
        if graph_state.get("error"):
            return jsonify({"ok": True, "logged_in": False, "error": graph_state["error"]})
        return jsonify({"ok": True, "logged_in": False})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/onedrive/login", methods=["POST"])
@require_module("migracion")
def api_od_login():
    """Inicia device-code flow. Si ya hay token en caché, responde logged_in."""
    try:
        tok, user = _graph_token_silent()
        if tok:
            return jsonify({"ok": True, "logged_in": True, "account": user})
        app_msal, cache = _graph_app()
        flow = app_msal.initiate_device_flow(scopes=GRAPH_SCOPES)
        if "user_code" not in flow:
            return jsonify({"ok": False, "error": str(flow)}), 500
        graph_state["error"] = None

        def _worker():
            try:
                res = app_msal.acquire_token_by_device_flow(flow)
                _graph_save_cache(cache)
                if "access_token" not in res:
                    graph_state["error"] = res.get("error_description") or str(res)
                else:
                    logger.info("Graph: sesión iniciada correctamente.")
            except Exception as e:
                graph_state["error"] = str(e)

        t = threading.Thread(target=_worker, daemon=True)
        t.start()
        graph_state["thread"] = t
        return jsonify({
            "ok": True, "logged_in": False,
            "user_code": flow["user_code"],
            "verification_uri": flow.get("verification_uri"),
            "message": flow.get("message"),
            "expires_in": flow.get("expires_in"),
        })
    except Exception as e:
        logger.exception("Error login OneDrive")
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/onedrive/logout", methods=["POST"])
@require_module("migracion")
def api_od_logout():
    try:
        p = _graph_cache_path()
        if os.path.isfile(p):
            os.remove(p)
        graph_state["error"] = None
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/onedrive/list", methods=["POST"])
@require_module("migracion")
def api_od_list():
    """Lista carpetas/archivos de OneDrive (source=onedrive) o de un drive de SharePoint."""
    data = request.json or {}
    source = data.get("source", "onedrive")
    drive_id = data.get("drive_id", "")
    folder_id = data.get("folder_id", "")
    try:
        tok, _ = _graph_token_silent()
        if not tok:
            return jsonify({"ok": False, "error": "No has iniciado sesión en OneDrive."}), 401
        if drive_id:
            base = f"/drives/{drive_id}"
        elif source == "onedrive":
            base = "/me/drive"
        else:
            return jsonify({"ok": False, "error": "Falta drive_id para SharePoint."}), 400
        url = f"{base}/items/{folder_id}/children" if folder_id else f"{base}/root/children"
        res = _graph_get(url, tok, params={
            "$top": 400,
            "$select": "id,name,folder,file,size,webUrl,parentReference",
        })
        items = [_graph_item_dict(i) for i in res.get("value", [])]
        items.sort(key=lambda x: (not x["is_folder"], x["name"].lower()))
        return jsonify({"ok": True, "items": items})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/onedrive/search", methods=["POST"])
@require_module("migracion")
def api_od_search():
    data = request.json or {}
    q = (data.get("q", "") or "").strip()
    drive_id = data.get("drive_id", "")
    source = data.get("source", "onedrive")
    try:
        tok, _ = _graph_token_silent()
        if not tok:
            return jsonify({"ok": False, "error": "No has iniciado sesión en OneDrive."}), 401
        if not q:
            return jsonify({"ok": True, "items": []})
        if drive_id:
            base = f"/drives/{drive_id}"
        elif source == "onedrive":
            base = "/me/drive"
        else:
            return jsonify({"ok": False, "error": "Falta drive_id."}), 400
        res = _graph_get(f"{base}/root/search(q='{q}')", tok, params={
            "$top": 100,
            "$select": "id,name,folder,file,size,webUrl,parentReference",
        })
        items = [_graph_item_dict(i) for i in res.get("value", [])]
        items.sort(key=lambda x: (not x["is_folder"], x["name"].lower()))
        return jsonify({"ok": True, "items": items})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/onedrive/sites", methods=["POST"])
@require_module("migracion")
def api_od_sites():
    """Busca sitios de SharePoint por texto."""
    data = request.json or {}
    q = (data.get("q", "") or "").strip()
    try:
        tok, _ = _graph_token_silent()
        if not tok:
            return jsonify({"ok": False, "error": "No has iniciado sesión en OneDrive."}), 401
        res = _graph_get("/sites", tok, params={"search": q or "*"})
        sites = [{
            "id": s.get("id"),
            "name": s.get("displayName") or s.get("name") or "(sin nombre)",
            "web_url": s.get("webUrl", ""),
        } for s in res.get("value", [])]
        return jsonify({"ok": True, "sites": sites})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/onedrive/drives", methods=["POST"])
@require_module("migracion")
def api_od_drives():
    """Lista las bibliotecas de documentos (drives) de un sitio de SharePoint."""
    data = request.json or {}
    site_id = data.get("site_id", "")
    try:
        tok, _ = _graph_token_silent()
        if not tok:
            return jsonify({"ok": False, "error": "No has iniciado sesión en OneDrive."}), 401
        if not site_id:
            return jsonify({"ok": False, "error": "Falta site_id."}), 400
        res = _graph_get(f"/sites/{site_id}/drives", tok)
        drives = [{
            "id": d.get("id"),
            "name": d.get("name") or "Documentos",
            "web_url": d.get("webUrl", ""),
        } for d in res.get("value", [])]
        return jsonify({"ok": True, "drives": drives})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/inspect_display_settings", methods=["POST"])
@require_module("migracion")
def api_inspect_display_settings():
    """
    Inspecciona displaySettings de un flujo o de un JSON directo.
    Body: { "flow": "nombre" }  o  { "display_settings": {...} }
    """
    data = request.json or {}
    try:
        if "display_settings" in data:
            ds = data["display_settings"]
        elif "flow" in data:
            fn = data["flow"]
            flow = None
            for f in state["flows"]:
                if f.name.lower() == fn.lower():
                    flow = f; break
            if not flow:
                return jsonify({"ok": False, "error": f"Flujo '{fn}' no encontrado."}), 404
            td = tempfile.mkdtemp()
            try:
                server = ensure_source_connected()
                path = _download_flow(server, flow.id, td)
                ds, _ = extract_display_settings_from_tflx(path)
            finally:
                shutil.rmtree(td, ignore_errors=True)
        else:
            return jsonify({"ok": False, "error": "Se requiere 'flow' o 'display_settings'."}), 400

        report = inspect_display_settings(ds)
        return jsonify({"ok": True, "reporte": report})
    except Exception as e:
        logger.exception("Error inspeccionando displaySettings")
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/patch_display_settings", methods=["POST"])
@require_module("migracion")
def api_patch_display_settings():
    """
    Corrige displaySettings de un flujo.
    Body: {
      "flow": "nombre",
      "mode": "auto" | "replace",
      "good_settings": {...}  // solo si mode=replace
    }
    O para corregir un JSON directo (sin flujo):
    Body: { "display_settings": {...}, "mode": "auto" }
    """
    data = request.json or {}
    mode = data.get("mode", "auto")
    try:
        if "display_settings" in data and "flow" not in data:
            ds = data["display_settings"]
            if mode == "replace" and "good_settings" in data:
                fixed = copy.deepcopy(data["good_settings"])
                metodo = "reemplazo con settings proporcionados"
            else:
                fixed = fix_negative_ordinals(ds)
                metodo = "auto-corrección de ordinals negativos"
            return jsonify({
                "ok": True, "metodo": metodo,
                "display_settings_corregido": fixed
            })

        data["fix_display_settings"] = mode != "replace"
        if mode == "replace":
            if not isinstance(data.get("good_settings"), dict):
                return jsonify(ok=False, error="Falta good_settings válido."), 400
            data["display_settings_json"] = data["good_settings"]
        return api_migrate()
    except Exception as e:
        logger.exception("Error parcheando displaySettings")
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/compare_display_settings", methods=["POST"])
@require_module("migracion")
def api_compare_display_settings():
    """
    Compara dos displaySettings.
    Body: { "settings_a": {...}, "settings_b": {...} }
    O: { "flow_a": "nombre_a", "flow_b": "nombre_b" }
    """
    data = request.json or {}
    try:
        ds_a = data.get("settings_a")
        ds_b = data.get("settings_b")

        if not ds_a and "flow_a" in data:
            fn = data["flow_a"]
            flow = None
            for f in state["flows"]:
                if f.name.lower() == fn.lower():
                    flow = f; break
            if not flow:
                return jsonify({"ok": False, "error": f"Flujo A '{fn}' no encontrado."}), 404
            td = tempfile.mkdtemp()
            try:
                server = ensure_source_connected()
                path = _download_flow(server, flow.id, td)
                ds_a, _ = extract_display_settings_from_tflx(path)
            finally:
                shutil.rmtree(td, ignore_errors=True)

        if not ds_b and "flow_b" in data:
            fn = data["flow_b"]
            flow = None
            for f in state["flows"]:
                if f.name.lower() == fn.lower():
                    flow = f; break
            if not flow:
                return jsonify({"ok": False, "error": f"Flujo B '{fn}' no encontrado."}), 404
            td = tempfile.mkdtemp()
            try:
                server = ensure_source_connected()
                path = _download_flow(server, flow.id, td)
                ds_b, _ = extract_display_settings_from_tflx(path)
            finally:
                shutil.rmtree(td, ignore_errors=True)

        if not ds_a or not ds_b:
            return jsonify({
                "ok": False,
                "error": "Se requieren ambos settings (settings_a/settings_b o flow_a/flow_b)."
            }), 400

        diffs = compare_display_settings(ds_a, ds_b)
        return jsonify({"ok": True, "diferencias": diffs})
    except Exception as e:
        logger.exception("Error comparando displaySettings")
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/extract_display_settings", methods=["POST"])
@require_module("migracion")
def api_extract_display_settings():
    """
    Extrae displaySettings de un flujo.
    Body: { "flow": "nombre" }
    """
    data = request.json or {}
    fn = data.get("flow", "")
    try:
        flow = _flow_item_by_name(fn)
    except ValueError as exc:
        return _json_error(exc)
    if not flow:
        return jsonify({"ok": False, "error": f"Flujo '{fn}' no encontrado."}), 404
    td = tempfile.mkdtemp()
    try:
        server = ensure_source_connected()
        path = _download_flow(server, flow.id, td)
        ds, entry_name = extract_display_settings_from_tflx(path)
        return jsonify({"ok": True, "display_settings": ds, "entry": entry_name})
    except Exception as e:
        logger.exception("Error extrayendo displaySettings")
        return jsonify({"ok": False, "error": str(e)}), 500
    finally:
        shutil.rmtree(td, ignore_errors=True)

@app.route("/api/compare_flows", methods=["POST"])
@require_module("migracion")
def api_compare_flows():
    """
    Compara dos flujos.
    Body: { "flow_a": {...}, "flow_b": {...} }
    O: { "flow_name_a": "nombre", "flow_name_b": "nombre" }
    """
    data = request.json or {}
    try:
        fa = data.get("flow_a")
        fb = data.get("flow_b")

        if not fa and "flow_name_a" in data:
            fn = data["flow_name_a"]
            flow = None
            for f in state["flows"]:
                if f.name.lower() == fn.lower():
                    flow = f; break
            if not flow:
                return jsonify({"ok": False, "error": f"Flujo A '{fn}' no encontrado."}), 404
            td = tempfile.mkdtemp()
            try:
                server = ensure_source_connected()
                path = _download_flow(server, flow.id, td)
                fa, _ = extract_flow_json_from_tflx(path)
            finally:
                shutil.rmtree(td, ignore_errors=True)

        if not fb and "flow_name_b" in data:
            fn = data["flow_name_b"]
            flow = None
            for f in state["flows"]:
                if f.name.lower() == fn.lower():
                    flow = f; break
            if not flow:
                return jsonify({"ok": False, "error": f"Flujo B '{fn}' no encontrado."}), 404
            td = tempfile.mkdtemp()
            try:
                server = ensure_source_connected()
                path = _download_flow(server, flow.id, td)
                fb, _ = extract_flow_json_from_tflx(path)
            finally:
                shutil.rmtree(td, ignore_errors=True)

        if not fa or not fb:
            return jsonify({"ok": False, "error": "Se requieren ambos flujos."}), 400

        diffs = compare_flows(fa, fb)
        return jsonify({"ok": True, "diferencias": diffs})
    except Exception as e:
        logger.exception("Error comparando flujos")
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/migrate", methods=["POST"])
@require_module("migracion")
def api_migrate():
    data = request.json
    fn = data.get("flow", "")
    dp = data.get("dest_project", "")
    op = data.get("output_project", "")
    dry = data.get("dry_run", False)
    excel_replacements = data.get("excel_replacements", [])
    cloud = data.get("cloud", None)              # plantilla OneDrive/SharePoint
    ds_rebind = data.get("ds_rebind", [])        # reapuntado de fuentes publicadas
    viewers = data.get("viewers", [])            # ids de usuarios con permiso de VER
    note = data.get("note", "")                  # nota del paso a producción
    _u = current_user() or {}
    executor = _u.get("username") or _u.get("email") or "usuario"
    # ── Nuevos parámetros v4.6 ──
    fix_ds = data.get("fix_display_settings", False)
    ds_override = data.get("display_settings_json", None)

    for px in ["explorer/", "explorar/", "explore/"]:
        if op.lower().startswith(px):
            op = op[len(px):]
            break

    try:
        flow = _flow_item_by_name(fn)
    except ValueError as exc:
        return _json_error(exc)
    if not flow:
        return jsonify({"ok": False, "error": f"Flujo '{fn}' no encontrado."}), 404

    hr = []
    if CONFIG["SOURCE_HOST"] and CONFIG["DEST_HOST"]:
        hr.append((CONFIG["SOURCE_HOST"], CONFIG["DEST_HOST"]))
    if CONFIG["DB_SOURCE_HOST"] and CONFIG["DB_DEST_HOST"]:
        hr.append((CONFIG["DB_SOURCE_HOST"], CONFIG["DB_DEST_HOST"]))

    guard = operation_guard(f"flow:{flow.id}")
    try:
        guard.__enter__()
    except OperationConflict as exc:
        return jsonify({"ok": False, "error_kind": "CONFLICT", "error": str(exc)}), 409
    dest = None
    td = tempfile.mkdtemp()
    logs = []
    try:
        logs.append({"type": "info", "msg": "Verificando conexión a Test..."})
        try:
            source = ensure_source_connected()
            logs.append({"type": "success", "msg": "Conexión a Test OK"})
        except Exception as e:
            logs.append({"type": "error", "msg": f"Error reconectando: {e}"})
            raise

        logs.append({"type": "info", "msg": "Conectando a Producción..."})
        dest = _server_conn("dest")
        logs.append({"type": "success", "msg": f"Conectado a Producción (API v{dest.version})"})

        logs.append({"type": "info", "msg": f"Buscando carpeta '{dp}'..."})
        dproj = find_project(dest, dp)
        logs.append({"type": "success", "msg": f"Flujo irá a {dproj.name}"})

        logs.append({"type": "info", "msg": f"Buscando carpeta salida '{op}'..."})
        oproj = find_project(dest, op)
        logs.append({"type": "success", "msg": f"Salida irá a {oproj.name}"})

        logs.append({"type": "info", "msg": f"Descargando '{flow.name}'..."})
        fp = None
        retries = 2
        for attempt in range(retries + 1):
            try:
                fp = _download_flow(source, flow.id, td)
                sz = os.path.getsize(fp)
                if sz < 100:
                    raise ValueError(f"Archivo muy pequeño ({sz} bytes)")
                with zipfile.ZipFile(fp, "r") as tz:
                    if tz.testzip():
                        raise zipfile.BadZipFile("Paquete corrupto")
                break
            except Exception as dle:
                if attempt < retries:
                    logs.append({
                        "type": "warning",
                        "msg": f"Reintentando descarga ({attempt+1}/{retries})..."
                    })
                    _tb_reset("source")   # sesión fresca para el reintento de descarga
                    state["source_server"] = _server_conn("source")
                    source = state["source_server"]
                    if fp and os.path.exists(fp):
                        os.remove(fp)
                else:
                    raise ValueError(
                        f"No se pudo descargar tras {retries+1} intentos: {dle}")

        sz = os.path.getsize(fp)
        logs.append({"type": "success", "msg": f"Descargado ({sz/1024:.1f} KB)"})

        logs.append({"type": "info", "msg": "Parcheando conexiones, salidas y displaySettings..."})
        try:
            dest_ds_list = _dest_ds_full()       # fuentes de Prod con su contentUrl real
        except Exception as e:
            raise ValueError("No se pudieron validar las fuentes de Producción.") from e
        pp, hc, oc, ec, ds_fixed = patch_tflx(
            fp, hr, oproj.name, oproj.id,
            excel_replacements=excel_replacements, cloud=cloud,
            fix_display_settings=fix_ds,
            display_settings_override=ds_override,
            ds_rebind=ds_rebind, dest_ds=dest_ds_list
        )
        ds_msg = ", displaySettings corregido" if ds_fixed else ""
        logs.append({
            "type": "success",
            "msg": f"Parcheo: {hc} hosts, {oc} salidas, {ec} excel->cloud{ds_msg}"
        })

        snapshot = _snapshot_prod_content(dest.flows, flow.name, dproj.id)
        if dry:
            return jsonify(ok=True, dry_run=True, flow=flow.name, dest_project=dp,
                           output_project=op, host_count=hc, output_count=oc, logs=logs)
        from .backups import backup_content
        backup = backup_content(dest, dest.flows, snapshot, "flow")
        if backup:
            logs.append({"type": "info", "msg": f"Respaldo previo conservado en {backup}"})
        logs.append({"type": "info", "msg": "Publicando en Producción..."})
        try:
            nf = TSC.FlowItem(project_id=dproj.id, name=flow.name)
        except TypeError:
            nf = TSC.FlowItem(dproj.id)
            nf.name = flow.name
        pub = dest.flows.publish(nf, pp, mode=TSC.Server.PublishMode.Overwrite)
        state.pop("prod_content_flow", None)
        from .permissions import _content_perm_invalidate
        _content_perm_invalidate("dest")
        logs.append({"type": "success", "msg": "Flujo publicado correctamente."})

        # ── Nota del paso a producción + permisos de visualización ──
        for typ, m in _apply_prod_extras(dest, dest.flows, pub, _prod_note(note, executor), viewers, snapshot):
            logs.append({"type": typ, "msg": m})

        conns = []
        try:
            dest.flows.populate_connections(pub)
            for c in getattr(pub, "connections", []) or []:
                a = getattr(c, "server_address", "") or ""
                t = getattr(c, "connection_type", "?")
                ok = not (CONFIG["SOURCE_HOST"] and CONFIG["SOURCE_HOST"].lower() in a.lower())
                conns.append({"type": t, "address": a, "ok": ok})
                if not ok:
                    logs.append({"type": "warning", "msg": f"La conexión publicada aún apunta al host de origen: {a}"})
        except Exception as exc:
            logs.append({"type": "warning", "msg": "El flujo se publicó, pero no se pudieron verificar sus conexiones."})

        warning_count = sum(1 for row in logs if row.get("type") == "warning")
        return jsonify({
            "ok": True,
            "state": "COMPLETED_WITH_WARNINGS" if warning_count else "COMPLETED",
            "dry_run": False, "flow": flow.name,
            "published_id": pub.id,
            "dest_project": dproj.name, "output_project": oproj.name,
            "host_count": hc, "output_count": oc,
            "excel_count": ec, "display_settings_fixed": ds_fixed,
            "connections": conns, "logs": logs,
            "report": {"advertencias": warning_count, "conexiones": len(conns)},
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        })
    except Exception as e:
        logger.exception("Error en migración")
        payload, status = api_error(e, fn, logs=logs)
        logs.append({"type": "error", "msg": payload["error"]})
        payload["logs"] = logs
        return jsonify(payload), status
    finally:
        tb_disconnect(dest)
        shutil.rmtree(td, ignore_errors=True)
        guard.__exit__(None, None, None)

@app.route("/api/wb/deps", methods=["POST"])
@require_module("libros")
def api_wb_deps():
    """Fuentes publicadas que usa un libro, verificadas contra Producción (para elegir el enlace)."""
    import difflib
    data = request.json or {}
    cid = data.get("id", "")
    if not cid:
        return jsonify({"ok": False, "error": "Falta el libro."}), 400
    td = tempfile.mkdtemp()
    try:
        s = ensure_source_connected()
        wbitem = s.workbooks.get_by_id(cid)
        path = _download_content(s, s.workbooks, cid, td, ".twbx", include_extract=True)
        twb_bytes = _read_twb_bytes(path)
        deps = find_workbook_ds_deps(twb_bytes)
        filters = find_workbook_filters(twb_bytes)
        saved_fp = load_filter_perms().get(getattr(wbitem, "name", "") or "", {})
        full = _dest_ds_full()               # [{name, project, content_url}]
        by_name = {}
        for d in full:
            by_name.setdefault(d["name"].lower(), []).append((d["name"], d["project"], d["content_url"]))
        by_repo = {}
        for d in full:
            by_repo.setdefault(_ds_repo_id(d["name"]), (d["name"], d["project"], d["content_url"]))
        all_names = [d["name"] for d in full]

        def sug(t):
            return {"name": t[0], "project": t[1], "content_url": t[2]}

        out = []
        for d in deps:
            cap = d.get("caption") or ""
            rid = d.get("repo_id") or ""
            matches = by_name.get(cap.lower(), [])
            suggestion = None
            # match preferente por contentUrl real (repo_id), si la fuente ya está en Prod
            byrepo = by_repo.get(rid) or by_repo.get(_ds_repo_id(cap))
            if any(m[2] == rid for m in matches if m[2]):
                status = "ok"; suggestion = sug(next(m for m in matches if m[2] == rid))
            elif byrepo:
                status = "ok"; suggestion = sug(byrepo)
            elif len(matches) == 1:
                status = "other_project"; suggestion = sug(matches[0])
            elif len(matches) > 1:
                status = "ambiguous"; suggestion = sug(matches[0])
            else:
                status = "missing"
                close = difflib.get_close_matches(cap, all_names, n=1, cutoff=0.6)
                if close:
                    t = next((x for x in full if x["name"] == close[0]), None)
                    if t:
                        suggestion = {"name": t["name"], "project": t["project"], "content_url": t["content_url"]}
            out.append({"caption": cap, "repo_id": rid, "status": status, "suggestion": suggestion})
        all_ds = sorted([{"name": d["name"], "project": d["project"], "content_url": d["content_url"]}
                         for d in full], key=lambda x: x["name"].lower())
        return jsonify({"ok": True, "deps": out, "all_datasources": all_ds, "count": len(out),
                        "filters": filters, "filter_perms": saved_fp,
                        "users": _dest_users()})
    except Exception as e:
        logger.exception("Error dependencias libro")
        return _json_error(e, cid)
    finally:
        shutil.rmtree(td, ignore_errors=True)

@app.route("/api/ds/list", methods=["POST"])
@require_module("fuentes")
def api_ds_list():
    try:
        force = bool((request.json or {}).get("force"))
        now = time.time()
        items = state.get("source_ds_items")
        if force or items is None or now - state.get("source_ds_loaded_at", 0) > 120:
            items = tb_call("source", lambda s: sorted(
                [{"id": d.id, "name": d.name, "project_name": getattr(d, "project_name", "")}
                 for d in TSC.Pager(s.datasources)], key=lambda x: x["name"].lower()))
            state["source_ds_items"] = items
            state["source_ds_loaded_at"] = now
        return jsonify({"ok": True, "items": items, "count": len(items)})
    except Exception as e:
        logger.exception("Error listando fuentes")
        return _json_error(e)

@app.route("/api/wb/list", methods=["POST"])
@require_module("libros")
def api_wb_list():
    try:
        force = bool((request.json or {}).get("force"))
        now = time.time()
        items = state.get("source_wb_items")
        if force or items is None or now - state.get("source_wb_loaded_at", 0) > 120:
            items = tb_call("source", lambda s: sorted(
                [{"id": w.id, "name": w.name, "project_name": getattr(w, "project_name", "")}
                 for w in TSC.Pager(s.workbooks)], key=lambda x: x["name"].lower()))
            state["source_wb_items"] = items
            state["source_wb_loaded_at"] = now
        return jsonify({"ok": True, "items": items, "count": len(items)})
    except Exception as e:
        logger.exception("Error listando libros")
        return _json_error(e)

@app.route("/api/ds/migrate", methods=["POST"])
@require_module("fuentes")
def api_ds_migrate():
    data = request.json or {}
    cid = data.get("id", ""); dp = data.get("dest_project", "")
    if not cid or not dp:
        return jsonify({"ok": False, "error": "Falta la fuente o la carpeta destino."}), 400
    _u = current_user() or {}
    ex = _u.get("username") or _u.get("email") or "usuario"
    try:
        with operation_guard(f"ds:{cid}"):
            return jsonify(_migrate_content("ds", cid, dp, data.get("dry_run", False),
                                            viewers=data.get("viewers", []),
                                            note=data.get("note", ""), executor=ex))
    except OperationConflict as e:
        return jsonify({"ok": False, "error_kind": "CONFLICT", "error": str(e)}), 409
    except Exception as e:
        logger.exception("Error migrando fuente")
        return _json_error(e, cid)

@app.route("/api/wb/migrate", methods=["POST"])
@require_module("libros")
def api_wb_migrate():
    data = request.json or {}
    cid = data.get("id", ""); dp = data.get("dest_project", "")
    if not cid or not dp:
        return jsonify({"ok": False, "error": "Falta el libro o la carpeta destino."}), 400
    _u = current_user() or {}
    ex = _u.get("username") or _u.get("email") or "usuario"
    try:
        with operation_guard(f"wb:{cid}"):
            return jsonify(_migrate_content("wb", cid, dp, data.get("dry_run", False),
                                            wb_rebind=data.get("wb_rebind"),
                                            viewers=data.get("viewers", []),
                                            note=data.get("note", ""), executor=ex,
                                            filter_perms=data.get("filter_perms")))
    except OperationConflict as e:
        return jsonify({"ok": False, "error_kind": "CONFLICT", "error": str(e)}), 409
    except Exception as e:
        logger.exception("Error migrando libro")
        return _json_error(e, cid)

@app.route("/scheduler")
@require_admin
def scheduler_page():
    return redirect("/")

@app.route("/api/sched/connect", methods=["POST"])
@require_admin
def api_sched_connect():
    try:
        s = sched_connect()
        scheds = sorted(
            [_schedule_to_dict(sc) for sc in TSC.Pager(s.schedules)],
            key=lambda x: x["name"]
        )
        fls = sorted(
            [_flow_to_dict(f) for f in TSC.Pager(s.flows)],
            key=lambda x: x["name"]
        )
        dss = sorted(
            [_ds_to_dict(d) for d in TSC.Pager(s.datasources)],
            key=lambda x: x["name"]
        )
        return jsonify({
            "ok": True, "api_version": s.version,
            "schedules": scheds, "schedule_count": len(scheds),
            "flows": fls, "flow_count": len(fls),
            "datasources": dss, "datasource_count": len(dss),
        })
    except Exception as e:
        logger.exception("Error conectando scheduler")
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/sched/disconnect", methods=["POST"])
@require_admin
def api_sched_disconnect():
    tb_disconnect(sched_state["server"])
    sched_state["server"] = None
    sched_state["connected"] = False
    return jsonify({"ok": True})

@app.route("/api/sched/schedules")
@require_admin
def api_sched_list():
    try:
        s = sched_ensure()
        scheds = sorted(
            [_schedule_to_dict(sc) for sc in TSC.Pager(s.schedules)],
            key=lambda x: x["name"]
        )
        return jsonify({"ok": True, "schedules": scheds, "count": len(scheds)})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/sched/tasks/<schedule_id>")
@require_admin
def api_sched_tasks(schedule_id):
    try:
        s = sched_ensure()
        tasks = []
        try:
            for t in s.schedules.get_extract_refresh_tasks(schedule_id):
                tasks.append({
                    "id": getattr(t, "id", ""),
                    "type": "extract",
                    "priority": getattr(t, "priority", ""),
                    "schedule_id": schedule_id,
                })
        except Exception:
            pass
        return jsonify({"ok": True, "tasks": tasks, "count": len(tasks)})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/sched/create", methods=["POST"])
@require_admin
def api_sched_create():
    from datetime import time as dt_time
    data = request.json
    name = data.get("name", "")
    freq = data.get("frequency", "Daily")
    hour = int(data.get("hour", 6))
    minute = int(data.get("minute", 0))
    priority = int(data.get("priority", 50))
    stype = data.get("schedule_type", "Flow")
    exec_order = data.get("execution_order", "Parallel")
    try:
        s = sched_ensure()
        start = dt_time(hour, minute)
        if freq == "Hourly":
            eh = int(data.get("end_hour", 23))
            em = int(data.get("end_minute", 0))
            iv = int(data.get("interval_value", 1))
            interval = TSC.HourlyInterval(
                start_time=start, end_time=dt_time(eh, em), interval_value=iv
            )
        elif freq == "Weekly":
            dm = {
                "Sunday": TSC.IntervalItem.Day.Sunday,
                "Monday": TSC.IntervalItem.Day.Monday,
                "Tuesday": TSC.IntervalItem.Day.Tuesday,
                "Wednesday": TSC.IntervalItem.Day.Wednesday,
                "Thursday": TSC.IntervalItem.Day.Thursday,
                "Friday": TSC.IntervalItem.Day.Friday,
                "Saturday": TSC.IntervalItem.Day.Saturday,
            }
            days = [dm[d] for d in data.get("days", []) if d in dm]
            if not days:
                days = [TSC.IntervalItem.Day.Monday]
            interval = TSC.WeeklyInterval(start, *days)
        elif freq == "Monthly":
            dom = int(data.get("day_of_month", 1))
            interval = TSC.MonthlyInterval(start_time=start, interval_value=dom)
        else:
            interval = TSC.DailyInterval(start_time=start)
        ns = TSC.ScheduleItem(name, priority, stype, exec_order, interval)
        created = s.schedules.create(ns)
        return jsonify({"ok": True, "schedule": _schedule_to_dict(created)})
    except Exception as e:
        logger.exception("Error creando schedule")
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/sched/update", methods=["POST"])
@require_admin
def api_sched_update():
    from datetime import time as dt_time
    data = request.json
    sid = data.get("schedule_id", "")
    try:
        s = sched_ensure()
        sched = s.schedules.get_by_id(sid)
        if data.get("name"):
            sched.name = data["name"]
        if data.get("priority"):
            sched.priority = int(data["priority"])
        if data.get("state"):
            sched.state = data["state"]
        if data.get("frequency"):
            freq = data["frequency"]
            hour = int(data.get("hour", 6))
            minute = int(data.get("minute", 0))
            start = dt_time(hour, minute)
            if freq == "Hourly":
                eh = int(data.get("end_hour", 23))
                em = int(data.get("end_minute", 0))
                iv = int(data.get("interval_value", 1))
                sched.interval_item = TSC.HourlyInterval(
                    start_time=start, end_time=dt_time(eh, em), interval_value=iv
                )
            elif freq == "Weekly":
                dm = {
                    "Sunday": TSC.IntervalItem.Day.Sunday,
                    "Monday": TSC.IntervalItem.Day.Monday,
                    "Tuesday": TSC.IntervalItem.Day.Tuesday,
                    "Wednesday": TSC.IntervalItem.Day.Wednesday,
                    "Thursday": TSC.IntervalItem.Day.Thursday,
                    "Friday": TSC.IntervalItem.Day.Friday,
                    "Saturday": TSC.IntervalItem.Day.Saturday,
                }
                days = [dm[d] for d in data.get("days", []) if d in dm]
                if not days:
                    days = [TSC.IntervalItem.Day.Monday]
                sched.interval_item = TSC.WeeklyInterval(start, *days)
            elif freq == "Monthly":
                dom = int(data.get("day_of_month", 1))
                sched.interval_item = TSC.MonthlyInterval(
                    start_time=start, interval_value=dom
                )
            else:
                sched.interval_item = TSC.DailyInterval(start_time=start)
            sched.frequency = freq
        updated = s.schedules.update(sched)
        return jsonify({"ok": True, "schedule": _schedule_to_dict(updated)})
    except Exception as e:
        logger.exception("Error actualizando schedule")
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/sched/delete", methods=["POST"])
@require_admin
def api_sched_delete():
    data = request.json
    sid = data.get("schedule_id", "")
    try:
        s = sched_ensure()
        s.schedules.delete(sid)
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/sched/assign", methods=["POST"])
@require_admin
def api_sched_assign():
    data = request.json
    sid = data.get("schedule_id", "")
    ct = data.get("content_type", "flow")
    cid = data.get("content_id", "")
    try:
        s = sched_ensure()
        if ct == "flow":
            _assign_flow_to_schedule(s, sid, cid)
        elif ct == "datasource":
            _assign_ds_to_schedule(s, sid, cid)
        elif ct == "workbook":
            _assign_wb_to_schedule(s, sid, cid)
        else:
            return jsonify({"ok": False, "error": "Tipo no soportado."}), 400
        return jsonify({"ok": True, "message": "Asignado correctamente al schedule."})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/sched/run_now", methods=["POST"])
@require_admin
def api_sched_run_now():
    data = request.json
    ctype = data.get("content_type", "flow")
    cid = data.get("content_id", "")
    try:
        s = sched_ensure()
        if ctype == "flow":
            flow = s.flows.get_by_id(cid)
            job = s.flows.refresh(flow)
            return jsonify({
                "ok": True, "job_id": job.id,
                "message": f"Flujo ejecutado. Job: {job.id}"
            })
        elif ctype == "datasource":
            ds = s.datasources.get_by_id(cid)
            job = s.datasources.refresh(ds)
            return jsonify({
                "ok": True, "job_id": job.id,
                "message": f"Extracto refrescado. Job: {job.id}"
            })
        else:
            return jsonify({"ok": False, "error": "Tipo no soportado."}), 400
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/sched/jobs")
@require_admin
def api_sched_jobs():
    try:
        s = sched_ensure()
        jobs = []
        for j in TSC.Pager(s.jobs):
            jobs.append({
                "id": j.id,
                "type": getattr(j, "type", ""),
                "status": getattr(j, "status", ""),
                "created_at": str(getattr(j, "created_at", "")),
                "completed_at": str(getattr(j, "completed_at", "")),
                "title": getattr(j, "title", "") or "",
            })
            if len(jobs) >= 100:
                break
        return jsonify({"ok": True, "jobs": jobs, "count": len(jobs)})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("", 0))
        return s.getsockname()[1]
