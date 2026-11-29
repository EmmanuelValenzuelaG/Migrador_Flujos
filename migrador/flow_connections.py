"""Inspección y reescritura de las conexiones de un flujo."""
import copy
import re

from .core import CLOUD_ACCOUNT
from .workbooks import _ds_repo_id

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
