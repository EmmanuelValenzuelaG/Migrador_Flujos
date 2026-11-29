"""Migración y reescritura segura de fuentes y libros Tableau."""
import json
import os
import re
import shutil
import tempfile
import threading
import zipfile
import xml.etree.ElementTree as ET
from defusedxml.ElementTree import fromstring as safe_fromstring, parse as safe_parse

import tableauserverclient as TSC
from .core import (CONFIG, data_path, logger, state)
from .errors import (_friendly_error, classify_tableau_error)
from .tableau import (_dest_ds_full, _download_content, _server_conn, ensure_source_connected, find_project, tb_disconnect)
from .permissions import (_apply_prod_extras, _prod_note, _snapshot_prod_content)

def _hr_from_config():
    hr = []
    if CONFIG["SOURCE_HOST"] and CONFIG["DEST_HOST"]:
        hr.append((CONFIG["SOURCE_HOST"], CONFIG["DEST_HOST"]))
    if CONFIG["DB_SOURCE_HOST"] and CONFIG["DB_DEST_HOST"]:
        hr.append((CONFIG["DB_SOURCE_HOST"], CONFIG["DB_DEST_HOST"]))
    return hr

def patch_package_hosts(path, hr):
    """Reemplaza hosts en un .tdsx/.twbx (zip) o .tds/.twb (texto). Devuelve (ruta, conteo)."""
    if not hr:
        return path, 0
    cnt = 0
    if not zipfile.is_zipfile(path):
        # archivo de texto (.tds/.twb)
        try:
            txt = open(path, "r", encoding="utf-8").read()
        except UnicodeDecodeError:
            return path, 0
        for s, r in hr:
            if s and s.lower() in txt.lower():
                cnt += len(re.findall(re.escape(s), txt, re.IGNORECASE))
                txt = re.sub(re.escape(s), lambda _m: r, txt, flags=re.IGNORECASE)
        if cnt:
            open(path, "w", encoding="utf-8").write(txt)
        return path, cnt
    bd = os.path.dirname(path); bn = os.path.basename(path); ne, ext = os.path.splitext(bn)
    pp = os.path.join(bd, ne + "_patched" + (ext or ".zip"))
    with zipfile.ZipFile(path, "r") as zi:
        if zi.testzip():
            raise zipfile.BadZipFile("paquete corrupto")
        with zipfile.ZipFile(pp, "w", zipfile.ZIP_DEFLATED) as zo:
            for item in zi.infolist():
                data = zi.read(item.filename)
                if not item.filename.lower().endswith((".twb", ".tds", ".xml", ".json")):
                    zo.writestr(item.filename, data)
                    continue
                try:
                    text = data.decode("utf-8"); mod = False
                    for s, r in hr:
                        if s and s.lower() in text.lower():
                            cnt += len(re.findall(re.escape(s), text, re.IGNORECASE))
                            text = re.sub(re.escape(s), lambda _m: r, text, flags=re.IGNORECASE); mod = True
                    zo.writestr(item.filename, text if mod else data)
                except (UnicodeDecodeError, AttributeError):
                    zo.writestr(item.filename, data)
    return pp, cnt

def _read_twb_bytes(path):
    """Devuelve el XML del workbook (.twb) desde un .twbx (zip) o un .twb plano."""
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path, "r") as z:
            for n in z.namelist():
                if n.lower().endswith(".twb"):
                    return z.read(n)
    with open(path, "rb") as f:
        return f.read()

FILTER_PERMS_PATH = data_path("filter_perms.json")
_FILTER_PERMS_LOCK = threading.Lock()

def _clean_filter_name(col):
    """De un 'column' de Tableau ([ds].[none:Planta:nk]) saca el nombre legible (Planta)."""
    seg = (col or "").split("].[")[-1].strip("[]")
    parts = seg.split(":")
    return parts[1] if len(parts) >= 3 else seg

def find_workbook_filters(twb_bytes):
    """Filtros disponibles en el libro (nombres de campo distintos usados como filtro)."""
    out = []
    seen = set()
    try:
        root = safe_fromstring(twb_bytes)
    except Exception:
        return out
    for f in root.iter("filter"):
        name = _clean_filter_name(f.get("column") or "")
        if name and name.lower() not in seen:
            seen.add(name.lower()); out.append(name)
    return sorted(out, key=lambda x: x.lower())

