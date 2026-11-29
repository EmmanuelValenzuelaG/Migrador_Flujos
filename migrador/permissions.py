"""Previsualización y copia de permisos entre cuentas Tableau."""
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
import time

import tableauserverclient as TSC

from .core import CONFIG, logger
from .errors import ERROR_TIP, _friendly_error, _tech_log, classify_tableau_error
from .permission_audit import _perm_audit
from .permission_cache import _SCAN_CACHE, _SCAN_FAILURES, _content_perm_invalidate
from .permission_rules import _caps_list, _grantee_kind
from .tableau import tableau_client

def _perm_content_targets(s):
    """(clave, etiqueta, endpoint) de los tipos de contenido con permisos."""
    return [("proyecto", "Proyecto", getattr(s, "projects", None)),
            ("libro", "Libro", getattr(s, "workbooks", None)),
            ("fuente", "Fuente", getattr(s, "datasources", None)),
            ("flujo", "Flujo", getattr(s, "flows", None))]

def _scan_failure(exc, label, resource):
    info = classify_tableau_error(exc)
    logger.warning("Permisos omitidos: %s %s (%s).", label, resource, info["kind"])
    return {"kind": info["kind"], "type": label, "name": resource, "target": "",
            "message": _friendly_error(info),
            "tip": ERROR_TIP.get(info["kind"], ERROR_TIP["UNKNOWN_ERROR"])}


def _scan_source_perms(s, source_id, server_key=None, force=False):
    """Escanea todo el contenido (paralelo) y devuelve los items donde el usuario
    ORIGEN tiene una regla EXPLÍCITA. Cada dict incluye caps y qué usuarios ya tienen
    regla en ese item (para calcular 'existente'). Reutiliza la conexión `s`."""
    cache_key = (server_key, source_id) if server_key else None
    now = time.time()
    cached = _SCAN_CACHE.get(cache_key) if cache_key else None
    if cached and cached[0] > now and not force:
        return [dict(x) for x in cached[1]]
    result = []
    scan_failures = []
    for key, label, ep in _perm_content_targets(s):
        if ep is None:
            continue
        try:
            items = list(TSC.Pager(ep))
        except Exception as exc:
            scan_failures.append(_scan_failure(exc, label, "Catálogo no leído"))
            continue

        def _fetch(it):
            try:
                ep.populate_permissions(it)
                rules = it.permissions or []
            except Exception as exc:
                info = classify_tableau_error(exc)
                failure = _scan_failure(exc, label, getattr(it, "name", it.id))
                _tech_log(action="scan_permission", rtype=key, rid=it.id,
                          rname=getattr(it, "name", ""), http=info["http"],
                          kind=info["kind"], result="omitted", detail=info["summary"])
                return {"failure": failure}
            src_caps = None
            user_ids = set()
            for rule in rules:
                g = rule.grantee
                if _grantee_kind(g) == "user":
                    user_ids.add(g.id)
                    if g.id == source_id:
                        src_caps = dict(rule.capabilities)
            if src_caps is None:
                return None
            return {"type": key, "label": label, "id": it.id,
                    "name": getattr(it, "name", it.id), "caps": src_caps,
                    "caps_list": _caps_list(src_caps), "grantees": user_ids,
                    "_item": it, "_ep": ep}

        with ThreadPoolExecutor(max_workers=max(1, min(8, int(CONFIG["PERMISSION_SCAN_WORKERS"])))) as tp:
            for r in tp.map(_fetch, items):
                if r and "failure" in r:
                    scan_failures.append(r["failure"])
                elif r:
                    result.append(r)
    if cache_key:
        _SCAN_FAILURES[cache_key] = scan_failures
        if not scan_failures:
            _SCAN_CACHE[cache_key] = (now + int(CONFIG["PERMISSION_SCAN_CACHE_TTL"]), [dict(x) for x in result])
        else:
            _SCAN_CACHE.pop(cache_key, None)
    return result

