from flask import Blueprint
import os
import shutil
import tempfile
from ..logging_setup import log_operation
from flask import jsonify, request
from ..core import OperationConflict, logger, operation_guard
from ..auth import current_user, require_module
from ..errors import api_error
from ..tableau import _download_flow, ensure_source_connected
from ..flow_migration import migrate_flow
from ..flow_settings import extract_flow_json_from_tflx
from ..flow_connections import _attach_sheets, extract_cloud_template, find_excel_connections, inspect_nodes
from .common import _json_error
from ..flow_analysis import _flow_item_by_name, _cached_flow_json

bp = Blueprint("flows", __name__)

@bp.route("/api/inspect", methods=["POST"])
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
        flow_json, _ = extract_flow_json_from_tflx(path)
        return jsonify(ok=True, nodes=inspect_nodes(flow_json), file=os.path.basename(path))
    except Exception as exc:
        logger.exception("Error en inspección.")
        return _json_error(exc, fn)
    finally:
        shutil.rmtree(td, ignore_errors=True)



@bp.route("/api/detect_excel", methods=["POST"])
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



@bp.route("/api/extract_cloud_template", methods=["POST"])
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
        return _json_error(e)
    finally:
        shutil.rmtree(td, ignore_errors=True)



@bp.route("/api/migrate", methods=["POST"])
@require_module("migracion")
@log_operation
def api_migrate():
    data = request.json
    fn = data.get("flow", "")
    logs = []
    try:
        flow = _flow_item_by_name(fn)
        if not flow:
            return jsonify(ok=False, error=f"Flujo '{fn}' no encontrado."), 404
        user = current_user() or {}
        executor = user.get("username") or user.get("email") or "usuario"
        with operation_guard(f"flow:{flow.id}"):
            return jsonify(migrate_flow(flow, data, executor, logs))
    except OperationConflict as exc:
        return jsonify(ok=False, error_kind="CONFLICT", error=str(exc)), 409
    except Exception as exc:
        logger.exception("Error en migración de flujo.")
        payload, status = api_error(exc, fn, logs=logs)
        logs.append({"type": "error", "msg": payload["error"]})
        return jsonify(payload), status
