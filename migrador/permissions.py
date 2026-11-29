"""Snapshots, descripciones y administración de permisos Tableau."""
import os
import re
import threading
import time
import xml.etree.ElementTree as ET
from defusedxml.ElementTree import fromstring as safe_fromstring, parse as safe_parse
from datetime import datetime

import tableauserverclient as TSC
from .core import (data_path, logger, state)
from .errors import (ERROR_TIP, _friendly_error, _tech_log, classify_tableau_error)
from .tableau import (_boost_session_pool, _server_conn, _server_users, tb_disconnect)

def _prod_note_entry(user_note, executor):
    """Una entrada de bitácora: '[YYYY-MM-DD HH:MM:SS] <ejecutor>: <texto>'."""
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    un = (user_note or "").replace("\x00", "").strip()[:3500] or "(sin comentario)"
    return f"[{ts}] {executor or 'usuario'}: {un}"

def _prod_note(user_note, executor):
    """Compat: devuelve la entrada de bitácora (una línea)."""
    return _prod_note_entry(user_note, executor)

_ENDPOINT_TAG = {"Flows": "flow", "Datasources": "datasource", "Workbooks": "workbook"}

def _set_description_rest(endpoint, item_id, description):
    """Guarda la descripción vía REST directo.
    TSC 0.28 NO envía el atributo `description` en update_req (libros/fuentes/flujos),
    por eso item.description=... + endpoint.update() no persiste. Hacemos el PUT nosotros."""
    max_chars = max(1000, int(os.environ.get("TABLEAU_DESCRIPTION_MAX_CHARS", "8000")))
    description = (description or "").replace("\x00", "")
    if len(description) > max_chars:
        marker = "[Historial anterior truncado por límite de Tableau]\n"
        description = marker + description[-(max_chars - len(marker)):]
    tag = _ENDPOINT_TAG.get(endpoint.__class__.__name__, "workbook")
    root = ET.Element("tsRequest")
    el = ET.SubElement(root, tag)
    el.attrib["description"] = description or ""
    endpoint.put_request("{0}/{1}".format(endpoint.baseurl, item_id), ET.tostring(root))

# ── Cachés de rendimiento (evitan re-listar grupos y re-expandir miembros) ──
_CONTENT_PERM_CACHE = {}   # (server,kind,id) -> (expira, resultado)  — comparten los 2 endpoints
_CONTENT_PERM_TTL = int(os.environ.get("CONTENT_PERM_CACHE_TTL", "120"))
_GMEMBERS_CACHE = {}       # (server,gid)     -> (expira, [nombres]) — datos planos, válidos tras reconexión
_GMEMBERS_TTL = int(os.environ.get("GROUP_MEMBERS_CACHE_TTL", "600"))
_SCAN_FAILURES = {}
_SCAN_CACHE = {}           # (server,user) -> (expira, filas planas)
_SCAN_TTL = int(os.environ.get("PERMISSION_SCAN_CACHE_TTL", "180"))
_SCAN_WORKERS = max(1, min(8, int(os.environ.get("PERMISSION_SCAN_WORKERS", "4"))))
_AUDIT_LOCK = threading.Lock()


def _content_perm_invalidate(server_key=None):
    """Limpia el caché de permisos de contenido (tras aplicar cambios)."""
    if server_key is None:
        _CONTENT_PERM_CACHE.clear()
    else:
        for k in [k for k in _CONTENT_PERM_CACHE if k[0] == server_key]:
            _CONTENT_PERM_CACHE.pop(k, None)
    if server_key is None:
        _SCAN_CACHE.clear()
    else:
        for k in [k for k in _SCAN_CACHE if k[0] == server_key]:
            _SCAN_CACHE.pop(k, None)