def perm_preview(server_key, source_id, target_ids):
    """Previsualiza: lista los permisos del origen y, por cada destino, si el permiso
    sería 'nuevo' o 'existente'. No aplica nada."""
    s = tableau_client(server_key)
    umap = {u.id: u for u in TSC.Pager(s.users)}
    if source_id not in umap:
        return {"ok": False, "error": "Usuario origen no encontrado en el servidor."}
    valid = [t for t in target_ids if t in umap]
    missing = [t for t in target_ids if t not in umap]
    tnames = {t: umap[t].name for t in valid}
    scan = _scan_source_perms(s, source_id, server_key=server_key)
    items = []
    n_new = n_exist = 0
    for r in scan:
        rts = []
        for t in valid:
            st = "existente" if t in r["grantees"] else "nuevo"
            if st == "nuevo":
                n_new += 1
            else:
                n_exist += 1
            rts.append({"id": t, "name": tnames[t], "state": st})
        items.append({"type": r["type"], "label": r["label"], "name": r["name"],
                      "caps": r["caps_list"], "targets": rts})
    group_preview = []
    try:
        src = umap[source_id]
        s.users.populate_groups(src)
        source_groups = list(src.groups or [])
        n_groups = len(source_groups)
        for target_id in valid:
            try:
                target = umap[target_id]
                s.users.populate_groups(target)
                current = {g.id for g in (target.groups or [])}
            except Exception:
                current = set()
            group_preview.append({
                "target": tnames[target_id],
                "new": [g.name for g in source_groups if g.id not in current],
                "existing": [g.name for g in source_groups if g.id in current],
            })
    except Exception:
        n_groups = 0
    items.sort(key=lambda x: (x["label"], (x["name"] or "").lower()))
    return {"ok": True, "source": {"id": source_id, "name": umap[source_id].name},
            "contents": len(items), "new": n_new, "existing": n_exist,
            "scan_failures": _SCAN_FAILURES.get((server_key, source_id), []),
            "groups": n_groups,
            "group_preview": group_preview,
            "missing": [{"id": m} for m in missing], "items": items}

def perm_source_load(server_key, source_id):
    """Devuelve permisos directos y heredados por el origen."""
    s = tableau_client(server_key)
    umap = {u.id: u for u in TSC.Pager(s.users)}
    if source_id not in umap:
        return {"ok": False, "error_kind": "NOT_FOUND",
                "error": "Usuario origen no encontrado en el servidor."}
    src = umap[source_id]
    scan_failures = []
    try:
        s.users.populate_groups(src)
        ugroups = {g.id: g.name for g in (src.groups or [])}
    except Exception as exc:
        ugroups = {}
        scan_failures.append(_scan_failure(exc, "Grupo", src.name))
    items, direct_scan = [], []
    for key, label, ep in _perm_content_targets(s):
        if ep is None:
            continue
        try:
            allitems = list(TSC.Pager(ep))
        except Exception as exc:
            scan_failures.append(_scan_failure(exc, label, "Catálogo no leído"))
            continue

        def _fetch(it):
            try:
                ep.populate_permissions(it)
                rules = it.permissions or []
            except Exception as exc:
                return {"failure": _scan_failure(exc, label, getattr(it, "name", it.id))}
            rows, direct_caps, user_ids = [], None, set()
            for rule in rules:
                g = rule.grantee
                gk = _grantee_kind(g)
                if gk == "user":
                    user_ids.add(g.id)
                if gk == "user" and g.id == source_id:
                    direct_caps = dict(rule.capabilities)
                    rows.append((_caps_list(rule.capabilities), "Directo"))
                elif gk == "group" and g.id in ugroups:
                    rows.append((_caps_list(rule.capabilities), "Grupo: " + ugroups[g.id]))
            if not rows:
                return None
            return {
                "name": getattr(it, "name", it.id),
                "rows": rows,
                "direct_caps": direct_caps,
                "user_ids": user_ids,
                "item": it,
            }

        with ThreadPoolExecutor(max_workers=max(1, min(8, int(CONFIG["PERMISSION_SCAN_WORKERS"])))) as tp:
            for res in tp.map(_fetch, allitems):
                if not res:
                    continue
                if "failure" in res:
                    scan_failures.append(res["failure"])
                    continue
                nm = res["name"]
                for caps, via in res["rows"]:
                    items.append({"type": key, "label": label, "name": nm,
                                  "caps": caps, "via": via})
                if res["direct_caps"] is not None:
                    direct_scan.append({
                        "type": key, "label": label, "id": res["item"].id,
                        "name": nm, "caps": res["direct_caps"],
                        "caps_list": _caps_list(res["direct_caps"]),
                        "grantees": res["user_ids"], "_item": res["item"], "_ep": ep,
                    })
    cache_key = (server_key, source_id)
    _SCAN_FAILURES[cache_key] = scan_failures
    if scan_failures:
        _SCAN_CACHE.invalidate(cache_key)
    else:
        _SCAN_CACHE[cache_key] = (time.time() + int(CONFIG["PERMISSION_SCAN_CACHE_TTL"]), direct_scan)
    items.sort(key=lambda x: (x["via"] != "Directo", x["label"], (x["name"] or "").lower()))
    return {"ok": True, "items": items, "groups": len(ugroups),
            "scan_failures": scan_failures, "group_names": list(ugroups.values()), "name": src.name}

