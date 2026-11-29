"""Módulo graph del Migrador de Flujos (generado desde flow_app.py)."""
import os, re, sys, json, copy, shutil, tempfile, zipfile, socket
import webbrowser, threading, logging
import xml.etree.ElementTree as ET
from defusedxml.ElementTree import fromstring as safe_fromstring, parse as safe_parse
from datetime import datetime
from logging.handlers import RotatingFileHandler
try:
    from dotenv import load_dotenv
except Exception:
    pass
try:
    from flask import Flask, render_template, jsonify, request, session, redirect
except Exception:
    pass
try:
    import tableauserverclient as TSC
except Exception:
    pass
try:
    import requests as http_requests
except Exception:
    pass
try:
    import msal  # Microsoft Authentication Library (OneDrive/SharePoint vía Graph)
except ImportError:
    msal = None
import secrets, functools
import oracledb, bcrypt
from .core import (CONFIG, data_path, logger)

GRAPH_BASE = "https://graph.microsoft.com/v1.0"

GRAPH_SCOPES = ["Files.Read.All", "Sites.Read.All"]   # permisos delegados

graph_state = {"flow": None, "thread": None, "error": None}

def _graph_cache_path():
    return data_path("graph_token_cache.bin")

def _graph_app():
    """Crea el cliente público MSAL con la caché de token persistente."""
    if msal is None:
        raise ImportError("Falta la librería 'msal'.  pip install msal")
    cid = CONFIG["GRAPH_CLIENT_ID"]
    if not cid:
        raise ValueError("Falta GRAPH_CLIENT_ID en el .env "
                         "(registra una App en Azure AD, tipo public client).")
    cache = msal.SerializableTokenCache()
    p = _graph_cache_path()
    if os.path.isfile(p):
        try:
            with open(p, "r", encoding="utf-8") as fh:
                cache.deserialize(fh.read())
        except Exception:
            pass
    tenant = CONFIG["GRAPH_TENANT_ID"] or "organizations"
    authority = f"https://login.microsoftonline.com/{tenant}"
    app_msal = msal.PublicClientApplication(cid, authority=authority, token_cache=cache)
    return app_msal, cache

def _graph_save_cache(cache):
    if cache and cache.has_state_changed:
        try:
            with open(_graph_cache_path(), "w", encoding="utf-8") as fh:
                fh.write(cache.serialize())
        except Exception:
            logger.warning("No se pudo guardar la caché de token Graph.")

def _graph_token_silent():
    """Devuelve (access_token, username) desde la caché, o (None, None)."""
    app_msal, cache = _graph_app()
    accounts = app_msal.get_accounts()
    if accounts:
        res = app_msal.acquire_token_silent(GRAPH_SCOPES, account=accounts[0])
        _graph_save_cache(cache)
        if res and "access_token" in res:
            return res["access_token"], accounts[0].get("username", "")
    return None, None

def _graph_get(path, token, params=None):
    url = path if path.startswith("http") else (GRAPH_BASE + path)
    from urllib.parse import urlparse
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "graph.microsoft.com":
        raise ValueError("Destino Graph no permitido.")
    r = http_requests.get(url, headers={"Authorization": "Bearer " + token}, params=params, timeout=(15, 60), allow_redirects=False)
    if r.status_code >= 400:
        raise Exception(f"Graph {r.status_code}: {r.text[:300]}")
    return r.json()

def _graph_item_dict(it):
    pr = it.get("parentReference", {}) or {}
    return {
        "id": it.get("id"),
        "name": it.get("name"),
        "is_folder": "folder" in it,
        "size": it.get("size", 0),
        "web_url": it.get("webUrl", ""),
        "drive_id": pr.get("driveId", ""),
        "path": pr.get("path", ""),           # ej: /drive/root:/carpeta...
        "child_count": (it.get("folder") or {}).get("childCount", 0),
    }