def _content_permissions_full(kind, item_id, server_key="source"):
    """Permisos NORMALIZADOS del contenido + descripción + VISORES expandidos.
    'viewers' = usuarios con Ver (Read=Allow) directos + miembros de grupos con Ver.
    CACHÉ (TTL 60s): content_viewers y content_permissions se llaman casi juntos al
    seleccionar contenido; con caché el segundo es instantáneo y re-seleccionar también."""
    ckey = (server_key, kind, item_id)
    now = time.time()
    hit = _CONTENT_PERM_CACHE.get(ckey)
    if hit and hit[0] > now:
        return hit[1]
    s = _server_conn(server_key)
    result = {"permissions": [], "description": "", "name": "", "viewers": []}
    try:
        ep = {"flow": s.flows, "ds": s.datasources, "wb": s.workbooks}.get(kind)
        if ep is None:
            return result
        item = ep.get_by_id(item_id)
        desc = getattr(item, "description", "") or ""
        name = getattr(item, "name", "") or ""
        result = {"permissions": [], "description": desc, "name": name, "viewers": []}
        ep.populate_permissions(item)
        item_rules = item.permissions or []
        umap = {u["id"]: u["name"] for u in _server_users(server_key)}

        # ¿hay algún grantee de tipo grupo? Solo entonces listamos grupos (caro).
        group_ids = [rule.grantee.id for rule in item_rules
                     if _grantee_kind(rule.grantee) == "group"]
        gobjs = {}
        if group_ids:
            try:
                gobjs = {g.id: g for g in TSC.Pager(s.groups)}
            except Exception:
                gobjs = {}

        def _members(gid, gname):
            """Nombres de miembros de un grupo (cacheados 5 min, datos planos)."""
            k = (server_key, gid)
            h = _GMEMBERS_CACHE.get(k)
            if h and h[0] > now:
                return h[1]
            names = []
            grp = gobjs.get(gid)
            if grp is not None:
                try:
                    s.groups.populate_users(grp)
                    names = [umap.get(m.id) or getattr(m, "name", "") or "" for m in (grp.users or [])]
                    names = [n for n in names if n]
                except Exception:
                    logger.warning("No se pudieron expandir miembros del grupo %s", gname)
            _GMEMBERS_CACHE[k] = (now + _GMEMBERS_TTL, names)
            return names

        out = []
        viewers = {}   # nombre -> via (Directo gana sobre Grupo)
        for rule in item_rules:
            g = rule.grantee
            kind_g = _grantee_kind(g)
            if not kind_g:
                continue
            gname = (umap.get(g.id) if kind_g == "user"
                     else (gobjs[g.id].name if g.id in gobjs else None)) or getattr(g, "name", "") or ""
            for cap, mode in rule.capabilities.items():
                out.append({"granteeType": kind_g, "granteeId": g.id, "granteeName": gname,
                            "capability": getattr(cap, "name", None) or str(cap),
                            "mode": getattr(mode, "name", None) or str(mode)})
            can_read = str(rule.capabilities.get(TSC.Permission.Capability.Read)) == "Allow"
            if not can_read:
                continue
            if kind_g == "user":
                if gname:
                    viewers[gname] = "Directo"
            else:
                for mn in _members(g.id, gname):
                    if viewers.get(mn) != "Directo":
                        viewers[mn] = "Grupo: " + gname
        vlist = [{"name": n, "via": v} for n, v in viewers.items()]
        vlist.sort(key=lambda x: (x["via"] != "Directo", x["name"].lower()))
        result = {"permissions": out, "description": desc, "name": name, "viewers": vlist}
        _CONTENT_PERM_CACHE[ckey] = (now + _CONTENT_PERM_TTL, result)
        return result
    finally:
        tb_disconnect(s)

def _resolve_flow_id(cid):
    """El flujo se elige por nombre → resolver su id desde state['flows']."""
    if re.match(r"^[0-9a-fA-F-]{30,}$", cid or ""):
        return cid
    for f in (state.get("flows") or []):
        if f.name == cid:
            return f.id
    return None

