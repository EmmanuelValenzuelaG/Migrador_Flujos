"""Cliente Tableau: sesiones compartidas, cachés, reintentos y descargas."""
import hashlib
import os
import re
import threading

import tableauserverclient as TSC
from .core import (CONFIG, logger, state)
from .errors import (classify_tableau_error)
from .tls import tableau_tls_verify
from .logging_setup import remember_secret
from .paths import safe_filename
from time import monotonic

class TableauContentDownloadError(RuntimeError):
    """Error de descarga con metadata suficiente para clasificarlo y auditarlo."""
    def __init__(self, status_code, url, content=b""):
        self.code = status_code
        self.status_code = status_code
        self.url = url
        self.content = content or b""
        super().__init__(f"HTTP {status_code} al descargar contenido desde Tableau.")

SERVER_LABELS = {"source": "Origen (Test)", "dest": "Destino (Producción)"}
# Un PAT rechazado no se vuelve a probar en cada clic: Tableau lo registra como intento fallido.
SIGNIN_COOLDOWN_SECONDS = 30


class TableauSignInError(RuntimeError):
    """El PAT de un servidor fue rechazado. El mensaje es apto para el usuario (sin secretos)."""
    code = 401

    def __init__(self, server_key):
        self.server_key = server_key
        label = SERVER_LABELS.get(server_key, server_key)
        super().__init__(f"Tableau rechazó el PAT de {label}: no es válido, expiró o fue revocado. "
                         "Genera uno nuevo en Tableau y actualízalo en Configuración.")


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
    token = getattr(s, "auth_token", None)
    remember_secret(token)
    # Negociar la versión real UNA sola vez, ya autenticado (antes se hacía 2 veces =
    # 2 round-trips extra por conexión). El piso duro de abajo cubre si esto falla.
    try:
        s.use_server_version()
    except Exception:
        # La sesión sigue siendo válida con la versión mínima configurada.
        logger.debug("No se pudo negociar la versión de Tableau.", exc_info=True)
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
    """Descarga paquetes Tableau y valida tamaño y escritura atómica."""
    if isinstance(server, TableauClient):
        return server.call(lambda raw: _download_content(
            raw, getattr(raw, endpoint.name), item_id, out_dir, default_ext, include_extract))
    url = "{0}/{1}/content".format(endpoint.baseurl, item_id)
    # Tableau incluye el extracto por omisión: hay que pedir "false" explícitamente.
    params = {"includeExtract": "true" if include_extract else "false"}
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
    fname = safe_filename(fname)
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
            # El cierre HTTP no cambia el resultado de la descarga.
            logger.debug("No se pudo cerrar el stream de Tableau.", exc_info=True)
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                logger.warning("No se pudo eliminar la descarga parcial de Tableau.", exc_info=True)

def _download_flow(server, flow_id, out_dir):
    return _download_content(server, server.flows, flow_id, out_dir, ".tflx",
                             include_extract=True)

def source_flows(force=False):
    return state.get_or_load("flows", lambda: tb_call(
        "source", lambda server: list(TSC.Pager(server.flows))), force=force)


def ensure_source_connected():
    return tableau_client("source")


def find_project(server, path):
    ap = list(TSC.Pager(server.projects))
    if "/" in path:
        parts = [p.strip() for p in path.split("/") if p.strip()]
        if not parts:
            raise ValueError("Indica una carpeta de Tableau válida.")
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
    return state.get_or_load("dest_ds_full", lambda: tb_call("dest", lambda server: [
        {"name": d.name, "project": getattr(d, "project_name", "") or "",
         "content_url": getattr(d, "content_url", "") or ""}
        for d in TSC.Pager(server.datasources)]), force=force)


def _dest_users(force=False):
    return _server_users("dest", force)


def source_catalogue(kind, force=False):
    endpoint = {"ds": "datasources", "wb": "workbooks"}[kind]

    def load():
        return tb_call("source", lambda server: sorted(
            [{"id": item.id, "name": item.name, "project_name": getattr(item, "project_name", "")}
             for item in TSC.Pager(getattr(server, endpoint))], key=lambda item: item["name"].lower()))

    return state.get_or_load(f"source_{kind}_items", load, force=force)


def destination_projects(force=False):
    return state.get_or_load("projects", lambda: tb_call("dest", build_project_paths), force=force)


_TB_LOCKS = {key: threading.RLock() for key in ("source", "dest")}
_TB_POOL = {}
_TB_GENERATION = dict.fromkeys(_TB_LOCKS, 0)
_TB_LAST_USED = {}
_SIGNIN_FAILED = {}


def _credentials_fingerprint(values):
    return hashlib.sha256("\x00".join(str(value or "") for value in values).encode("utf-8")).hexdigest()


def _connect(server_key):
    prefix = server_key.upper()
    values = [CONFIG[f"{prefix}_{name}"] for name in ("SERVER", "SITE", "PAT_NAME", "PAT_VALUE")]
    fingerprint = _credentials_fingerprint(values)
    failed = _SIGNIN_FAILED.get(server_key)
    if failed and failed[0] == fingerprint and monotonic() - failed[1] < SIGNIN_COOLDOWN_SECONDS:
        raise TableauSignInError(server_key)
    try:
        server = tb_connect(*values)
    except Exception as exc:
        if classify_tableau_error(exc)["http"] == 401:
            _SIGNIN_FAILED[server_key] = (fingerprint, monotonic())
            raise TableauSignInError(server_key) from exc
        raise
    _SIGNIN_FAILED.pop(server_key, None)
    return server