def _copy_groups(s, umap, source_id, valid, per_target, failures, logs, executor, env):
    group_scan_failed = 0
    # ── Grupos del origen → destinos (no fatal) ──
    try:
        src = umap[source_id]
        s.users.populate_groups(src)
        pgroups = list(src.groups or [])
        for t in valid:
            try:
                target = umap[t]
                s.users.populate_groups(target)
                existing_groups = {g.id for g in (target.groups or [])}
            except Exception as exc:
                per_target[t]["errors"] += 1
                failures.append(_scan_failure(exc, "Grupo", umap[t].name))
                continue
            added_groups = 0
            for group in pgroups:
                if group.id in existing_groups:
                    continue
                try:
                    s.groups.add_user(group, t)
                    added_groups += 1
                except Exception as exc:
                    info = classify_tableau_error(exc)
                    if info["kind"] != "CONFLICT":
                        per_target[t]["errors"] += 1
                        failures.append({
                            "kind": info["kind"], "http": info["http"],
                            "type": "Grupo", "name": getattr(group, "name", group.id),
                            "target": umap[t].name, "action": "add_group",
                            "message": _friendly_error(info, getattr(group, "name", "")),
                            "tip": ERROR_TIP.get(info["kind"], ERROR_TIP["UNKNOWN_ERROR"]),
                        })
            per_target[t]["groups"] = added_groups
    except Exception as e:
        info = classify_tableau_error(e)
        group_scan_failed = 1
        logs.append(("warning", f"No se pudieron copiar grupos: {_friendly_error(info)}"))
        _tech_log(action="copy_groups", user=executor, env=env, http=info["http"],
                  kind=info["kind"], result="error", detail=info["summary"])
    return group_scan_failed


def _copy_explicit_rules(s, server_key, source_id, valid, only, per_target, umap, failures, executor, env):
    # Para escribir, comprueba las reglas actuales de cada recurso.
    scan = _scan_source_perms(s, source_id, server_key=server_key, force=True)
    scan_failures = _SCAN_FAILURES.get((server_key, source_id), [])
    failures.extend(scan_failures)
    if only:
        scan = [r for r in scan if r["id"] in only]
    for r in scan:
        ep = r["_ep"]; it = r["_item"]; caps = r["caps"]
        endpoint_desc = f"{r['type']}s/{r['id']}/permissions"
        for t in valid:
            if t in r["grantees"] and not only:
                per_target[t]["skipped"] += 1
                continue
            t0 = time.monotonic()
            try:
                rule = TSC.PermissionsRule(grantee=TSC.UserItem.as_reference(t), capabilities=caps)
                ep.update_permissions(it, [rule])
                per_target[t]["added"] += 1
                _tech_log(action="grant_permission", user=executor, env=env, method="PUT",
                          endpoint=endpoint_desc, rtype=r["type"], rid=r["id"], rname=r["name"],
                          grantee=umap[t].name, http=200, result="ok",
                          elapsed=f"{time.monotonic()-t0:.2f}s")
            except Exception as e:
                info = classify_tableau_error(e)
                per_target[t]["errors"] += 1
                failures.append({"kind": info["kind"], "http": info["http"],
                                 "type": r["label"], "name": r["name"], "id": r["id"],
                                 "target": umap[t].name, "action": "grant_permission",
                                 "message": _friendly_error(info, r["name"]),
                                 "tip": ERROR_TIP.get(info["kind"], ERROR_TIP["UNKNOWN_ERROR"])})
                _tech_log(action="grant_permission", user=executor, env=env, method="PUT",
                          endpoint=endpoint_desc, rtype=r["type"], rid=r["id"], rname=r["name"],
                          grantee=umap[t].name, http=info["http"], kind=info["kind"],
                          result="error", detail=info["summary"],
                          elapsed=f"{time.monotonic()-t0:.2f}s")
    return scan, scan_failures


def _audit_targets(per_target, logs, ts, executor, env, src_name):
    for target in per_target.values():
        status = "exitoso"
        if target["errors"]:
            status = "advertencia" if target["added"] else "error"
        _perm_audit(f"{ts} | user={executor} | env={env} | origen={src_name} | destino={target['name']} | "
                    f"grupos={target['groups']} | agregados={target['added']} | omitidos={target['skipped']} | "
                    f"errores={target['errors']} | resultado={status}")
        logs.append(("success" if status == "exitoso" else "warning",
                     f"{target['name']}: +{target['added']} permisos · {target['groups']} grupos · "
                     f"{target['skipped']} ya existían · {target['errors']} errores"))


