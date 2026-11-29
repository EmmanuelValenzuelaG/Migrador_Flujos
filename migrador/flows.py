"""Validación y reescritura de paquetes de Tableau Prep."""
import json
from pathlib import Path
import re
import zipfile

from .core import logger
from .flow_connections import find_excel_connections, patch_excel_to_cloud, patch_sqlproxy_rebind
from .flow_settings import fix_negative_ordinals
from .zipstream import copy_entry

def patch_json_outputs(obj, name, luid):
    c = 0
    if isinstance(obj, dict):
        if obj.get("baseType") == "output" or obj.get("nodeType", "").lower().find("publish") >= 0:
            if "projectName" in obj:
                obj["projectName"] = name
            if "projectLuid" in obj:
                obj["projectLuid"] = luid
            c += 1
        for v in obj.values():
            c += patch_json_outputs(v, name, luid)
    elif isinstance(obj, list):
        for i in obj:
            c += patch_json_outputs(i, name, luid)
    return c



def _is_flow_member(name):
    return name in ("flow", "flow.json") or name.endswith("/flow")


def _flow_dict(data):
    parsed = json.loads(data)
    if not isinstance(parsed, dict):
        raise ValueError("El flujo debe ser un objeto JSON.")
    return parsed


def _drop_excel_members(package, replacements):
    if not replacements:
        return set()
    indices = {row.get("idx") for row in replacements if row.get("action") == "replace"}
    for name in package.namelist():
        if _is_flow_member(name.lower()):
            flow = _flow_dict(package.read(name))
            return {row["connection_id"] for row in find_excel_connections(flow)
                    if row["idx"] in indices and row.get("connection_id")}
    return set()


def _replace_hosts(text, rules):
    total = 0
    for source, destination in rules:
        if source:
            text, count = re.subn(re.escape(source), lambda _: destination, text, flags=re.IGNORECASE)
            total += count
    return text, total


def _patch_flow_member(data, hr, out_name, out_luid, replacements, cloud, rebind, catalog):
    text, host_count = _replace_hosts(data.decode("utf-8"), hr)
    flow = _flow_dict(text)
    outputs = patch_json_outputs(flow, out_name, out_luid) if out_name and out_luid else 0
    excel = patch_excel_to_cloud(flow, replacements, cloud) if replacements else 0
    rebound = patch_sqlproxy_rebind(flow, rebind, catalog)
    if rebound:
        logger.info("Reapuntadas %d fuentes de datos al contentUrl de Producción.", rebound)
    patched = json.dumps(flow, indent=2, ensure_ascii=False) if outputs or excel or rebound else text
    return patched, host_count, outputs, excel


def patch_tflx(tflx_path, hr, out_name="", out_luid="", excel_replacements=None, cloud=None,
               fix_display_settings=False, display_settings_override=None, ds_rebind=None, dest_ds=None):
    """Valida el paquete y aplica los cambios de un flujo a una copia local."""
    source = Path(tflx_path)
    destination = source.with_name(f"{source.stem}_patched{source.suffix or '.tflx'}")
    host_count = outputs = excel = 0
    settings_fixed = found_flow = False
    try:
        with zipfile.ZipFile(source) as original:
            if bad := original.testzip():
                raise ValueError(f"Paquete corrupto: {bad}.")
            drop = _drop_excel_members(original, excel_replacements)
            with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as patched:
                for entry in original.infolist():
                    parts = entry.filename.split("/")
                    if len(parts) >= 2 and parts[0] == "Data" and parts[1] in drop:
                        continue
                    name = entry.filename.lower()
                    is_settings = name in ("displaysettings", "displaysettings.json") or name.endswith("/displaysettings")
                    if not (_is_flow_member(name) or is_settings or name.endswith((".json", ".xml", ".tds", ".twb"))):
                        copy_entry(original, entry, patched)  # extractos y datos: por bloques
                        continue
                    content = original.read(entry)
                    if _is_flow_member(name):
                        found_flow = True
                        content, count, output, replaced = _patch_flow_member(
                            content, hr, out_name, out_luid, excel_replacements, cloud, ds_rebind, dest_ds)
                        host_count += count
                        outputs += output
                        excel += replaced
                    elif is_settings:
                        if display_settings_override or fix_display_settings:
                            settings = display_settings_override or fix_negative_ordinals(_flow_dict(content))
                            content = json.dumps(settings, indent=2, ensure_ascii=False)
                            settings_fixed = True
                    elif name.endswith((".json", ".xml", ".tds", ".twb")):
                        try:
                            content, count = _replace_hosts(content.decode("utf-8"), hr)
                            host_count += count
                        except UnicodeDecodeError:
                            # Conserva las entradas auxiliares binarias aunque tengan extensión textual.
                            pass
                    patched.writestr(entry.filename, content)
            if not found_flow:
                raise ValueError("El paquete no contiene flow.json.")
        with zipfile.ZipFile(destination) as check:
            if bad := check.testzip():
                raise ValueError(f"Entrada dañada después del parcheo: {bad}.")
    except (OSError, zipfile.BadZipFile, UnicodeError, json.JSONDecodeError) as exc:
        destination.unlink(missing_ok=True)
        raise ValueError("El paquete de flujo no es válido y no se publicará.") from exc
    except ValueError:
        destination.unlink(missing_ok=True)
        raise
    return str(destination), host_count, outputs, excel, settings_fixed