def load_filter_perms():
    with _FILTER_PERMS_LOCK:
        if os.path.isfile(FILTER_PERMS_PATH):
            try:
                with open(FILTER_PERMS_PATH, encoding="utf-8") as handle:
                    return json.load(handle)
            except Exception:
                pass
    return {}

def _write_filter_perms_unlocked(m):
    os.makedirs(os.path.dirname(FILTER_PERMS_PATH), exist_ok=True)
    fd, temp_path = tempfile.mkstemp(
        prefix="filter_perms_", suffix=".tmp",
        dir=os.path.dirname(FILTER_PERMS_PATH),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(m, handle, indent=2, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, FILTER_PERMS_PATH)
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)

def save_filter_perms(m):
    """Escritura atómica: nunca deja JSON truncado."""
    with _FILTER_PERMS_LOCK:
        _write_filter_perms_unlocked(m)

def update_filter_perms(workbook_name, permissions):
    """Lectura-modificación-escritura bajo un mismo lock para evitar actualizaciones perdidas."""
    with _FILTER_PERMS_LOCK:
        current = {}
        if os.path.isfile(FILTER_PERMS_PATH):
            try:
                with open(FILTER_PERMS_PATH, encoding="utf-8") as handle:
                    current = json.load(handle)
            except Exception:
                current = {}
        current[workbook_name] = permissions
        _write_filter_perms_unlocked(current)

def find_workbook_ds_deps(twb_bytes):
    """Fuentes de datos PUBLICADAS de las que depende un workbook.
    Devuelve [{caption, repo_id}] (caption = nombre visible de la fuente)."""
    deps = []
    try:
        root = safe_fromstring(twb_bytes)
    except Exception:
        return deps
    for ds in root.iter("datasource"):
        cap = ds.get("caption") or ds.get("name")
        repo = ds.find("repository-location")
        is_pub = repo is not None
        if not is_pub:
            for conn in ds.iter("connection"):
                if (conn.get("class") or "") == "sqlproxy":
                    is_pub = True
                    break
        if is_pub and cap:
            deps.append({"caption": cap, "repo_id": repo.get("id") if repo is not None else None})
    # quitar duplicados por caption
    seen = set(); out = []
    for d in deps:
        k = d["caption"].lower()
        if k not in seen:
            seen.add(k); out.append(d)
    return out

def _ds_repo_id(name):
    """repository-location id (contentUrl) de Tableau: nombre sin espacios ni símbolos."""
    return "".join(ch for ch in str(name) if ch.isascii() and ch.isalnum())

def _rewrite_twb(twb_bytes, by_from):
    """Reescribe en el XML del workbook las fuentes remapeadas (caption + repo id)."""
    try:
        root = safe_fromstring(twb_bytes)
    except Exception:
        return twb_bytes, 0
    cnt = 0
    for ds in root.iter("datasource"):
        rb = by_from.get((ds.get("caption") or "").strip())
        if rb and rb.get("to_name"):
            to = rb["to_name"]
            ds.set("caption", to)
            repo = ds.find("repository-location")
            if repo is not None:
                repo.set("id", _ds_repo_id(to))
            cnt += 1
    if not cnt:
        return twb_bytes, 0
    return ET.tostring(root, encoding="utf-8"), cnt

def patch_workbook_rebind(twbx_path, rebinds):
    """Reapunta las fuentes publicadas del libro a las elegidas (reescribe el .twb)."""
    by_from = {(r.get("from_caption") or "").strip(): r for r in (rebinds or []) if r.get("to_name")}
    if not by_from:
        return twbx_path, 0
    if not zipfile.is_zipfile(twbx_path):
        data = open(twbx_path, "rb").read()
        new, cnt = _rewrite_twb(data, by_from)
        if cnt:
            open(twbx_path, "wb").write(new)
        return twbx_path, cnt
    bd = os.path.dirname(twbx_path); bn = os.path.basename(twbx_path); ne, ext = os.path.splitext(bn)
    pp = os.path.join(bd, ne + "_rb" + (ext or ".twbx")); cnt = 0
    with zipfile.ZipFile(twbx_path, "r") as zi, zipfile.ZipFile(pp, "w", zipfile.ZIP_DEFLATED) as zo:
        for it in zi.infolist():
            data = zi.read(it.filename)
            if it.filename.lower().endswith(".twb"):
                data, c = _rewrite_twb(data, by_from); cnt += c
            zo.writestr(it.filename, data)
    return (pp, cnt) if cnt else (twbx_path, 0)

