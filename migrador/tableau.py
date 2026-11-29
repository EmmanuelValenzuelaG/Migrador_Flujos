"""Cliente Tableau: sesiones compartidas, cachés, reintentos y descargas."""
import os
import re

import tableauserverclient as TSC
from .core import (CONFIG, _TB_LOCK, _TB_POOL, logger, state)
from .errors import (classify_tableau_error)
from .tls import tableau_tls_verify

class TableauContentDownloadError(RuntimeError):
    """Error de descarga con metadata suficiente para clasificarlo y auditarlo."""
    def __init__(self, status_code, url, content=b""):
        self.code = status_code
        self.status_code = status_code
        self.url = url
        self.content = content or b""
        super().__init__(f"HTTP {status_code} al descargar contenido desde Tableau.")

def _ver_tuple(v):
    """'3.25' -> (3, 25). Para comparar versiones de API como (major, minor)."""
    try:
        parts = str(v or "0").split(".")
        return (int(parts[0]), int(parts[1]) if len(parts) > 1 else 0)
    except Exception:
        return (0, 0)

def _ver_lt(a, b):
    """True si la versión a es MENOR (más vieja) que b. '3.3' < '3.25' → True."""
    return _ver_tuple(a) < _ver_tuple(b)

def tb_connect(url, site, name, val):
    auth = TSC.PersonalAccessTokenAuth(name, val, site_id=site)
    s = TSC.Server(url)
    verify = tableau_tls_verify()
    s.add_http_options({"verify": verify, "timeout": (15, 300)})
    s.session.verify = verify
    _boost_session_pool(s)   # pool + reintentos con backoff para TODAS las llamadas
    s.auth.sign_in(auth)
    # Negociar la versión real UNA sola vez, ya autenticado (antes se hacía 2 veces =
    # 2 round-trips extra por conexión). El piso duro de abajo cubre si esto falla.
    try:
        s.use_server_version()
    except Exception:
        pass
    # Piso mínimo DURO: PF corre Tableau 2025.1 (API 3.25). Si use_server_version
    # falla o el .env trae un valor viejo, se usaría una API incompatible.
    # OJO: las versiones se comparan como (major, minor), NO como float —
    #    "3.21" es MÁS NUEVA que "3.3" aunque 3.3 > 3.21 numéricamente. Nunca bajamos.
    try:
        minimum = CONFIG.get("MIN_API_VERSION") or "3.25"
        if _ver_lt(s.version, minimum):
            s.version = minimum
    except Exception:
        s.version = CONFIG.get("MIN_API_VERSION") or "3.25"
    logger.info("Conectado a %s (API v%s)", url, s.version)
    return s

def _download_content(server, endpoint, item_id, out_dir, default_ext, include_extract=True):
    """Descarga paquetes Tableau sin depender del parser de cabeceras de TSC 0.28.

    Funciona para flows, workbooks y datasources; valida status, tamaño y escritura
    atómica para no dejar paquetes parciales si la red se corta.
    """
    url = "{0}/{1}/content".format(endpoint.baseurl, item_id)
    params = {"includeExtract": "true"} if include_extract else None
    resp = server.session.get(url, params=params,
                              headers={"X-Tableau-Auth": server.auth_token},
                              stream=True, timeout=(15, 300), verify=getattr(server.session, "verify", True))
    if resp.status_code >= 400:
        try:
            content = (resp.content or b"")[:20_000]
        except Exception:
            content = b""
        finally:
            resp.close()
        raise TableauContentDownloadError(resp.status_code, url, content)
    fname = f"{item_id}{default_ext}"
    cd = resp.headers.get("Content-Disposition") or resp.headers.get("content-disposition")
    if cd:
        match = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', cd)
        if match:
            candidate = os.path.basename(match.group(1).strip().replace("\\", "/"))
            if candidate and candidate not in (".", ".."):
                fname = candidate
    if not os.path.splitext(fname)[1]:
        fname += default_ext
    final_path = os.path.join(out_dir, fname)
    temp_path = final_path + ".part"
    try:
        size = 0
        with open(temp_path, "wb") as handle:
            for chunk in resp.iter_content(65536):
                if chunk:
                    handle.write(chunk)
                    size += len(chunk)
        expected = resp.headers.get("Content-Length")
        if expected and not resp.headers.get("Content-Encoding") and int(expected) != size:
            raise ValueError("La descarga no coincide con Content-Length.")
        if size < 100:
            raise ValueError(f"Tableau devolvió un archivo incompleto ({size} bytes).")
        os.replace(temp_path, final_path)
        return final_path
    finally:
        try:
            resp.close()
        except Exception:
            pass
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass

