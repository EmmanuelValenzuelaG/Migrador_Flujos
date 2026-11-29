from flask import Blueprint
import copy
import shutil
import tempfile
from ..logging_setup import log_operation
from flask import jsonify, request
from ..core import logger
from ..auth import require_module
from ..tableau import _download_flow, ensure_source_connected, source_flows
from ..flow_settings import compare_display_settings, compare_flows, extract_display_settings_from_tflx, extract_flow_json_from_tflx, fix_negative_ordinals, inspect_display_settings
from .flows import api_migrate
from .common import _json_error
from ..flow_analysis import _flow_item_by_name

bp = Blueprint("flow_comparison", __name__)

@bp.route("/api/inspect_display_settings", methods=["POST"])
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
            for f in source_flows():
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
        return _json_error(e)



@bp.route("/api/patch_display_settings", methods=["POST"])
@require_module("migracion")
@log_operation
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
        return _json_error(e)



@bp.route("/api/compare_display_settings", methods=["POST"])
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
            for f in source_flows():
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
            for f in source_flows():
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
        return _json_error(e)



@bp.route("/api/extract_display_settings", methods=["POST"])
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
        return _json_error(e)
    finally:
        shutil.rmtree(td, ignore_errors=True)



@bp.route("/api/compare_flows", methods=["POST"])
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
            for f in source_flows():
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
            for f in source_flows():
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
        return _json_error(e)