def _content_current_viewers(kind, item_id, server_key="source"):
    """{names, description}: quiénes pueden VER el contenido (directos + miembros de
    grupos con permiso Ver) y su descripción — para precargar el select y la nota."""
    info = _content_permissions_full(kind, item_id, server_key)
    names = sorted({v["name"] for v in info.get("viewers", [])})
    return {"names": names, "description": info.get("description", "")}

def _snapshot_prod_content(endpoint, name, project_id=None):
    """Snapshot de metadata y permisos explícitos antes de un Overwrite en Producción."""
    snap = {"description": "", "rules": [], "item_id": None}
    candidates = [x for x in TSC.Pager(endpoint)
                  if (getattr(x, "name", "") or "").casefold() == (name or "").casefold()
                  and (not project_id or getattr(x, "project_id", None) == project_id)]
    if len(candidates) > 1:
        raise ValueError("Contenido ambiguo en el proyecto destino.")
    if not candidates:
        return snap
    old = candidates[0]
    snap["item_id"] = old.id
    snap["name"] = old.name
    snap["project_id"] = old.project_id
    snap["description"] = getattr(endpoint.get_by_id(old.id), "description", "") or ""
    endpoint.populate_permissions(old)
    snap["rules"] = [TSC.PermissionsRule(grantee=r.grantee, capabilities=dict(r.capabilities))
                     for r in (old.permissions or [])]
    return snap

def _apply_prod_extras(dest, endpoint, item, note, viewer_ids, snapshot=None):
    """Escribe la nota (descripción) y otorga permiso VER a los usuarios elegidos.
    Devuelve una lista de mensajes (type, msg). No es fatal si algo falla."""
    msgs = []
    snapshot = snapshot or {}
    # Restaurar primero todas las reglas explícitas que existían antes del Overwrite.
    old_rules = snapshot.get("rules") or []
    if old_rules:
        restored = failed = 0
        for offset in range(0, len(old_rules), 20):
            batch = old_rules[offset:offset + 20]
            try:
                endpoint.update_permissions(item, batch)
                restored += len(batch)
            except Exception:
                # Aísla la regla defectuosa: un 500 puntual no debe perder las demás.
                for rule in batch:
                    try:
                        endpoint.update_permissions(item, [rule])
                        restored += 1
                    except Exception as exc:
                        failed += 1
                        info = classify_tableau_error(exc)
                        _tech_log(action="restore_permission", rid=item.id,
                                  kind=info["kind"], http=info["http"],
                                  result="error", detail=info["summary"])
        if restored:
            msgs.append(("success", f"Se restauraron {restored} regla(s) de permisos existentes."))
        if failed:
            msgs.append(("warning", f"{failed} regla(s) no pudieron restaurarse; las demás se conservaron."))
    # ── Nota en Tableau como BITÁCORA (se anexa, sin perder la anterior) ──
    if note or snapshot.get("description"):
        try:
            cur = snapshot.get("description") or ""
            if not cur:
                try:
                    cur = getattr(endpoint.get_by_id(item.id), "description", "") or ""
                except Exception:
                    cur = getattr(item, "description", "") or ""
            nueva = (cur.rstrip() + "\n" + note) if cur.strip() else note
            _set_description_rest(endpoint, item.id, nueva)
            msgs.append(("success", "Nota registrada en la bitácora (descripción) de Tableau."))
        except Exception as e:
            msgs.append(("warning", f"No se pudo guardar la descripción: {e}"))
    # ── Permisos de visualización (capacidad Ver = Read) ──
    if viewer_ids:
        try:
            umap = {u.id: u for u in TSC.Pager(dest.users)}
            caps = {TSC.Permission.Capability.Read: TSC.Permission.Mode.Allow}
            existing_read = {
                r.grantee.id for r in old_rules
                if _grantee_kind(r.grantee) == "user"
                and str(r.capabilities.get(TSC.Permission.Capability.Read)) == "Allow"
            }
            rules = [TSC.PermissionsRule(grantee=umap[uid], capabilities=caps)
                     for uid in viewer_ids if uid in umap and uid not in existing_read]
            if rules:
                fn = getattr(endpoint, "update_permissions", None) or getattr(endpoint, "add_permissions", None)
                granted = failed = 0
                for rule in rules:
                    try:
                        fn(item, [rule])
                        granted += 1
                    except Exception as exc:
                        failed += 1
                        info = classify_tableau_error(exc)
                        _tech_log(action="grant_view", rid=item.id,
                                  kind=info["kind"], http=info["http"],
                                  result="error", detail=info["summary"])
                if granted:
                    msgs.append(("success", f"Permiso de visualización otorgado a {granted} usuario(s)."))
                if failed:
                    msgs.append(("warning", f"No se pudo otorgar visualización a {failed} usuario(s)."))
            omitted = sum(1 for uid in viewer_ids if uid in existing_read)
            if omitted:
                msgs.append(("info", f"{omitted} permiso(s) de visualización ya existían y se conservaron."))
        except Exception as e:
            msgs.append(("warning", f"No se pudieron asignar permisos de visualización: {e}"))
    return msgs