def _rewrite_twb_ids(twb_bytes, id_map):
    """Reescribe el contentUrl de la fuente en el .twb: tanto el
    <repository-location id='...'> como el dbname del <connection class='sqlproxy'>
    (ambos deben coincidir con el contentUrl real de Producción)."""
    try:
        root = safe_fromstring(twb_bytes)
    except Exception:
        return twb_bytes, 0
    cnt = 0
    for repo in root.iter("repository-location"):
        old = repo.get("id")
        if old in id_map and id_map[old] and id_map[old] != old:
            repo.set("id", id_map[old]); cnt += 1
    for conn in root.iter("connection"):
        if (conn.get("class") or "") == "sqlproxy":
            old = conn.get("dbname")
            if old in id_map and id_map[old] and id_map[old] != old:
                conn.set("dbname", id_map[old]); cnt += 1
    if not cnt:
        return twb_bytes, 0
    return ET.tostring(root, encoding="utf-8"), cnt

def patch_workbook_ids(twbx_path, id_map):
    """Aplica id_map (repo_id viejo → contentUrl real de Prod) sobre el .twb del libro."""
    id_map = {k: v for k, v in (id_map or {}).items() if v and v != k}
    if not id_map:
        return twbx_path, 0
    if not zipfile.is_zipfile(twbx_path):
        data = open(twbx_path, "rb").read()
        new, c = _rewrite_twb_ids(data, id_map)
        if c:
            open(twbx_path, "wb").write(new)
        return twbx_path, c
    bd = os.path.dirname(twbx_path); bn = os.path.basename(twbx_path); ne, ext = os.path.splitext(bn)
    pp = os.path.join(bd, ne + "_id" + (ext or ".twbx")); cnt = 0
    with zipfile.ZipFile(twbx_path, "r") as zi, zipfile.ZipFile(pp, "w", zipfile.ZIP_DEFLATED) as zo:
        for it in zi.infolist():
            data = zi.read(it.filename)
            if it.filename.lower().endswith(".twb"):
                data, c = _rewrite_twb_ids(data, id_map); cnt += c
            zo.writestr(it.filename, data)
    return (pp, cnt) if cnt else (twbx_path, 0)

def _publish_dep(s, dest, dproj, sid, name, td):
    """Publica en Prod una fuente desde Test y devuelve su contentUrl real."""
    dpath = _download_content(s, s.datasources, sid, td, ".tdsx", include_extract=True)
    dpp, _ = patch_package_hosts(dpath, _hr_from_config())
    try:
        dni = TSC.DatasourceItem(project_id=dproj.id, name=name)
    except TypeError:
        dni = TSC.DatasourceItem(dproj.id); dni.name = name
    pub = dest.datasources.publish(dni, dpp, mode=TSC.Server.PublishMode.Overwrite)
    state["dest_ds_full"] = None; state["dest_datasources"] = None
    return getattr(pub, "content_url", "") or ""