def perm_apply(server_key, source_id, target_ids, executor="usuario", copy_groups=True, only_ids=None):
    """Aplica los permisos del origen a uno o varios destinos con tolerancia a fallas:
    ante un error en un recurso (p.ej. 500 de Tableau), lo clasifica, lo registra, marca
    el recurso como fallido y CONTINÚA con el resto (éxito parcial). `only_ids` reintenta
    solo esos ids de contenido. Registra bitácora funcional + logs técnicos saneados."""
    s = tableau_client(server_key)
    logs = []
    failures = []
    per_target = {}
    group_scan_failed = 0
    only = set(only_ids or [])
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    env = "Producción" if server_key == "dest" else ("Test/PreProd" if server_key == "source" else server_key)
    try:
        umap = {u.id: u for u in TSC.Pager(s.users)}
        if source_id not in umap:
            return {"ok": False, "error_kind": "VALIDATION_ERROR",
                    "error": "Usuario origen no encontrado en el servidor.", "state": "FAILED"}
        valid = [t for t in target_ids if t in umap]
        invalid = [t for t in target_ids if t not in umap]
        if not valid:
            return {"ok": False, "error_kind": "VALIDATION_ERROR",
                    "error": "Ningún usuario destino válido.", "state": "FAILED"}
        for t in valid:
            per_target[t] = {"name": umap[t].name, "added": 0, "skipped": 0, "groups": 0, "errors": 0}
        for t in invalid:
            failures.append({"kind": "NOT_FOUND", "http": 404, "type": "usuario",
                             "name": t, "target": t, "action": "validar_destino",
                             "message": "Usuario destino no existe en el servidor.",
                             "tip": ERROR_TIP["NOT_FOUND"]})

        if copy_groups and not only:
            group_scan_failed = _copy_groups(s, umap, source_id, valid, per_target,
                                             failures, logs, executor, env)
        scan, scan_failures = _copy_explicit_rules(s, server_key, source_id, valid, only,
                                                   per_target, umap, failures, executor, env)
        src_name = umap[source_id].name

        _audit_targets(per_target, logs, ts, executor, env, src_name)
        added = sum(v["added"] for v in per_target.values())
        errs = sum(v["errors"] for v in per_target.values()) + len(invalid) + len(scan_failures) + group_scan_failed
        skipped = sum(v["skipped"] for v in per_target.values())
        groups = sum(v["groups"] for v in per_target.values())
        if errs and (added or groups):
            state = "COMPLETED_WITH_WARNINGS"
        elif errs:
            state = "FAILED"
        else:
            state = "COMPLETED"
        if added or groups:
            _content_perm_invalidate(server_key)   # datos frescos tras cambiar permisos
        return {"ok": True, "state": state, "added": added, "groups": groups,
                "skipped": skipped, "errors": errs, "failures": failures,
                "targets": [{"id": k, **v} for k, v in per_target.items()],
                "report": {"origen": src_name, "ambiente": env, "ejecutor": executor,
                           "fecha": ts, "destinos": len(valid), "contenidos": len(scan),
                           "agregados": added, "existentes": skipped, "grupos": groups,
                           "fallidos": errs},
                "logs": [{"type": t, "msg": m} for t, m in logs]}
    except Exception as e:
        info = classify_tableau_error(e)
        _tech_log(action="perm_apply", user=executor, env=env, http=info["http"],
                  kind=info["kind"], result="fatal", detail=info["summary"])
        return {"ok": False, "state": "FAILED", "error_kind": info["kind"],
                "error": _friendly_error(info)}

def copy_user_permissions(server_key, parent_id, child_id, dry=False):
    """Compat: copia de un origen a un único destino (usa perm_preview/perm_apply)."""
    if dry:
        pv = perm_preview(server_key, parent_id, [child_id])
        if not pv.get("ok"):
            return pv
        return {"ok": True, "applied": pv["new"], "items": pv["contents"], "groups": pv["groups"],
                "logs": [{"type": "info", "msg": f"Se copiarían {pv['new']} permisos y {pv['groups']} grupos."}]}
    res = perm_apply(server_key, parent_id, [child_id])
    if not res.get("ok"):
        return res
    return {"ok": True, "applied": res["added"], "items": res["added"], "groups": res["groups"],
            "logs": res["logs"]}