_CAPABILITY_ES = {
    "Read": "Ver",
    "Write": "Editar",
    "ExportData": "Descargar datos",
    "ExportImage": "Descargar imagen",
    "ExportXml": "Descargar resumen",
    "Filter": "Filtrar",
    "AddComment": "Comentar",
    "ViewComments": "Ver comentarios",
    "ShareView": "Compartir",
    "Download": "Descargar",
    "WebAuthoring": "Edición web",
    "RunExplainData": "Explicar datos",
    "ChangePermissions": "Cambiar permisos",
    "ProjectLeader": "Líder de proyecto",
    "Delete": "Eliminar",
    "Save": "Guardar",
}

def _caps_list(caps):
    """Capacidades legibles y en español para la interfaz."""
    out = []
    for k, v in caps.items():
        kn = getattr(k, "name", None) or str(k)
        vn = getattr(v, "name", None) or str(v)
        out.append(f"{_CAPABILITY_ES.get(kn, kn)}: {'Permitir' if vn == 'Allow' else 'Denegar'}")
    return sorted(out)

def _grantee_kind(g):
    """Tipo del beneficiario de una regla: 'user' | 'group' | ''.
    OJO: en TSC 0.28 rule.grantee es un ResourceReference (tag_name='user'/'group'),
    NO un UserItem/GroupItem — isinstance() siempre da False. Por eso se lee tag_name."""
    tag = (getattr(g, "tag_name", "") or "").lower()
    if tag in ("user", "group"):
        return tag
    if isinstance(g, TSC.UserItem):
        return "user"
    if isinstance(g, TSC.GroupItem):
        return "group"
    return ""

def _perm_content_targets(s):
    """(clave, etiqueta, endpoint) de los tipos de contenido con permisos."""
    return [("proyecto", "Proyecto", getattr(s, "projects", None)),
            ("libro", "Libro", getattr(s, "workbooks", None)),
            ("fuente", "Fuente", getattr(s, "datasources", None)),
            ("flujo", "Flujo", getattr(s, "flows", None))]

