"""Lectura, validación y reescritura segura de paquetes de flujo."""
import copy
import json
import os
import re
import zipfile
from .core import (CLOUD_ACCOUNT, logger)
from .workbooks import (_ds_repo_id)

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

def _is_excel_node(obj):
    """Identifica el OBJETO CONEXIÓN de un Excel local (class=excel-direct), NO el
    nodo .v1.LoadExcel. Así no se cuenta doble (el nodo y la conexión) ni se parchea
    el lugar equivocado: lo que hay que reescribir es la conexión."""
    if not isinstance(obj, dict):
        return False
    attrs = obj.get("connectionAttributes", {}) or {}
    cls = (attrs.get("class", "") or "").lower()
    ct = (obj.get("connectionType", "") or "").lower()
    # Ya es conexión de nube → no es un Excel local a migrar.
    if "cloudfile" in cls or "onedrive" in cls or "sharepoint" in cls:
        return False
    # Debe tener atributos de conexión Excel (clase). El nodo input tiene attrs vacíos.
    if "excel" in cls or "textscan" in cls:
        return True
    if cls and ("excel" in ct or "textscan" in ct):
        return True
    return False

CLOUD_CLASSES = ("onedrive", "sharepoint")

def _is_cloud_node(obj):
    """Detecta nodos cuya conexión YA es OneDrive/SharePoint (para usar de plantilla)."""
    if not isinstance(obj, dict):
        return False
    ct = (obj.get("connectionType", "") or "").lower()
    attrs = obj.get("connectionAttributes", {}) or {}
    cls = (attrs.get("class", "") or "").lower()
    return any(c in ct for c in CLOUD_CLASSES) or any(c in cls for c in CLOUD_CLASSES)

def _set_by_path(d, dotted, value):
    """Asigna value en d siguiendo una ruta con puntos (crea dicts intermedios)."""
    parts = [p for p in str(dotted).split(".") if p]
    if not parts:
        return
    cur = d
    for p in parts[:-1]:
        if not isinstance(cur.get(p), dict):
            cur[p] = {}
        cur = cur[p]
    cur[parts[-1]] = value

def extract_cloud_template(obj, found=None):
    """
    Busca la PRIMERA conexión OneDrive/SharePoint dentro de un flujo ya cargado
    como dict y devuelve su bloque para usarlo como plantilla:
        { "connectionType": ..., "connectionAttributes": {...} }
    Retorna None si el flujo no tiene ninguna conexión de nube.
    """
    if found is None:
        found = []
    if isinstance(obj, dict):
        if _is_cloud_node(obj) and obj.get("connectionAttributes"):
            found.append({
                "connectionType": obj.get("connectionType", "onedrive"),
                "connectionAttributes": copy.deepcopy(obj.get("connectionAttributes", {})),
            })
            return found[0]
        for v in obj.values():
            r = extract_cloud_template(v, found)
            if r:
                return r
    elif isinstance(obj, list):
        for it in obj:
            r = extract_cloud_template(it, found)
            if r:
                return r
    return found[0] if found else None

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
        with zipfile.ZipFile(pp, "w", zipfile.ZIP_DEFLATED) as zo:
            for item in zi.infolist():
                name_lower = item.filename.lower()
                if name_lower in ("displaysettings", "displaysettings.json") or \
                   name_lower.endswith("/displaysettings"):
                    zo.writestr(item.filename, new_bytes)
                    ds_replaced = True
                    logger.info("displaySettings reemplazado en '%s'", item.filename)
                else:
                    zo.writestr(item.filename, zi.read(item.filename))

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

