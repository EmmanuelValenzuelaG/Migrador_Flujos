from flask import Blueprint
import re
import tableauserverclient as TSC
from flask import jsonify, request
from ..core import logger
from ..auth import current_user, login_required, require_admin
from ..errors import api_error
from ..tableau import tableau_client, _server_users, find_project, tb_call
from ..permission_content import _content_current_viewers, _content_permissions_full
from ..permissions import copy_user_permissions, perm_apply, perm_preview, perm_source_load
from .common import _json_error

bp = Blueprint("permissions", __name__)

@bp.route("/api/perm_users", methods=["GET", "POST"])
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



@bp.route("/api/copy_permissions", methods=["POST"])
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



@bp.route("/api/perm/preview", methods=["POST"])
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



@bp.route("/api/perm/apply", methods=["POST"])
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



@bp.route("/api/perm/source", methods=["POST"])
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
    dest = tableau_client("dest")
    project_id = find_project(dest, dest_project).id if dest_project else None
    candidates = [x for x in TSC.Pager(getattr(dest, ep_name))
                  if (x.name or "").casefold() == (source_name or "").casefold()
                  and (not project_id or x.project_id == project_id)]
    if len(candidates) > 1:
        raise ValueError("Selecciona la carpeta destino para resolver contenido con nombres duplicados.")
    return (candidates[0].id if candidates else None), source_name



@bp.route("/api/content_viewers", methods=["POST"])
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



@bp.route("/api/content_permissions", methods=["POST"])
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