def _migrate_content(kind, cid, dest_project, dry, wb_rebind=None,
                     viewers=None, note="", executor="usuario", filter_perms=None):
    """kind: 'ds' (datasource) o 'wb' (workbook)."""
    td = tempfile.mkdtemp(); dest = None; logs = []
    try:
        s = ensure_source_connected()
        getter = s.datasources if kind == "ds" else s.workbooks
        item = getter.get_by_id(cid)
        path = _download_content(s, getter, cid, td,
                                 ".tdsx" if kind == "ds" else ".twbx",
                                 include_extract=True)
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as package:
                if package.testzip():
                    raise ValueError("Paquete Tableau corrupto.")
                suffix = ".tds" if kind == "ds" else ".twb"
                names = [name for name in package.namelist() if name.lower().endswith(suffix)]
                if len(names) != 1:
                    raise ValueError(f"El paquete debe contener un único archivo {suffix}.")
                safe_fromstring(package.read(names[0]))
        else:
            safe_parse(path)
        pp, hc = patch_package_hosts(path, _hr_from_config())
        deps_published = []; deps_missing = []; deps_errors = []; rebound = 0; resolution = []
        dest = _server_conn("dest")
        dproj = find_project(dest, dest_project)
        if kind == "ds":
            snapshot = _snapshot_prod_content(dest.datasources, item.name, dproj.id)
            if dry:
                return {"ok": True, "dry_run": True, "name": item.name, "dest_project": dest_project,
                        "host_count": hc}
            from .backups import backup_content
            backup_content(dest, dest.datasources, snapshot, "ds")
            try:
                ni = TSC.DatasourceItem(project_id=dproj.id, name=item.name)
            except TypeError:
                ni = TSC.DatasourceItem(dproj.id); ni.name = item.name
            pub = dest.datasources.publish(ni, pp, mode=TSC.Server.PublishMode.Overwrite)
            state.pop("prod_content_ds", None)
            state.pop("dest_ds_full", None)
            state.pop("dest_datasources", None)
            from .permissions import _content_perm_invalidate
            _content_perm_invalidate("dest")
            for typ, m in _apply_prod_extras(dest, dest.datasources, pub, _prod_note(note, executor), viewers, snapshot):
                logger.info("DS extras: %s", m)
                logs.append({"type": typ, "msg": m})
        else:
            snapshot = _snapshot_prod_content(dest.workbooks, item.name, dproj.id)
            # SOLUCIÓN DEFINITIVA: el libro referencia sus fuentes publicadas por contentUrl.
            # El contentUrl de PreProd NO coincide con el de Prod, por eso fallaban todos.
            # Resolvemos el contentUrl REAL de cada fuente en Prod (publicándola desde Test
            # si falta) y reescribimos el <repository-location id> del libro a ese valor.
            try:
                deps = find_workbook_ds_deps(_read_twb_bytes(pp))
                pick = {}
                for rb in (wb_rebind or []):
                    if rb.get("from_caption") and (rb.get("to_content_url") or rb.get("to_name")):
                        pick[rb["from_caption"].strip()] = {
                            "name": (rb.get("to_name") or "").strip(),
                            "cu": (rb.get("to_content_url") or "").strip()}
                full = _dest_ds_full()
                prod_cu = set(d["content_url"] for d in full if d["content_url"])
                prod_repo_cu = {}; prod_name_cu = {}
                for d in full:
                    if d["content_url"]:
                        key = _ds_repo_id(d["name"])
                        if key in prod_repo_cu:
                            prod_repo_cu[key] = None
                        else:
                            prod_repo_cu[key] = d["content_url"]
                        prod_name_cu.setdefault(d["name"].lower(), d["content_url"])
                src_repo = {}; src_name = {}
                for d in TSC.Pager(s.datasources):
                    src_repo.setdefault(_ds_repo_id(d.name), (d.name, d.id))
                    src_name.setdefault(d.name.lower(), (d.name, d.id))
                logger.info("LIBRO '%s': %d dependencias publicadas; %d fuentes en Prod.",
                            item.name, len(deps), len(full))
                logger.info("LIBRO deps = %s", [(d.get("caption"), d.get("repo_id")) for d in deps])
                id_map = {}
                for dep in deps:
                    rid = dep.get("repo_id") or _ds_repo_id(dep.get("caption", ""))
                    cap = (dep.get("caption") or "").strip()
                    if not rid:
                        continue
                    target = None; how = ""
                    chosen = pick.get(cap)
                    if chosen:                                   # 1) elección manual del usuario
                        if chosen.get("cu"):                     # el select ya trae el contentUrl real
                            target = chosen["cu"]; how = "pick-prod"
                        elif chosen.get("name"):
                            target = prod_name_cu.get(chosen["name"].lower())
                            how = "pick-prod" if target else ""
                    if not target and rid in prod_cu:            # 2) ya existe con ese contentUrl
                        how = "ya-en-prod"
                        resolution.append({"caption": cap, "repo_id": rid, "target": rid, "how": how})
                        logger.info("LIBRO dep cap=%r rid=%r -> %s", cap, rid, how)
                        continue
                    if not target:                                # 3) existe en Prod por nombre
                        target = prod_repo_cu.get(rid) or prod_repo_cu.get(_ds_repo_id(cap))
                        if target:
                            how = "prod-por-nombre"
                    if not target:
                        deps_missing.append(cap or rid)
                        how = "Falta migrar o seleccionar la fuente en Producción"
                    if target and target not in prod_cu:
                        raise ValueError(f"Fuente destino inválida: {cap or rid}")
                    if target and target != rid:
                        id_map[rid] = target
                    resolution.append({"caption": cap, "repo_id": rid, "target": target, "how": how})
                    logger.info("LIBRO dep cap=%r rid=%r -> target=%r (%s)", cap, rid, target, how)
                logger.info("LIBRO id_map = %s", id_map)
                if id_map:
                    pp, rebound = patch_workbook_ids(pp, id_map)
            except Exception as de:
                logger.exception("Dependencias del libro")
                deps_errors.append(str(de))
            if deps_missing or deps_errors:
                raise ValueError("Dependencias sin resolver. Migra las fuentes faltantes o selecciona su equivalente antes de publicar: " + "; ".join(deps_missing + deps_errors))
            if dry:
                return {"ok": True, "dry_run": True, "name": item.name, "dest_project": dest_project,
                        "host_count": hc, "rebound": rebound, "deps_resolution": resolution}
            from .backups import backup_content
            backup_content(dest, dest.workbooks, snapshot, "wb")
            try:
                ni = TSC.WorkbookItem(project_id=dproj.id, name=item.name)
            except TypeError:
                ni = TSC.WorkbookItem(dproj.id); ni.name = item.name
            try:
                pub = dest.workbooks.publish(ni, pp, mode=TSC.Server.PublishMode.Overwrite,
                                             skip_connection_check=False)
                state.pop("prod_content_wb", None)
                from .permissions import _content_perm_invalidate
                _content_perm_invalidate("dest")
            except Exception as wpe:
                info = classify_tableau_error(wpe)
                return {"ok": False, "state": "FAILED", "error_kind": info["kind"],
                        "error": _friendly_error(info, item.name),
                        "deps_published": deps_published, "deps_missing": deps_missing,
                        "deps_errors": deps_errors, "deps_resolution": resolution,
                        "rebound": rebound, "logs": logs}
            # ── Permisos por filtro (metadatos en la app) + visualización ──
            fp = filter_perms or {}
            extra_viewers = set(viewers or [])
            if fp:
                try:
                    update_filter_perms(item.name, fp)
                except Exception as e:
                    logger.warning("No se pudo guardar filter_perms: %s", e)
                logs.append({"type": "warning", "msg": "Los filtros guardados son metadata; no implementan seguridad de filas en Tableau."})
            # ── Nota + permisos de visualización (usuarios directos + de filtros) ──
            for typ, m in _apply_prod_extras(dest, dest.workbooks, pub, _prod_note(note, executor),
                                             sorted(extra_viewers), snapshot):
                logger.info("WB extras: %s", m)
                logs.append({"type": typ, "msg": m})
        warnings = sum(1 for row in logs if row["type"] == "warning") + len(deps_errors)
        return {"ok": True,
                "state": "COMPLETED_WITH_WARNINGS" if warnings else "COMPLETED",
                "name": item.name, "published_id": pub.id,
                "host_count": hc, "dest_project": dproj.name, "rebound": rebound,
                "deps_published": deps_published, "deps_missing": deps_missing,
                "deps_errors": deps_errors, "deps_resolution": resolution,
                "logs": logs,
                "report": {"dependencias_publicadas": len(deps_published),
                           "dependencias_faltantes": len(deps_missing),
                           "errores_dependencias": len(deps_errors),
                           "advertencias": warnings}}
    finally:
        if dest:
            tb_disconnect(dest)
        shutil.rmtree(td, ignore_errors=True)