def patch_tflx(tflx_path, hr, out_name="", out_luid="",
               excel_replacements=None, cloud=None,
               fix_display_settings=False, display_settings_override=None,
               ds_rebind=None, dest_ds=None):
    """
    Parchea un .tflx:
      1. Reemplazo de hosts en todos los archivos de texto
      2. Cambio de projectName/projectLuid en outputs
      3. Reemplazo de conexiones Excel -> OneDrive/SharePoint (por plantilla)
      4. Reapuntado de fuentes de datos publicadas (ds_rebind)
      5. (NUEVO v4.6) Corrección de displaySettings
    Retorna (patched_path, host_count, output_count, excel_count, ds_fixed)
    """
    if not hr and not (out_name and out_luid) and not excel_replacements \
       and not fix_display_settings and not display_settings_override \
       and not ds_rebind and not dest_ds:
        return tflx_path, 0, 0, 0, False

    bd = os.path.dirname(tflx_path)
    bn = os.path.basename(tflx_path)
    ne, ext = os.path.splitext(bn)
    if not ext:
        ext = ".tflx"
    pp = os.path.join(bd, ne + "_patched" + ext)
    if os.path.abspath(pp) == os.path.abspath(tflx_path):
        pp = os.path.join(bd, "patched_" + bn)

    hc = 0; oc = 0; ec = 0; ds_fixed = False

    # ── Pre-scan: qué conexiones Excel se convierten a nube, para eliminar su data empaquetada ──
    drop_data_ids = set()
    if excel_replacements:
        try:
            with zipfile.ZipFile(tflx_path, "r") as zpre:
                for it in zpre.infolist():
                    nl = it.filename.lower()
                    if nl in ("flow", "flow.json") or nl.endswith("/flow"):
                        pre_flow = json.loads(zpre.read(it.filename).decode("utf-8"))
                        found = find_excel_connections(pre_flow)
                        for f in found:
                            for rep in excel_replacements:
                                if rep.get("idx") == f["idx"] and rep.get("action") == "replace" \
                                   and f.get("connection_id"):
                                    drop_data_ids.add(f["connection_id"])
                        break
        except Exception as e:
            logger.warning("No se pudo pre-escanear conexiones Excel: %s", e)

    try:
        with zipfile.ZipFile(tflx_path, "r") as zi:
            bad = zi.testzip()
            if bad:
                raise zipfile.BadZipFile(f"Corrupto: {bad}")
            with zipfile.ZipFile(pp, "w", zipfile.ZIP_DEFLATED) as zo:
                for item in zi.infolist():
                    name_lower = item.filename.lower()

                    # ── Eliminar data empaquetada de conexiones convertidas a nube ──
                    if drop_data_ids:
                        parts = item.filename.split("/")
                        if len(parts) >= 2 and parts[0] == "Data" and parts[1] in drop_data_ids:
                            logger.info("Quitando data empaquetada huérfana: %s", item.filename)
                            continue

                    data = zi.read(item.filename)
                    if not (name_lower in ("flow", "displaysettings") or name_lower.endswith(("/flow", "/displaysettings", ".json", ".xml", ".tds", ".twb"))):
                        zo.writestr(item.filename, data)
                        continue

                    # ── displaySettings: reemplazar o corregir ──
                    if name_lower in ("displaysettings", "displaysettings.json") or \
                       name_lower.endswith("/displaysettings"):
                        if display_settings_override:
                            new_ds = json.dumps(
                                display_settings_override,
                                indent=2, ensure_ascii=False
                            ).encode("utf-8")
                            zo.writestr(item.filename, new_ds)
                            ds_fixed = True
                            logger.info("displaySettings reemplazado con override.")
                            continue
                        elif fix_display_settings:
                            try:
                                ds_json = json.loads(data.decode("utf-8"))
                                ds_json = fix_negative_ordinals(ds_json)
                                new_ds = json.dumps(
                                    ds_json, indent=2, ensure_ascii=False
                                ).encode("utf-8")
                                zo.writestr(item.filename, new_ds)
                                ds_fixed = True
                                logger.info("displaySettings auto-corregido.")
                                continue
                            except (json.JSONDecodeError, UnicodeDecodeError) as e:
                                logger.warning("No se pudo parsear displaySettings: %s", e)

                    try:
                        text = data.decode("utf-8")
                        mod = False

                        # ── Reemplazo de hosts ──
                        for s, r in hr:
                            if s.lower() in text.lower():
                                n = len(re.findall(re.escape(s), text, re.IGNORECASE))
                                text = re.sub(re.escape(s), lambda _m: r, text, flags=re.IGNORECASE)
                                hc += n; mod = True

                        isf = name_lower in ("flow", "flow.json") or name_lower.endswith("/flow")

                        # ── Parcheo de outputs (projectName/projectLuid) ──
                        if isf and out_name and out_luid:
                            try:
                                fj = json.loads(text)
                                p = patch_json_outputs(fj, out_name, out_luid)
                                if p > 0:
                                    text = json.dumps(fj, indent=2, ensure_ascii=False)
                                    oc += p; mod = True
                            except json.JSONDecodeError:
                                text, n = re.subn(
                                    r'"projectName"\s*:\s*"[^"]*"',
                                    f'"projectName":"{out_name}"', text)
                                if n > 0:
                                    mod = True; oc += n
                                text, n = re.subn(
                                    r'"projectLuid"\s*:\s*"[^"]*"',
                                    f'"projectLuid":"{out_luid}"', text)
                                if n > 0:
                                    mod = True

                        # ── Parcheo Excel -> OneDrive/SharePoint (por plantilla) ──
                        if isf and excel_replacements:
                            try:
                                fje = json.loads(text)
                                pe = patch_excel_to_cloud(fje, excel_replacements, cloud)
                                if pe > 0:
                                    text = json.dumps(fje, indent=2, ensure_ascii=False)
                                    ec += pe; mod = True
                            except json.JSONDecodeError:
                                pass

                        # ── Reapuntado de fuentes de datos publicadas (contentUrl real) ──
                        if isf:
                            try:
                                fjr = json.loads(text)
                                pr = patch_sqlproxy_rebind(fjr, ds_rebind, dest_ds)
                                if pr > 0:
                                    text = json.dumps(fjr, indent=2, ensure_ascii=False)
                                    mod = True
                                    logger.info("Reapuntadas %d fuentes de datos al contentUrl de Prod.", pr)
                            except json.JSONDecodeError:
                                pass

                        zo.writestr(item.filename, text if mod else data)
                    except (UnicodeDecodeError, AttributeError):
                        zo.writestr(item.filename, data)

    except zipfile.BadZipFile as zbf:
        if os.path.exists(pp):
            try:
                os.remove(pp)
            except Exception:
                pass
        raise ValueError(f"Archivo corrupto ({zbf})")

    # ── Verificación post-escritura: el .tflx parcheado debe abrir y el flow ser JSON válido ──
    try:
        with zipfile.ZipFile(pp, "r") as zv:
            bad = zv.testzip()
            if bad:
                raise zipfile.BadZipFile(f"entrada dañada: {bad}")
            found_flow = False
            for it in zv.infolist():
                nl = it.filename.lower()
                if nl in ("flow", "flow.json") or nl.endswith("/flow"):
                    parsed = json.loads(zv.read(it.filename).decode("utf-8"))
                    if not isinstance(parsed, dict):
                        raise ValueError("El flow debe ser un objeto JSON.")
                    found_flow = True
                    break
            if not found_flow:
                raise ValueError("El paquete no contiene flow.json.")
    except Exception as ve:
        if os.path.exists(pp):
            try:
                os.remove(pp)
            except Exception:
                pass
        raise ValueError(f"El archivo parcheado quedó inválido y no se publicará ({ve})")

    logger.info(
        "Parcheo completado: %d hosts, %d salidas, %d excel, ds_fixed=%s",
        hc, oc, ec, ds_fixed
    )
    return pp, hc, oc, ec, ds_fixed

