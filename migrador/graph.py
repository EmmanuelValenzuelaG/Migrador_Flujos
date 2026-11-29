"""Acceso a OneDrive mediante Microsoft Graph y MSAL."""
from hashlib import sha256
import json
from threading import RLock, Thread
from urllib.parse import urlparse

import msal
import requests as http_requests

from .cache import SharedState
from .core import CONFIG, logger
from .logging_setup import remember_secret
from .secret_store import delete_blob, get_blob, set_blob

GRAPH_BASE = "https://graph.microsoft.com/v1.0"
GRAPH_SCOPES = ["Files.Read.All", "Sites.Read.All"]
graph_state = SharedState({"error": None})
GRAPH_LOCK = RLock()
_cache = msal.SerializableTokenCache()
_store = None


def _cache_name():
    namespace = ":".join((CONFIG["GRAPH_TENANT_ID"], CONFIG["GRAPH_CLIENT_ID"]))
    return "graph-cache-" + sha256(namespace.encode()).hexdigest()[:24]


def _remember_cache(serialized):
    for collection in json.loads(serialized).values():
        for item in collection.values():
            remember_secret(item.get("secret"))


def configure_graph_cache(store):
    global _store
    with GRAPH_LOCK:
        stop_graph()
        _store = store
        if store is not None:
            try:
                if serialized := get_blob(store, _cache_name()):
                    _remember_cache(serialized)
                    _cache.deserialize(serialized)
            except Exception:
                logger.warning("No se pudo recuperar la sesión de OneDrive del almacén seguro.")


def _save_cache():
    if not _cache.has_state_changed:
        return
    serialized = _cache.serialize()
    _remember_cache(serialized)
    if _store is not None:
        try:
            set_blob(_store, _cache_name(), serialized)
        except Exception:
            logger.warning("No se pudo persistir la sesión de OneDrive en el almacén seguro.")


def _graph_app():
    cid = CONFIG["GRAPH_CLIENT_ID"]
    if not cid:
        raise ValueError("Configura GRAPH_CLIENT_ID para usar OneDrive.")
    tenant = CONFIG["GRAPH_TENANT_ID"] or "organizations"
    authority = f"https://login.microsoftonline.com/{tenant}"
    client = msal.PublicClientApplication(cid, authority=authority, token_cache=_cache,
                                         timeout=(15, 60))
    return client, _cache


def _remember_tokens(result):
    for key in ("access_token", "refresh_token", "id_token"):
        remember_secret(result.get(key))


def _graph_token_silent():
    """Devuelve el token y la cuenta de la sesión en memoria."""
    with GRAPH_LOCK:
        client, _ = _graph_app()
        accounts = client.get_accounts()
        if accounts:
            result = client.acquire_token_silent(GRAPH_SCOPES, account=accounts[0]) or {}
            _remember_tokens(result)
            _save_cache()
            if "access_token" in result:
                return result["access_token"], accounts[0].get("username", "")
    return None, None


def _finish_device_login(client, flow):
    try:
        result = client.acquire_token_by_device_flow(flow)
        _remember_tokens(result)
        with GRAPH_LOCK:
            if graph_state.get("flow") is not flow:
                return
            _save_cache()
            if "access_token" in result:
                logger.info("Graph: sesión iniciada correctamente.")
            else:
                graph_state["error"] = "No se completó la autorización de OneDrive."
                logger.warning("Graph rechazó o agotó el plazo de autorización.")
    except Exception:
        logger.exception("Falló la autorización de OneDrive.")
        with GRAPH_LOCK:
            if graph_state.get("flow") is flow:
                graph_state["error"] = "No se pudo iniciar sesión en OneDrive. Revisa la bitácora."


def start_device_login(client, flow):
    with GRAPH_LOCK:
        graph_state["error"] = None
        worker = Thread(target=_finish_device_login, args=(client, flow), daemon=True)
        graph_state.update(thread=worker, flow=flow)
        try:
            worker.start()
        except Exception:
            graph_state.update(thread=None, flow=None, error="No se pudo iniciar la autorización.")
            raise


def stop_graph():
    global _cache
    with GRAPH_LOCK:
        flow = graph_state.get("flow")
        if flow is not None:
            flow["expires_at"] = 0
        _cache = msal.SerializableTokenCache()
        graph_state.update(thread=None, flow=None, error=None)


def graph_logout():
    with GRAPH_LOCK:
        stop_graph()
        if _store is not None:
            delete_blob(_store, _cache_name())


def _graph_get(path, token, params=None):
    url = path if path.startswith("http") else GRAPH_BASE + path
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.netloc.lower() != "graph.microsoft.com":
        raise ValueError("Destino Graph no permitido.")
    remember_secret(token)
    response = http_requests.get(url, headers={"Authorization": "Bearer " + token},
                                 params=params, timeout=(15, 60), allow_redirects=False)
    response.raise_for_status()
    return response.json()


def _graph_item_dict(item):
    parent = item.get("parentReference") or {}
    return {
        "id": item.get("id"),
        "name": item.get("name"),
        "is_folder": "folder" in item,
        "size": item.get("size", 0),
        "web_url": item.get("webUrl", ""),
        "drive_id": parent.get("driveId", ""),
        "path": parent.get("path", ""),
        "child_count": (item.get("folder") or {}).get("childCount", 0),
    }
