"""Preparación, respaldo y publicación de flujos de Tableau Prep."""
from datetime import datetime
from pathlib import Path
import tempfile
import zipfile

import tableauserverclient as TSC

from .backups import backup_content
from .core import CONFIG, logger
from .flows import patch_tflx
from .permission_cache import _content_perm_invalidate
from .permission_metadata import _apply_prod_extras, _prod_note, _snapshot_prod_content
from .tableau import _dest_ds_full, _download_flow, ensure_source_connected, find_project, tableau_client
from .workbooks import _hr_from_config


def _log(logs, message, kind="info"):
    logs.append({"type": kind, "msg": message})


def _download_package(source, flow, directory, logs):
    for attempt in range(3):
        path = None
        try:
            path = _download_flow(source, flow.id, directory)
            with zipfile.ZipFile(path) as package:
                if package.testzip():
                    raise zipfile.BadZipFile("Paquete corrupto.")
            _log(logs, f"Descargado ({Path(path).stat().st_size / 1024:.1f} KB)", "success")
            return path
        except (zipfile.BadZipFile, OSError):
            if path:
                Path(path).unlink(missing_ok=True)
            if attempt == 2:
                raise
            _log(logs, f"Reintentando descarga ({attempt + 1}/2).", "warning")


def _connections(dest, published, logs):
    result = []
    try:
        dest.flows.populate_connections(published)
        for connection in getattr(published, "connections", []) or []:
            address = getattr(connection, "server_address", "") or ""
            kind = getattr(connection, "connection_type", "?")
            ok = not (CONFIG["SOURCE_HOST"] and CONFIG["SOURCE_HOST"].lower() in address.lower())
            result.append({"type": kind, "address": address, "ok": ok})
            if not ok:
                _log(logs, f"La conexión publicada aún apunta al host de origen: {address}", "warning")
    except Exception:
        logger.warning("No se pudieron verificar las conexiones publicadas.", exc_info=True)
        _log(logs, "El flujo se publicó, pero no se pudieron verificar sus conexiones.", "warning")
    return result


def _publish(dest, project, output, flow, path, snapshot, data, executor, result):
    logs = result["logs"]
    backup = backup_content(dest, dest.flows, snapshot, "flow")
    if backup:
        _log(logs, f"Respaldo previo conservado en {backup}")
        result["backup_path"] = backup
    _log(logs, "Publicando en Producción...")
    item = TSC.FlowItem(project_id=project.id, name=flow.name)
    published = dest.flows.publish(item, path, mode=TSC.Server.PublishMode.Overwrite)
    _content_perm_invalidate("dest")
    _log(logs, "Flujo publicado correctamente.", "success")
    note = _prod_note(data.get("note", ""), executor)
    for kind, message in _apply_prod_extras(dest, dest.flows, published, note, data.get("viewers", []), snapshot):
        _log(logs, message, kind)
    connections = _connections(dest, published, logs)
    warnings = sum(entry["type"] == "warning" for entry in logs)
    return {**result, "state": "COMPLETED_WITH_WARNINGS" if warnings else "COMPLETED",
            "published_id": published.id, "dest_project": project.name, "output_project": output.name,
            "connections": connections, "report": {"advertencias": warnings, "conexiones": len(connections)},
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}


def migrate_flow(flow, data, executor, logs):
    dest_project = data["dest_project"]
    output_project = data["output_project"]
    for prefix in ("explorer/", "explorar/", "explore/"):
        if output_project.lower().startswith(prefix):
            output_project = output_project[len(prefix):]
            break
    dry = data.get("dry_run", False)
    with tempfile.TemporaryDirectory() as directory:
        dest = tableau_client("dest")
        _log(logs, f"Conectado a Producción (API v{dest.version})", "success")
        project, output = find_project(dest, dest_project), find_project(dest, output_project)
        _log(logs, f"Flujo irá a {project.name}. Salida irá a {output.name}", "success")
        _log(logs, f"Descargando «{flow.name}»...")
        original = _download_package(ensure_source_connected(), flow, directory, logs)
        path, hosts, outputs, excel, settings_fixed = patch_tflx(
            original, _hr_from_config(), output.name, output.id,
            excel_replacements=data.get("excel_replacements"),
            cloud=data.get("cloud"), fix_display_settings=data.get("fix_display_settings", False),
            display_settings_override=data.get("display_settings_json"), ds_rebind=data.get("ds_rebind"),
            dest_ds=_dest_ds_full(),
        )
        _log(logs, f"Parcheo: {hosts} hosts, {outputs} salidas, {excel} conexiones Excel.", "success")
        snapshot = _snapshot_prod_content(dest.flows, flow.name, project.id)
        result = {"ok": True, "dry_run": dry, "flow": flow.name, "dest_project": dest_project,
                  "output_project": output_project, "host_count": hosts, "output_count": outputs,
                  "logs": logs}
        if dry:
            return result
        result.update(excel_count=excel, display_settings_fixed=settings_fixed)
        return _publish(dest, project, output, flow, path, snapshot, data, executor, result)