def inspect_nodes(obj):
    r = []
    if isinstance(obj, dict):
        bt = obj.get("baseType", "")
        nt = obj.get("nodeType", "")
        pn = obj.get("projectName", "")
        pl = obj.get("projectLuid", "")
        db = obj.get("dbname", "")
        ct = obj.get("connectionType", "")
        if bt == "output":
            r.append({"type": "output", "nodeType": nt, "projectName": pn,
                       "projectLuid": pl, "dbname": db})
        elif nt and ("Load" in nt or "Sql" in nt):
            r.append({"type": "input", "nodeType": nt, "projectName": pn, "dbname": db})
        elif ct:
            cls = obj.get("connectionAttributes", {}).get("class", "")
            srv = obj.get("connectionAttributes", {}).get("server", "")
            r.append({"type": "connection", "connectionType": ct, "class": cls, "server": srv})
        for v in obj.values():
            r.extend(inspect_nodes(v))
    elif isinstance(obj, list):
        for i in obj:
            r.extend(inspect_nodes(i))
    return r

def find_excel_connections(obj, idx_counter=None):
    if idx_counter is None:
        idx_counter = [0]
    results = []
    if isinstance(obj, dict):
        if _is_excel_node(obj):
            at = obj.get("connectionAttributes", {}) or {}
            ct = obj.get("connectionType", "") or ""
            nt = obj.get("nodeType", "") or ""
            cl = at.get("class", "") or ""
            # Nombre de archivo sugerido (auto): cloudFileName, o basename de filename, o name del nodo
            raw_name = at.get("cloudFileName", "") or at.get("filename", "") or obj.get("name", "")
            suggested = re.split(r"[\\/]", str(raw_name))[-1] if raw_name else ""
            results.append({
                "idx": idx_counter[0],
                "connectionType": ct or cl,
                "filename": at.get("filename", "") or obj.get("name", ""),
                "server": at.get("server", "") or at.get("directory", ""),
                "class_name": cl or ct,
                "nodeName": obj.get("name", "?"),
                "nodeType": nt,
                "connection_id": obj.get("id", "") or obj.get("connectionId", ""),
                "suggested_name": suggested,
                "sheets": [],
            })
            idx_counter[0] += 1
        for v in obj.values():
            results.extend(find_excel_connections(v, idx_counter))
    elif isinstance(obj, list):
        for item in obj:
            results.extend(find_excel_connections(item, idx_counter))
    return results

