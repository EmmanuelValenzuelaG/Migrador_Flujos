from flask import Blueprint
from ..logging_setup import log_operation
from flask import jsonify, request
from ..core import OperationConflict, logger, operation_guard
from ..auth import current_user, require_module
from ..tableau import _dest_ds_full, source_catalogue
from ..flow_connections import find_sqlproxy_refs
from ..workbooks import _migrate_content
from .common import _json_error
from ..flow_analysis import _flow_item_by_name, _cached_flow_json

bp = Blueprint("datasources", __name__)

@bp.route("/api/check_datasources", methods=["POST"])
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



@bp.route("/api/ds/list", methods=["POST"])
@require_module("fuentes")
def api_ds_list():
    try:
        force = bool((request.json or {}).get("force"))
        items = source_catalogue("ds", force)
        return jsonify({"ok": True, "items": items, "count": len(items)})
    except Exception as e:
        logger.exception("Error listando fuentes")
        return _json_error(e)



@bp.route("/api/ds/migrate", methods=["POST"])
@require_module("fuentes")
@log_operation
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