def _session(server_key):
    with _TB_LOCKS[server_key]:
        if server_key not in _TB_POOL:
            _TB_POOL[server_key] = _connect(server_key)
            _TB_GENERATION[server_key] += 1
        server = _TB_POOL[server_key]
        now = monotonic()
        keepalive = float(CONFIG["TABLEAU_KEEPALIVE_SECONDS"])
        if keepalive > 0 and now - _TB_LAST_USED.get(server_key, now) >= keepalive:
            try:
                options = TSC.RequestOptions(pagesize=1)
                server.projects.get(options)
            except Exception as exc:
                if classify_tableau_error(exc)["kind"] != "AUTH_ERROR":
                    raise
                _tb_reset(server_key, sign_out=False)
                return _session(server_key)
        _TB_LAST_USED[server_key] = now
        return server, _TB_GENERATION[server_key]


def _tb_reset(server_key, *, sign_out=True):
    """Invalida la sesión y los inventarios leídos con ella."""
    with _TB_LOCKS[server_key]:
        server = _TB_POOL.pop(server_key, None)
        _TB_LAST_USED.pop(server_key, None)
        state.clear(keep=("connected",))
        if server_key == "source":
            from .flow_analysis import _FLOW_ANALYSIS_CACHE
            _FLOW_ANALYSIS_CACHE.clear()
        from .permission_cache import _content_perm_invalidate
        _content_perm_invalidate()
        if server is not None and sign_out:
            try:
                add_http_options = getattr(server, "add_http_options", None)
                if add_http_options:
                    add_http_options({"timeout": (3, 5)})
                server.auth.sign_out()
            except Exception:
                # Una sesión expirada normalmente rechaza también el cierre.
                logger.debug("Tableau no confirmó el cierre de la sesión %s.", server_key)


def tb_call(server_key, fn, *, retry=True):
    """Renueva una sola vez la sesión que recibió un 401."""
    server, generation = _session(server_key)
    try:
        return fn(server)
    except Exception as exc:
        if classify_tableau_error(exc)["kind"] != "AUTH_ERROR":
            raise
        with _TB_LOCKS[server_key]:
            if _TB_GENERATION[server_key] == generation and server_key in _TB_POOL:
                logger.warning("Sesión Tableau (%s) expirada. Reconectando.", server_key)
                _tb_reset(server_key, sign_out=False)
            server, _ = _session(server_key)
        if not retry:
            raise
        return fn(server)


class _Endpoint:
    _lazy = {"populate_permissions": "permissions", "populate_groups": "groups",
             "populate_users": "users", "populate_connections": "connections"}

    def __init__(self, client, name):
        self.client = client
        self.name = name

    def call(self, fn, *, retry=True):
        return self.client.call(lambda server: fn(getattr(server, self.name)), retry=retry)

    def get(self, request_options=None):
        return self.call(lambda endpoint: endpoint.get(request_options))

    def __getattr__(self, method):
        def invoke(*args, **kwargs):
            def execute(endpoint):
                result = getattr(endpoint, method)(*args, **kwargs)
                if method in self._lazy:
                    field = self._lazy[method]
                    value = list(getattr(args[0], field) or [])
                    setattr(args[0], f"_{field}", lambda: value)
                return result
            return self.call(execute, retry=method.startswith(("get", "populate")))
        return invoke


class TableauClient:
    """Expone operaciones de TSC sin retener referencias a la sesión autenticada."""
    _endpoints = ("projects", "flows", "datasources", "workbooks", "users", "groups",
                  "schedules", "jobs")

    def __init__(self, server_key):
        self.server_key = server_key
        for name in self._endpoints:
            setattr(self, name, _Endpoint(self, name))

    @property
    def version(self):
        return self.call(lambda server: server.version)

    def call(self, fn, *, retry=True):
        return tb_call(self.server_key, fn, retry=retry)


def tableau_client(server_key):
    return TableauClient(server_key)


def _server_users(server_key, force=False):
    """Usuarios de un servidor (Test/Prod): [{id, name, fullname}] (cacheado).
    Con auto-reconexión si la sesión expiró; nunca cachea un resultado fallido."""
    def load():
        return tb_call(server_key, lambda server: sorted(
            [{"id": user.id, "name": user.name, "fullname": getattr(user, "fullname", "") or ""}
             for user in TSC.Pager(server.users)], key=lambda user: (user["name"] or "").lower()))

    return state.get_or_load("users_" + server_key, load, force=force)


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
            raise_on_status=False, respect_retry_after_header=True, retry_after_max=15,
        )
        ad = HTTPAdapter(pool_connections=size, pool_maxsize=size, max_retries=retry)
        s.session.mount("https://", ad)
        s.session.mount("http://", ad)
    except Exception:
        logger.warning("No se pudo configurar reintentos/pool de sesión", exc_info=True)


def close_tableau_sessions():
    for server_key in _TB_LOCKS:
        _tb_reset(server_key)