def _attach_sheets(flow_json, ec_list):
    """Asocia a cada conexión Excel la(s) hoja(s) (relation.table) de los nodos
    input que la usan, correlacionando por connectionId."""
    if not isinstance(flow_json, dict):
        return
    nodes = flow_json.get("nodes", {})
    node_iter = nodes.values() if isinstance(nodes, dict) else (nodes if isinstance(nodes, list) else [])
    by_conn = {}
    for n in node_iter:
        if not isinstance(n, dict):
            continue
        cid = n.get("connectionId")
        rel = n.get("relation") or {}
        tbl = rel.get("table") if isinstance(rel, dict) else None
        if cid and tbl:
            by_conn.setdefault(cid, [])
            if tbl not in by_conn[cid]:
                by_conn[cid].append(tbl)
    for ec in ec_list:
        cid = ec.get("connection_id")
        if cid and cid in by_conn:
            ec["sheets"] = by_conn[cid]

def find_sqlproxy_refs(flow_json):
    """Lista las referencias a fuentes de datos publicadas (.LoadSqlProxy):
    {datasourceName, projectName, dbname, nodeName}."""
    refs = []
    if not isinstance(flow_json, dict):
        return refs
    nodes = flow_json.get("nodes", {})
    node_iter = nodes.values() if isinstance(nodes, dict) else (nodes if isinstance(nodes, list) else [])
    for n in node_iter:
        if isinstance(n, dict) and "loadsqlproxy" in (n.get("nodeType", "") or "").lower():
            at = n.get("connectionAttributes", {}) or {}
            refs.append({
                "datasourceName": at.get("datasourceName", ""),
                "projectName": at.get("projectName", ""),
                "dbname": at.get("dbname", ""),
                "nodeName": n.get("name", ""),
            })
    return refs

def _normalize_dbname(name):
    """dbname base al estilo de Tableau: el punto pasa a '_', se quitan espacios,
    comas, tildes y ñ; se conservan letras/números ASCII y '_'.
    OJO: el servidor puede añadir un sufijo numérico interno (ej '_16946093415730')
    que NO se puede derivar del nombre — eso solo lo conoce Producción."""
    s = str(name).replace(".", "_")
    return "".join(ch for ch in s if (ch.isascii() and ch.isalnum()) or ch == "_")

