from flask import Blueprint
import shutil
import tempfile
from ..logging_setup import log_operation
from flask import jsonify, request
from ..core import OperationConflict, logger, operation_guard
from ..auth import current_user, require_module
from ..tableau import _dest_ds_full, _dest_users, _download_content, ensure_source_connected, source_catalogue
from ..workbooks import _ds_repo_id, _migrate_content, _read_twb_bytes, find_workbook_ds_deps, find_workbook_filters, load_filter_perms
from .common import _json_error

bp = Blueprint("workbooks", __name__)

@bp.route("/api/wb/deps", methods=["POST"])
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



@bp.route("/api/wb/list", methods=["POST"])
@require_module("libros")
def api_wb_list():
    try:
        force = bool((request.json or {}).get("force"))
        items = source_catalogue("wb", force)
        return jsonify({"ok": True, "items": items, "count": len(items)})
    except Exception as e:
        logger.exception("Error listando libros")
        return _json_error(e)



@bp.route("/api/wb/migrate", methods=["POST"])
@require_module("libros")
@log_operation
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
