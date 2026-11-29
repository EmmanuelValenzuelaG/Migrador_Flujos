from flask import Blueprint
from flask import jsonify, request
from ..core import logger
from ..auth import require_module
from ..graph import GRAPH_LOCK, GRAPH_SCOPES, _graph_app, _graph_get, _graph_item_dict, _graph_token_silent, graph_logout, graph_state, start_device_login
from .common import _json_error

bp = Blueprint("onedrive", __name__)

@bp.route("/api/onedrive/status", methods=["POST"])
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
        return _json_error(e)



@bp.route("/api/onedrive/login", methods=["POST"])
@require_module("migracion")
def api_od_login():
    """Inicia device-code flow. Si ya hay token en caché, responde logged_in."""
    try:
        with GRAPH_LOCK:
            tok, user = _graph_token_silent()
            if tok:
                return jsonify({"ok": True, "logged_in": True, "account": user})
            worker = graph_state.get("thread")
            if worker and worker.is_alive():
                flow = graph_state["flow"]
            else:
                app_msal, _ = _graph_app()
                flow = app_msal.initiate_device_flow(scopes=GRAPH_SCOPES)
                if "user_code" not in flow:
                    return jsonify({"ok": False, "error": "Graph no inició la autorización."}), 500
                start_device_login(app_msal, flow)
        return jsonify({
            "ok": True, "logged_in": False,
            "user_code": flow["user_code"],
            "verification_uri": flow.get("verification_uri"),
            "message": "Abre la dirección indicada e ingresa el código.",
            "expires_in": flow.get("expires_in"),
        })
    except Exception as e:
        logger.exception("Error login OneDrive")
        return _json_error(e)



@bp.route("/api/onedrive/logout", methods=["POST"])
@require_module("migracion")
def api_od_logout():
    graph_logout()
    return jsonify({"ok": True})



@bp.route("/api/onedrive/list", methods=["POST"])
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
        return _json_error(e)



@bp.route("/api/onedrive/search", methods=["POST"])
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
        return _json_error(e)



@bp.route("/api/onedrive/sites", methods=["POST"])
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
        return _json_error(e)



@bp.route("/api/onedrive/drives", methods=["POST"])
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
        return _json_error(e)
