"""Lectura, comparación y ajustes de paquetes de flujo."""
import copy
import json
import os
import zipfile

from .core import logger
from .zipstream import copy_entry

def fix_negative_ordinals(ds_dict):
    """
    Corrige ordinals negativos en fieldOrder.fieldOrdinals.
    Los remapea a valores positivos manteniendo el orden relativo.
    Retorna una copia corregida del dict.
    """
    ds = copy.deepcopy(ds_dict)
    fo = ds.get("fieldOrder", {})
    ordinals = fo.get("fieldOrdinals", {})

    if not ordinals:
        return ds

    neg_items = {k: v for k, v in ordinals.items() if isinstance(v, (int, float)) and v < 0}
    if not neg_items:
        logger.info("Sin ordinals negativos, nada que corregir.")
        return ds

    pos_items = {k: v for k, v in ordinals.items() if isinstance(v, (int, float)) and v >= 0}
    max_positive = max(pos_items.values()) if pos_items else 0
    step = 100

    # Ordenar negativos por su valor (de más negativo a menos negativo)
    sorted_negs = sorted(neg_items.items(), key=lambda x: x[1])

    # Asignar nuevos valores positivos secuenciales después del máximo actual
    new_start = max_positive + step
    for i, (field_name, _old_val) in enumerate(sorted_negs):
        new_val = new_start + (i * step)
        ordinals[field_name] = new_val
        logger.debug("  Corregido: %s  %d -> %d", field_name[:60], _old_val, new_val)

    # Actualizar minOrdinal y maxOrdinal
    all_vals = [v for v in ordinals.values() if isinstance(v, (int, float))]
    if all_vals:
        fo["minOrdinal"] = min(all_vals)
        fo["maxOrdinal"] = max(all_vals)

    logger.info(
        "Corregidos %d ordinals negativos (nuevo rango: %d - %d)",
        len(neg_items), fo.get("minOrdinal", 0), fo.get("maxOrdinal", 0)
    )
    return ds

def inspect_display_settings(ds_json):
    """
    Inspecciona displaySettings y retorna un reporte de campos problemáticos.
    """
    fo = ds_json.get("fieldOrder", {})
    ordinals = fo.get("fieldOrdinals", {})

    neg = {k: v for k, v in ordinals.items() if isinstance(v, (int, float)) and v < 0}
    pos = {k: v for k, v in ordinals.items() if isinstance(v, (int, float)) and v >= 0}

    report = {
        "total_campos": len(ordinals),
        "campos_positivos": len(pos),
        "campos_negativos": len(neg),
        "minOrdinal": fo.get("minOrdinal"),
        "maxOrdinal": fo.get("maxOrdinal"),
        "negativos": {k: v for k, v in sorted(neg.items(), key=lambda x: x[1])},
        "tiene_problemas": len(neg) > 0,
        "flowDisplaySettings_nodos": len(ds_json.get("flowDisplaySettings", {})),
        "hiddenColumns_nodos": len(ds_json.get("hiddenColumns", {})),
    }
    return report

def compare_display_settings(ds_a, ds_b):
    """
    Compara dos displaySettings y retorna diferencias.
    """
    ords_a = ds_a.get("fieldOrder", {}).get("fieldOrdinals", {})
    ords_b = ds_b.get("fieldOrder", {}).get("fieldOrdinals", {})

    keys_a = set(ords_a.keys())
    keys_b = set(ords_b.keys())

    solo_en_a = sorted(keys_a - keys_b)
    solo_en_b = sorted(keys_b - keys_a)

    valor_distinto = []
    for k in sorted(keys_a & keys_b):
        va, vb = ords_a[k], ords_b[k]
        if va != vb:
            valor_distinto.append({"campo": k, "valor_a": va, "valor_b": vb})

    # Comparar flowDisplaySettings
    fds_a = set(ds_a.get("flowDisplaySettings", {}).keys())
    fds_b = set(ds_b.get("flowDisplaySettings", {}).keys())

    # Comparar hiddenColumns
    hc_a = set(ds_a.get("hiddenColumns", {}).keys())
    hc_b = set(ds_b.get("hiddenColumns", {}).keys())

    return {
        "fieldOrdinals": {
            "solo_en_a": solo_en_a,
            "solo_en_b": solo_en_b,
            "valor_distinto": valor_distinto,
            "campos_a": len(ords_a),
            "campos_b": len(ords_b),
        },
        "flowDisplaySettings": {
            "nodos_solo_en_a": sorted(fds_a - fds_b),
            "nodos_solo_en_b": sorted(fds_b - fds_a),
        },
        "hiddenColumns": {
            "nodos_solo_en_a": sorted(hc_a - hc_b),
            "nodos_solo_en_b": sorted(hc_b - hc_a),
        },
    }