def _scan_source_perms(s, source_id, server_key=None, force=False):
    """Escanea todo el contenido (paralelo) y devuelve los items donde el usuario
    ORIGEN tiene una regla EXPLÍCITA. Cada dict incluye caps y qué usuarios ya tienen
    regla en ese item (para calcular 'existente'). Reutiliza la conexión `s`."""
    from concurrent.futures import ThreadPoolExecutor
    cache_key = (server_key, source_id) if server_key else None
    now = time.time()
    cached = _SCAN_CACHE.get(cache_key) if cache_key else None
    if cached and cached[0] > now and not force:
        # Los objetos item/endpoint se vuelven a resolver solo al aplicar; la vista previa
        # y la consulta del usuario pueden reutilizar datos planos sin tocar Tableau.
        return [dict(x) for x in cached[1]]
    result = []
    scan_failures = []
    for key, label, ep in _perm_content_targets(s):
        if ep is None:
            continue
        try:
            items = list(TSC.Pager(ep))
        except Exception as exc:
            info = classify_tableau_error(exc)
            scan_failures.append({"kind": info["kind"], "type": label, "name": "Catálogo no leído", "target": "", "message": _friendly_error(info), "tip": ERROR_TIP.get(info["kind"], ERROR_TIP["UNKNOWN_ERROR"])})
            continue

        def _fetch(it):
            # TODO el acceso a permisos va dentro del try: it.permissions dispara una
            # consulta LAZY que puede dar 500 en un contenido puntual; así ese recurso se
            # OMITE y el resto del lote continúa (antes el 500 tumbaba toda la operación).
            try:
                ep.populate_permissions(it)
                rules = it.permissions or []
            except Exception as exc:
                info = classify_tableau_error(exc)
                scan_failures.append({"kind": info["kind"], "type": label, "name": getattr(it, "name", it.id), "target": "", "message": _friendly_error(info), "tip": ERROR_TIP.get(info["kind"], ERROR_TIP["UNKNOWN_ERROR"])})
                logger.warning("Permisos omitidos: %s %s (%s)", label,
                               getattr(it, "name", it.id), info["kind"])
                _tech_log(action="scan_permission", rtype=key, rid=it.id,
                          rname=getattr(it, "name", ""), http=info["http"],
                          kind=info["kind"], result="omitted", detail=info["summary"])
                return None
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

        # Tableau Server puede responder 500 si se consultan demasiados endpoints de
        # permisos a la vez. Cuatro workers es un equilibrio seguro y configurable.
        with ThreadPoolExecutor(max_workers=_SCAN_WORKERS) as tp:
            for r in tp.map(_fetch, items):
                if r:
                    result.append(r)
    if cache_key:
        _SCAN_FAILURES[cache_key] = scan_failures
        _SCAN_CACHE[cache_key] = (now + _SCAN_TTL, [dict(x) for x in result])
    return result

def perm_preview(server_key, source_id, target_ids):
    """Previsualiza: lista los permisos del origen y, por cada destino, si el permiso
    sería 'nuevo' o 'existente'. No aplica nada."""
    s = _server_conn(server_key)
    _boost_session_pool(s)
    try:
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
    finally:
        tb_disconnect(s)

def perm_source_load(server_key, source_id):
    """Permisos del usuario origen: DIRECTOS por contenido + los HEREDADOS por sus GRUPOS.
    Cada fila trae 'via' = 'Directo' o 'Grupo: <nombre>' (Copiar Usuario)."""
    from concurrent.futures import ThreadPoolExecutor
    s = _server_conn(server_key)
    try:
        umap = {u.id: u for u in TSC.Pager(s.users)}
        if source_id not in umap:
            return {"ok": False, "error_kind": "NOT_FOUND",
                    "error": "Usuario origen no encontrado en el servidor."}
        src = umap[source_id]
        # Grupos del usuario
        try:
            s.users.populate_groups(src)
            ugroups = {g.id: g.name for g in (src.groups or [])}
        except Exception:
            ugroups = {}
        items = []
        direct_scan = []
        for key, label, ep in _perm_content_targets(s):
            if ep is None:
                continue
            try:
                allitems = list(TSC.Pager(ep))
            except Exception:
                continue

            def _fetch(it):
                try:
                    ep.populate_permissions(it)
                    rules = it.permissions or []
                except Exception:
                    return None   # 500 puntual → se omite ese contenido, sigue el resto
                rows = []
                direct_caps = None
                user_ids = set()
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

            with ThreadPoolExecutor(max_workers=_SCAN_WORKERS) as tp:
                for res in tp.map(_fetch, allitems):
                    if not res:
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
        # Previsualizar inmediatamente después de consultar ya no repite el escaneo
        # completo de proyectos, libros, fuentes y flujos.
        _SCAN_CACHE[(server_key, source_id)] = (
            time.time() + _SCAN_TTL,
            [dict(row) for row in direct_scan],
        )
        items.sort(key=lambda x: (x["via"] != "Directo", x["label"], (x["name"] or "").lower()))
        return {"ok": True, "items": items, "groups": len(ugroups),
                "group_names": list(ugroups.values()), "name": src.name}
    finally:
        tb_disconnect(s)

