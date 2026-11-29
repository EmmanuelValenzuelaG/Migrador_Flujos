#!/usr/bin/env python3
"""Servidor local productivo; configurar FLOW_PORT y FLOW_OPEN_BROWSER si procede."""
import os
import sys
import threading
import webbrowser

if sys.version_info < (3, 11):
    raise SystemExit("Se requiere Python 3.11 o superior con OpenSSL.")
from migrador import app
from migrador.core import __version__
from waitress import serve

if __name__ == "__main__":
    port = int(os.environ.get("FLOW_PORT", "55480"))
    if not 1 <= port <= 65535:
        raise SystemExit("FLOW_PORT fuera de rango.")
    url = f"http://127.0.0.1:{port}"
    print(f"FlowMigrator v{__version__} — {url}")
    if os.environ.get("FLOW_OPEN_BROWSER", "1") == "1":
        timer = threading.Timer(1.5, lambda: webbrowser.open(url))
        timer.daemon = True
        timer.start()
    serve(app, host="127.0.0.1", port=port, threads=16, channel_timeout=900)
