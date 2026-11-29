"""Migración y reescritura segura de fuentes y libros Tableau."""
import os
import re
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from defusedxml.ElementTree import fromstring as safe_fromstring, parse as safe_parse

import tableauserverclient as TSC
from .core import (CONFIG, logger, state)
from .errors import (_friendly_error, classify_tableau_error)
from .tableau import (_dest_ds_full, _download_content, tableau_client, ensure_source_connected, find_project)
from .permission_metadata import (_apply_prod_extras, _prod_note, _snapshot_prod_content)
from .zipstream import copy_entry

# Conserva los prefijos de Tableau al volver a serializar el XML (sin esto quedan ns0:, ns1:...).
ET.register_namespace("user", "http://www.tableausoftware.com/xml/user")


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
    # La copia por bloques valida el CRC de cada entrada, incluidos los extractos.
    with zipfile.ZipFile(path, "r") as zi:
        with zipfile.ZipFile(pp, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as zo:
            for item in zi.infolist():
                if not item.filename.lower().endswith((".twb", ".tds", ".xml", ".json")):
                    copy_entry(zi, item, zo)
                    continue
                data = zi.read(item.filename)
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
    with zipfile.ZipFile(twbx_path, "r") as zi, zipfile.ZipFile(pp, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as zo:
        for it in zi.infolist():
            if not it.filename.lower().endswith(".twb"):
                copy_entry(zi, it, zo)
                continue
            data, c = _rewrite_twb(zi.read(it.filename), by_from); cnt += c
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
    with zipfile.ZipFile(twbx_path, "r") as zi, zipfile.ZipFile(pp, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as zo:
        for it in zi.infolist():
            if not it.filename.lower().endswith(".twb"):
                copy_entry(zi, it, zo)
                continue
            data, c = _rewrite_twb_ids(zi.read(it.filename), id_map); cnt += c
            zo.writestr(it.filename, data)
    return (pp, cnt) if cnt else (twbx_path, 0)

def _validate_package(path, kind):
    if not zipfile.is_zipfile(path):
        safe_parse(path)
        return
    with zipfile.ZipFile(path) as package:
        if package.testzip():
            raise ValueError("Paquete Tableau corrupto.")
        suffix = ".tds" if kind == "ds" else ".twb"
        names = [name for name in package.namelist() if name.lower().endswith(suffix)]
        if len(names) != 1:
            raise ValueError(f"El paquete debe contener un único archivo {suffix}.")
        safe_fromstring(package.read(names[0]))


def _resolve_workbook_dependencies(path, selections):
    deps = find_workbook_ds_deps(_read_twb_bytes(path))
    manual = {row["from_caption"].strip(): row for row in (selections or [])
              if row.get("from_caption")}
    full = _dest_ds_full()
    urls = {row["content_url"] for row in full if row["content_url"]}
    by_repo, by_name = {}, {}
    for row in full:
        url = row["content_url"]
        if url:
            by_repo.setdefault(_ds_repo_id(row["name"]), set()).add(url)
            by_name.setdefault(row["name"].lower(), set()).add(url)
    missing, resolution, id_map = [], [], {}
    for dep in deps:
        caption = (dep.get("caption") or "").strip()
        repo = dep.get("repo_id") or _ds_repo_id(caption)
        if not repo:
            continue
        choice = manual.get(caption, {})
        target = (choice.get("to_content_url") or "").strip()
        if not target and choice.get("to_name"):
            matches = by_name.get(choice["to_name"].strip().lower(), set())
            if len(matches) == 1:
                target = next(iter(matches))
        if target:
            how = "pick-prod"
        elif repo in urls:
            target, how = repo, "ya-en-prod"
        else:
            matches = by_repo.get(repo) or by_repo.get(_ds_repo_id(caption), set())
            if len(matches) == 1:
                target, how = next(iter(matches)), "prod-por-nombre"
            else:
                missing.append(caption or repo)
                continue
        if target not in urls:
            raise ValueError(f"Fuente destino inválida: {caption or repo}")
        if target != repo:
            id_map[repo] = target
        resolution.append({"caption": caption, "repo_id": repo, "target": target, "how": how})
    if missing:
        raise ValueError("Dependencias sin resolver. Migra las fuentes faltantes o selecciona su "
                         "equivalente antes de publicar: " + ", ".join(missing))
    if id_map:
        path, rebound = patch_workbook_ids(path, id_map)
    else:
        rebound = 0
    return path, rebound, resolution


def _publication_result(base, published, backup, resolution, rebound, logs):
    warnings = sum(row["type"] == "warning" for row in logs)
    result = {**base, "state": "COMPLETED_WITH_WARNINGS" if warnings else "COMPLETED",
              "published_id": published.id, "rebound": rebound, "deps_published": [],
              "deps_missing": [], "deps_errors": [], "deps_resolution": resolution,
              "logs": logs, "report": {"dependencias_publicadas": 0, "dependencias_faltantes": 0,
                                       "errores_dependencias": 0, "advertencias": warnings}}
    if backup:
        result["backup_path"] = backup
    return result


# Conexiones sin servidor ni contraseña propia: archivos, extractos y fuentes publicadas.
_NO_CREDENTIAL_CONNECTIONS = {"excel-direct", "textscan", "hyper", "dataengine", "sqlproxy",
                              "msaccess", "json", "pdf", "spatial", "webdata-direct"}


def _connection_warnings(endpoint, published):
    """Revisa en Producción las conexiones recién publicadas. Nunca es fatal."""
    try:
        endpoint.populate_connections(published)
        connections = list(getattr(published, "connections", None) or [])
    except Exception:
        logger.warning("No se pudieron verificar las conexiones publicadas.", exc_info=True)
        return [("warning", "Se publicó, pero no se pudieron verificar sus conexiones.")]
    origin = [host.lower() for host in (CONFIG.get("SOURCE_HOST"), CONFIG.get("DB_SOURCE_HOST")) if host]
    messages = []
    for connection in connections:
        kind = (getattr(connection, "connection_type", "") or "").lower()
        address = getattr(connection, "server_address", "") or ""
        if kind in _NO_CREDENTIAL_CONNECTIONS or not address:
            continue
        if any(host in address.lower() for host in origin):
            messages.append(("warning", f"La conexión {kind} aún apunta al servidor de origen: {address}."))
        if getattr(connection, "username", None) and getattr(connection, "embed_password", None) is False:
            messages.append(("warning", f"La conexión {kind} a {address} quedó sin contraseña incrustada. "
                                        "Ingrésala en Tableau (Editar conexión) para que las "
                                        "actualizaciones no fallen."))
    return messages


def _migrate_content(kind, cid, dest_project, dry, wb_rebind=None,
                     viewers=None, note="", executor="usuario"):
    """Prepara el paquete, resuelve sus dependencias y respalda antes de publicar."""
    from .backups import backup_content
    from .permission_cache import _content_perm_invalidate

    source = ensure_source_connected()
    endpoint_name, suffix = ("datasources", ".tdsx") if kind == "ds" else ("workbooks", ".twbx")
    getter = getattr(source, endpoint_name)
    with tempfile.TemporaryDirectory() as directory:
        item = getter.get_by_id(cid)
        path = _download_content(source, getter, cid, directory, suffix, include_extract=True)
        _validate_package(path, kind)
        path, host_count = patch_package_hosts(path, _hr_from_config())
        dest = tableau_client("dest")
        project = find_project(dest, dest_project)
        endpoint = getattr(dest, endpoint_name)
        snapshot = _snapshot_prod_content(endpoint, item.name, project.id)
        result = {"ok": True, "name": item.name, "dest_project": dest_project, "host_count": host_count}
        rebound, resolution, logs = 0, [], []
        if kind == "wb":
            path, rebound, resolution = _resolve_workbook_dependencies(path, wb_rebind)
        if dry:
            result["dry_run"] = True
            if kind == "wb":
                result.update(rebound=rebound, deps_resolution=resolution)
            return result

        backup = backup_content(dest, endpoint, snapshot, kind)
        mode = TSC.Server.PublishMode.Overwrite
        try:
            if kind == "ds":
                published = endpoint.publish(TSC.DatasourceItem(project.id, name=item.name), path, mode=mode)
            else:
                published = endpoint.publish(TSC.WorkbookItem(project.id, name=item.name), path, mode=mode,
                                             skip_connection_check=False)
        except Exception as exc:
            logger.exception("Falló la publicación de %s.", "la fuente" if kind == "ds" else "el libro")
            info = classify_tableau_error(exc)
            failed = {"ok": False, "state": "FAILED", "error_kind": info["kind"],
                      "error": _friendly_error(info, item.name), "deps_published": [],
                      "deps_missing": [], "deps_errors": [], "deps_resolution": resolution,
                      "rebound": rebound, "logs": logs}
            if backup:
                failed["backup_path"] = backup
            return failed
        finally:
            if kind == "ds":
                state.invalidate("dest_ds_full")
        _content_perm_invalidate("dest")
        extras = _apply_prod_extras(dest, endpoint, published, _prod_note(note, executor),
                                    sorted(set(viewers or [])), snapshot)
        extras += _connection_warnings(endpoint, published)
        logs.extend({"type": level, "msg": message} for level, message in extras)
        result["dest_project"] = project.name
        return _publication_result(result, published, backup, resolution, rebound, logs)