def patch_sqlproxy_rebind(flow, rebinds, dest_full=None):
    """
    Reapunta TODOS los nodos LoadSqlProxy a la fuente correcta del DESTINO, fijando el
    'dbname' al **contentUrl REAL de Producción** (no derivado): el dbname de PreProd no
    coincide con el de Prod y por eso se perdía el enlace en algunos flujos.

    - Auto: por cada nodo, busca su fuente en Prod por (nombre+proyecto) o por nombre
      normalizado y usa su content_url real.
    - Manual (rebinds): [{from_name, from_project, to_name, to_project, to_content_url}]
      tiene prioridad para elegir otra fuente.
    dest_full: lista [{name, project, content_url}] de las fuentes de Producción.
    """
    if not isinstance(flow, dict):
        return 0
    dest_full = dest_full or []
    by_np = {}; by_repo = {}
    for d in dest_full:
        nm = d.get("name", ""); pr = d.get("project", ""); cu = d.get("content_url", "")
        by_np[(nm.lower(), pr.lower())] = (nm, pr, cu)
        repo = _ds_repo_id(nm)
        by_repo[repo] = None if repo in by_repo else (nm, pr, cu)
    rb_idx = {}
    for rb in (rebinds or []):
        rb_idx[((rb.get("from_name") or "").lower(), (rb.get("from_project") or "").lower())] = rb

    nodes = flow.get("nodes", {})
    niter = nodes.values() if isinstance(nodes, dict) else (nodes if isinstance(nodes, list) else [])
    cnt = 0
    for n in niter:
        if not isinstance(n, dict) or "loadsqlproxy" not in (n.get("nodeType", "") or "").lower():
            continue
        at = n.get("connectionAttributes", {}) or {}
        cur_name = at.get("datasourceName", "") or ""
        cur_proj = at.get("projectName", "") or ""
        key = (cur_name.lower(), cur_proj.lower())
        target = None
        rb = rb_idx.get(key)
        if rb and rb.get("to_name"):                       # elección manual
            cu = rb.get("to_content_url") or ""
            if not cu:
                r2 = (by_np.get((rb["to_name"].lower(), (rb.get("to_project") or "").lower()))
                      or by_repo.get(_ds_repo_id(rb["to_name"])))
                cu = r2[2] if r2 else ""
            target = (rb["to_name"], rb.get("to_project", "") or cur_proj, cu)
        else:                                              # auto-resolución contra Prod
            r2 = by_np.get(key) or by_repo.get(_ds_repo_id(cur_name))
            if r2:
                target = r2
        if not target or not target[2]:
            raise ValueError(f"Fuente sin resolver o ambigua en Producción: {cur_name} ({cur_proj})")
        if not any(d.get("content_url") == target[2] for d in dest_full):
            raise ValueError(f"contentUrl de destino inválido: {cur_name}")
        if target:
            at["datasourceName"] = target[0]
            at["projectName"] = target[1]
            if target[2]:
                at["dbname"] = target[2]                    # contentUrl REAL de Prod
            n["connectionAttributes"] = at
            cnt += 1
    return cnt

ONEDRIVE_DEFAULTS = {
    "class": "cloudfile:onedrivesharepoint-excel-direct",
    "cloudFileProvider": "onedrivesharepoint",
    "authentication": "auth-oauth",
    "instanceurl": "https://login.microsoftonline.com/common",
    "prep-protocol-role": ":prep-protocol-reader",
    "validate": "no",
    "cleaning": "no",
    "compat": "no",
    "is-single-table-union": "yes",
    "interpretationMode": "0",
}