def extract_display_settings_from_tflx(tflx_path):
    """Extrae el JSON de displaySettings desde un archivo .tflx."""
    with zipfile.ZipFile(tflx_path, "r") as zf:
        for item in zf.infolist():
            name_lower = item.filename.lower()
            if name_lower in ("displaysettings", "displaysettings.json") or \
               name_lower.endswith("/displaysettings"):
                data = zf.read(item.filename)
                return json.loads(data.decode("utf-8")), item.filename
    raise FileNotFoundError("No se encontró displaySettings dentro del .tflx")

def extract_flow_json_from_tflx(tflx_path):
    """Extrae el JSON de flow desde un archivo .tflx."""
    with zipfile.ZipFile(tflx_path, "r") as zf:
        for item in zf.infolist():
            name_lower = item.filename.lower()
            if name_lower in ("flow", "flow.json") or name_lower.endswith("/flow"):
                data = zf.read(item.filename)
                return json.loads(data.decode("utf-8")), item.filename
    raise FileNotFoundError("No se encontró flow.json dentro del .tflx")

def apply_display_settings_to_tflx(tflx_path, new_ds_json):
    """
    Reemplaza displaySettings dentro de un .tflx con el JSON proporcionado.
    Retorna la ruta del archivo parcheado.
    """
    bd = os.path.dirname(tflx_path)
    bn = os.path.basename(tflx_path)
    ne, ext = os.path.splitext(bn)
    if not ext:
        ext = ".tflx"
    pp = os.path.join(bd, ne + "_ds_patched" + ext)

    new_bytes = json.dumps(new_ds_json, indent=2, ensure_ascii=False).encode("utf-8")
    ds_replaced = False

    with zipfile.ZipFile(tflx_path, "r") as zi:
        bad = zi.testzip()
        if bad:
            raise zipfile.BadZipFile(f"Archivo corrupto: {bad}")
        with zipfile.ZipFile(pp, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as zo:
            for item in zi.infolist():
                name_lower = item.filename.lower()
                if name_lower in ("displaysettings", "displaysettings.json") or \
                   name_lower.endswith("/displaysettings"):
                    zo.writestr(item.filename, new_bytes)
                    ds_replaced = True
                    logger.info("displaySettings reemplazado en '%s'", item.filename)
                else:
                    copy_entry(zi, item, zo)

    if not ds_replaced:
        os.remove(pp)
        raise FileNotFoundError("No se encontró displaySettings en el .tflx para reemplazar.")

    logger.info("Archivo parcheado (displaySettings): %s", pp)
    return pp

def compare_flows(flow_a, flow_b):
    """
    Compara dos flow JSONs y retorna diferencias estructurales.
    """
    nodes_a = set(flow_a.get("nodes", {}).keys())
    nodes_b = set(flow_b.get("nodes", {}).keys())

    conns_a = set(flow_a.get("connections", {}).keys())
    conns_b = set(flow_b.get("connections", {}).keys())

    init_a = set(flow_a.get("initialNodes", []))
    init_b = set(flow_b.get("initialNodes", []))

    # Comparar tipos de nodos
    node_types_diff = []
    for nid in sorted(nodes_a & nodes_b):
        na = flow_a["nodes"][nid]
        nb = flow_b["nodes"][nid]
        if na.get("nodeType") != nb.get("nodeType"):
            node_types_diff.append({
                "id": nid,
                "name_a": na.get("name", "?"),
                "type_a": na.get("nodeType", "?"),
                "name_b": nb.get("name", "?"),
                "type_b": nb.get("nodeType", "?"),
            })

    return {
        "nodos": {
            "total_a": len(nodes_a),
            "total_b": len(nodes_b),
            "solo_en_a": sorted(nodes_a - nodes_b),
            "solo_en_b": sorted(nodes_b - nodes_a),
            "tipos_distintos": node_types_diff,
        },
        "conexiones": {
            "total_a": len(conns_a),
            "total_b": len(conns_b),
            "solo_en_a": sorted(conns_a - conns_b),
            "solo_en_b": sorted(conns_b - conns_a),
        },
        "initialNodes": {
            "solo_en_a": sorted(init_a - init_b),
            "solo_en_b": sorted(init_b - init_a),
        },
        "version_a": f"{flow_a.get('majorVersion', '?')}.{flow_a.get('minorVersion', '?')}",
        "version_b": f"{flow_b.get('majorVersion', '?')}.{flow_b.get('minorVersion', '?')}",
        "documentId_a": flow_a.get("documentId", "?"),
        "documentId_b": flow_b.get("documentId", "?"),
    }