def _download_flow(server, flow_id, out_dir):
    """Descarga robusta de un .tflx. Evita el bug de TSC 0.28 (`flows.download`):
    - lee `Content-Disposition` con cgi y truena con KeyError si el header no viene;
    - con la capa de reintentos, el stream se consume y da StreamConsumedError.
    Aquí hacemos el GET directo, validamos el status (500 → error claro, no KeyError),
    derivamos el nombre nosotros y leemos el stream UNA sola vez."""
    return _download_content(server, server.flows, flow_id, out_dir, ".tflx",
                             include_extract=True)

def tb_disconnect(s):
    """Cierra una conexión, EXCEPTO si es una sesión compartida del pool
    (cerrarla rompería a los demás endpoints que la están usando)."""
    try:
        if s is None:
            return
        with _TB_LOCK:
            if s in _TB_POOL.values():
                return
        s.auth.sign_out()
    except Exception:
        pass

def ensure_source_connected():
    """Devuelve la sesión compartida de Test. La validación real la hace tb_call
    (reintento ante 401); el chequeo antiguo con server_info era un endpoint PÚBLICO
    que respondía OK aunque el token estuviera muerto — nunca detectaba nada."""
    s = _server_conn("source")
    state["source_server"] = s
    return s

def find_project(server, path):
    ap = list(TSC.Pager(server.projects))
    if "/" in path:
        parts = [p.strip() for p in path.split("/") if p.strip()]
        cur = None
        for p in ap:
            if p.name.lower() == parts[0].lower() and p.parent_id is None:
                cur = p; break
        if not cur:
            for p in ap:
                if p.name.lower() == parts[0].lower():
                    cur = p; break
        if not cur:
            raise ValueError(f"Carpeta raíz '{parts[0]}' no encontrada.")
        for part in parts[1:]:
            found = False
            for p in ap:
                if p.name.lower() == part.lower() and p.parent_id == cur.id:
                    cur = p; found = True; break
            if not found:
                ch = [p.name for p in ap if p.parent_id == cur.id]
                raise ValueError(
                    f"'{part}' no encontrada en '{cur.name}'. "
                    f"Disponibles: {', '.join(ch[:10])}"
                )
        return cur
    else:
        for p in ap:
            if p.name.lower() == path.lower():
                return p
        raise ValueError(f"Carpeta '{path}' no encontrada.")

def build_project_paths(server):
    projects = [(p.id, p.name, p.parent_id) for p in TSC.Pager(server.projects)]
    by_id = {pid: (name, parent) for pid, name, parent in projects}
    paths = []
    for pid, name, parent in projects:
        parts = [name]; cp = parent; d = 0
        while cp and cp in by_id and d < 20:
            pn, pp = by_id[cp]; parts.insert(0, pn); cp = pp; d += 1
        paths.append("/".join(parts))
    return sorted(paths)

def _dest_ds_full(force=False):
    """Fuentes del DESTINO con su contentUrl real: [{name, project, content_url}] (cacheado)."""
    if not force and state.get("dest_ds_full") is not None:
        return state["dest_ds_full"]
    dest = _server_conn("dest")
    try:
        out = [{"name": d.name,
                "project": getattr(d, "project_name", "") or "",
                "content_url": getattr(d, "content_url", "") or ""}
               for d in TSC.Pager(dest.datasources)]
    finally:
        tb_disconnect(dest)
    state["dest_ds_full"] = out
    return out

def _get_dest_datasources(force=False):
    """Compat: [(name, project_name), ...] derivado de _dest_ds_full."""
    return [(d["name"], d["project"]) for d in _dest_ds_full(force)]