def _perm_audit(entry):
    """Escribe una línea de bitácora de permisos con trazabilidad completa."""
    try:
        with _AUDIT_LOCK:
            with open(data_path("perm_audit.log"), "a", encoding="utf-8") as f:
                f.write(entry + "\n")
    except Exception:
        logger.warning("No se pudo escribir perm_audit.log")

def perm_apply(server_key, source_id, target_ids, executor="usuario", copy_groups=True, only_ids=None):
    """Aplica los permisos del origen a uno o varios destinos con tolerancia a fallas:
    ante un error en un recurso (p.ej. 500 de Tableau), lo clasifica, lo registra, marca
    el recurso como fallido y CONTINÚA con el resto (éxito parcial). `only_ids` reintenta
    solo esos ids de contenido. Registra bitácora funcional + logs técnicos saneados."""
    import time as _time
    s = _server_conn(server_key)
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

        # ── Grupos del origen → destinos (no fatal) ──
        if copy_groups and not only:
            try:
                src = umap[source_id]
                s.users.populate_groups(src)
                pgroups = list(src.groups or [])
                for t in valid:
                    try:
                        target = umap[t]
                        s.users.populate_groups(target)
                        existing_groups = {g.id for g in (target.groups or [])}
                    except Exception:
                        existing_groups = set()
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

        # ── Permisos explícitos por contenido (omitiendo existentes; tolerante a fallas) ──
        # Forzamos lectura fresca al aplicar. Una vista previa cacheada nunca debe ser
        # la autoridad final para una escritura (idempotencia frente a cambios externos).
        scan = _scan_source_perms(s, source_id, server_key=server_key, force=True)
        scan_failures = _SCAN_FAILURES.get((server_key, source_id), [])
        failures.extend(scan_failures)
        if only:
            scan = [r for r in scan if r["id"] in only]
        src_name = umap[source_id].name
        for r in scan:
            ep = r["_ep"]; it = r["_item"]; caps = r["caps"]
            endpoint_desc = f"{r['type']}s/{r['id']}/permissions"
            for t in valid:
                if t in r["grantees"] and not only:
                    per_target[t]["skipped"] += 1
                    continue
                t0 = _time.time()
                try:
                    rule = TSC.PermissionsRule(grantee=TSC.UserItem.as_reference(t), capabilities=caps)
                    fn = getattr(ep, "update_permissions", None) or getattr(ep, "add_permissions", None)
                    fn(it, [rule])
                    per_target[t]["added"] += 1
                    _tech_log(action="grant_permission", user=executor, env=env, method="PUT",
                              endpoint=endpoint_desc, rtype=r["type"], rid=r["id"], rname=r["name"],
                              grantee=umap[t].name, http=200, result="ok",
                              elapsed=f"{_time.time()-t0:.2f}s")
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
                              elapsed=f"{_time.time()-t0:.2f}s")

        # ── Bitácora funcional por destino ──
        for t, v in per_target.items():
            res = "error" if (v["errors"] and not v["added"]) else ("advertencia" if v["errors"] else "exitoso")
            _perm_audit(f"{ts} | user={executor} | env={env} | origen={src_name} | destino={v['name']} | "
                        f"grupos={v['groups']} | agregados={v['added']} | omitidos={v['skipped']} | "
                        f"errores={v['errors']} | resultado={res}")
            logs.append(("success" if res == "exitoso" else "warning",
                         f"{v['name']}: +{v['added']} permisos · {v['groups']} grupos · "
                         f"{v['skipped']} ya existían · {v['errors']} errores"))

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
    finally:
        tb_disconnect(s)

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