def _build_onedrive_attrs(rep, base=None):
    """
    Construye los connectionAttributes de una conexión OneDrive/SharePoint Excel.
    Parte de una plantilla real (base) o de los valores por defecto conocidos, y
    completa los campos del archivo elegido en OneDrive.

    rep puede traer:
      cloud_path  -> parentReference.path de Graph ('/drive/root:/carpeta...')
      cloud_name  -> 'archivo.xlsx'
      account     -> cuenta OAuth (por defecto CLOUD_ACCOUNT)
      web_url     -> URL del archivo (fallback)
    """
    at = copy.deepcopy(base) if isinstance(base, dict) else {}
    for k, v in ONEDRIVE_DEFAULTS.items():
        at.setdefault(k, v)
    # Forzamos los campos que definen el conector de nube
    at["class"] = ONEDRIVE_DEFAULTS["class"]
    at["authentication"] = "auth-oauth"
    at["cloudFileProvider"] = "onedrivesharepoint"
    at["username"] = rep.get("account") or at.get("username") or CLOUD_ACCOUNT
    # Quitamos atributos propios del Excel local
    at.pop("directory", None)
    at.pop("server", None)

    name = rep.get("cloud_name") or rep.get("new_filename") or ""
    # Normaliza la carpeta al formato de Tableau: /drive/root:/Carpeta/Subcarpeta
    path = (rep.get("cloud_path") or "").strip().replace("\\", "/")
    if path and not path.startswith("/drive/root:") and not path.startswith("/drives/"):
        path = "/drive/root:/" + path.strip("/")
    if not path:
        path = "/drive/root:"
    path = path.rstrip("/")
    if name:
        file_id = path + "/" + name
        if file_id.startswith("/drive/root:"):
            req = "https://graph.microsoft.com/v1.0/me" + file_id + ":/content"
        else:
            req = "https://graph.microsoft.com/v1.0" + file_id + ":/content"
        at["cloudFileName"] = name
        at["cloudFileExtension"] = name.rsplit(".", 1)[-1] if "." in name else "xlsx"
        at["cloudFileMetadata_-_folder"] = path
        at["cloudFileId"] = file_id
        at["cloudFileRequestURL"] = req
        at["filename"] = name
    elif rep.get("web_url"):
        at["cloudFileRequestURL"] = rep["web_url"]
    return at

def patch_excel_to_cloud(obj, replacements, cloud=None, counter=None):
    """
    Reemplaza conexiones Excel locales por OneDrive/SharePoint INJERTANDO el bloque
    de conexión real de un flujo que ya funciona (plantilla). Conserva los IDs, el
    nombre y la 'relation' del nodo Excel; solo cambia el conector y el archivo.

    replacements: [{ "idx": int, "action": "replace", "new_path": "<url/archivo>" }, ...]
    cloud:        {
                    "connection_type": "onedrive",        # class de Tableau (NO 'sharepoint')
                    "template": { ...connectionAttributes de un flujo bueno... },
                    "path_field": "filename"               # atributo que guarda el archivo
                  }
    Devuelve el número de nodos reemplazados.
    """
    cloud = cloud or {}
    template = cloud.get("template") or {}
    counter = [0]
    converted = []      # ids de conexiones convertidas a nube

    def walk(o):
        if isinstance(o, dict):
            if _is_excel_node(o):
                ci = counter[0]; counter[0] += 1
                for rep in replacements:
                    if rep.get("idx") == ci and rep.get("action") == "replace":
                        base = template if template else (o.get("connectionAttributes") or {})
                        o["connectionAttributes"] = _build_onedrive_attrs(rep, base)
                        o["connectionType"] = ".v1.SqlConnection"
                        o["isPackaged"] = False          # la nube NO va empaquetada
                        if o.get("id"):
                            converted.append(o["id"])
                        break
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for it in o:
                walk(it)

    walk(obj)

    # Los inputs que cargaban Excel LOCAL deben pasar de .v1.LoadExcel a .v1.LoadSql
    # (así está en un flujo OneDrive que funciona); si no, Tableau lo da por dañado.
    if converted:
        cset = set(converted)
        nodes = obj.get("nodes", {}) if isinstance(obj, dict) else {}
        niter = nodes.values() if isinstance(nodes, dict) else (nodes if isinstance(nodes, list) else [])
        for n in niter:
            if isinstance(n, dict) and n.get("connectionId") in cset:
                ntn = (n.get("nodeType", "") or "").replace(".", "").replace("_", "").lower()
                if "loadexcel" in ntn:
                    n["nodeType"] = ".v1.LoadSql"

    return len(converted)
