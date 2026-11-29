from flask import Blueprint
import json
import os
from flask import current_app, jsonify, redirect, render_template, request
from uuid import uuid4
from ..paths import runtime_root, safe_filename
from ..logging_setup import redact
from ..core import CONFIG, OperationConflict, __version__, logger, operation_guard, resource_path, state
from ..auth import current_user, login_required, require_module
from ..tableau import _dest_users, tableau_client, _tb_reset, destination_projects, source_flows
from .common import _json_error
from ..flow_analysis import _FLOW_ANALYSIS_CACHE

bp = Blueprint("system", __name__)

@bp.route("/")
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



@bp.route("/api/config")
@login_required
def api_config():
    safe = {k: v for k, v in CONFIG.items() if "PAT_VALUE" not in k}
    safe["connected"] = state.get("connected", False)
    return jsonify(safe)



@bp.route("/api/projects", methods=["POST"])
@login_required
def api_projects():
    """Carpetas (proyectos) del servidor destino, para el árbol de carpetas."""
    try:
        projects = destination_projects()
        return jsonify({"ok": True, "projects": projects})
    except Exception as e:
        logger.exception("Error cargando carpetas de Tableau")
        return _json_error(e)



@bp.route("/api/dest_users", methods=["GET", "POST"])
@login_required
def api_dest_users():
    """Usuarios de Tableau (destino) para el multiselección de permisos de visualización."""
    try:
        return jsonify({"ok": True, "users": _dest_users()})
    except Exception as e:
        logger.exception("Error cargando usuarios de Producción")
        return _json_error(e)



@bp.route("/api/connect", methods=["POST"])
@require_module("migracion")
def api_connect():
    try:
        data = request.json or {}
        force = bool(data.get("force"))
        if force:
            state.invalidate("dest_ds_full")
            _FLOW_ANALYSIS_CACHE.clear()
        flows = source_flows(force)
        try:
            projects = destination_projects(force)
        except Exception:
            logger.warning("No se pudieron listar proyectos de Producción.", exc_info=True)
            projects = []
        fn = sorted(f.name for f in flows)
        state["connected"] = True
        return jsonify({
            "ok": True, "api_version": tableau_client("source").version,
            "flows": fn, "flow_count": len(fn),
            "projects": projects, "project_count": len(projects)
        })
    except Exception as e:
        logger.exception("Error al conectar")
        return _json_error(e)



@bp.route("/api/disconnect", methods=["POST"])
@require_module("migracion")
def api_disconnect():
    try:
        with operation_guard("__configuration__"):
            _tb_reset("source")
            _tb_reset("dest")
            state["connected"] = False
        return jsonify({"ok": True})
    except OperationConflict as exc:
        return jsonify(ok=False, error=str(exc)), 409


@bp.route("/healthz")
def health():
    return jsonify(ok=True)


@bp.route("/api/desktop/downloads", methods=["POST"])
@login_required
def prepare_download():
    if not current_app.config.get("DESKTOP"):
        return jsonify(ok=False, error="La descarga nativa requiere la aplicación de escritorio."), 404
    name = request.json.get("name")
    content = request.json.get("content")
    if not isinstance(name, str) or not isinstance(content, str):
        return jsonify(ok=False, error="La descarga requiere nombre y contenido."), 400
    root = runtime_root().resolve()
    downloads = root / "downloads"
    if not downloads.resolve().is_relative_to(root):
        return jsonify(ok=False, error="La carpeta de descargas queda fuera de los datos locales."), 400
    folder = downloads / uuid4().hex
    folder.mkdir(mode=0o700, parents=True)
    path = folder / safe_filename(name)
    path.write_text(redact(content), encoding="utf-8")
    return jsonify(ok=True, path=str(path))