def _dest_users(force=False):
    """Usuarios del servidor destino (para el multiselección): [{id, name}] (cacheado).
    Con auto-reconexión si la sesión expiró; nunca cachea un resultado fallido."""
    if not force and state.get("dest_users") is not None:
        return state["dest_users"]
    us = tb_call("dest", lambda dest: [
        {"id": u.id, "name": u.name, "fullname": getattr(u, "fullname", "") or ""}
        for u in TSC.Pager(dest.users)])
    us.sort(key=lambda x: (x["name"] or "").lower())
    state["dest_users"] = us
    return us

def _server_conn(server_key):
    """Conexión COMPARTIDA a Tableau por servidor ('source'=Test, 'dest'=Producción).
    CRÍTICO: un PAT solo admite UNA sesión a la vez — cada sign-in nuevo con el mismo
    PAT invalida la sesión anterior. Antes cada endpoint abría su propia conexión y,
    con llamadas en paralelo (la UI carga lista+usuarios a la vez), una sesión mataba
    a la otra → 'a veces no cargan las fuentes'. Ahora hay UNA sesión por servidor,
    creada bajo lock y reutilizada por todos."""
    with _TB_LOCK:
        s = _TB_POOL.get(server_key)
        if s is not None:
            return s
        if server_key == "source":
            s = tb_connect(CONFIG["SOURCE_SERVER"], CONFIG["SOURCE_SITE"],
                           CONFIG["SOURCE_PAT_NAME"], CONFIG["SOURCE_PAT_VALUE"])
        else:
            s = tb_connect(CONFIG["DEST_SERVER"], CONFIG["DEST_SITE"],
                           CONFIG["DEST_PAT_NAME"], CONFIG["DEST_PAT_VALUE"])
        _TB_POOL[server_key] = s
        return s

def _tb_reset(server_key):
    """Descarta la sesión compartida (expirada/rota) para que la próxima reconecte."""
    with _TB_LOCK:
        s = _TB_POOL.pop(server_key, None)
    if s is not None:
        try:
            s.auth.sign_out()
        except Exception:
            pass

def tb_call(server_key, fn):
    """Ejecuta fn(conexión) con auto-reconexión: si Tableau responde 'sesión inválida'
    (401 — típico cuando el PAT firmó en otro lado o expiró), reconecta y reintenta 1 vez."""
    try:
        return fn(_server_conn(server_key))
    except Exception as e:
        if classify_tableau_error(e)["kind"] == "AUTH_ERROR":
            logger.warning("Sesión Tableau (%s) expirada — reconectando…", server_key)
            _tb_reset(server_key)
            return fn(_server_conn(server_key))
        raise

def _server_users(server_key, force=False):
    """Usuarios de un servidor (Test/Prod): [{id, name, fullname}] (cacheado).
    Con auto-reconexión si la sesión expiró; nunca cachea un resultado fallido."""
    ck = "users_" + server_key
    if not force and state.get(ck) is not None:
        return state[ck]
    us = tb_call(server_key, lambda s: [
        {"id": u.id, "name": u.name, "fullname": getattr(u, "fullname", "") or ""}
        for u in TSC.Pager(s.users)])
    us.sort(key=lambda x: (x["name"] or "").lower())
    state[ck] = us
    return us

def _boost_session_pool(s, size=24):
    """Amplía el pool de conexiones HTTP y agrega REINTENTOS con backoff exponencial
    para errores recuperables (429/500/502/503/504, timeouts y errores de red).
    Los no recuperables (400/401/403/404/409) NO se reintentan."""
    try:
        from requests.adapters import HTTPAdapter
        from urllib3.util.retry import Retry
        retry = Retry(
            total=2, connect=2, read=2, status=2, other=0,
            backoff_factor=0.4,                       # esperas ~0, 0.4, 0.8 s (falla rápido)
            status_forcelist=[429, 500, 502, 503, 504],
            allowed_methods=frozenset(["GET", "HEAD", "OPTIONS"]),
            raise_on_status=False, respect_retry_after_header=True,
        )
        ad = HTTPAdapter(pool_connections=size, pool_maxsize=size, max_retries=retry)
        s.session.mount("https://", ad)
        s.session.mount("http://", ad)
    except Exception:
        logger.warning("No se pudo configurar reintentos/pool de sesión", exc_info=True)
