#!/usr/bin/env python3
"""Arranque comprobado: registra preferencias y enlaza el puerto antes de abrir navegador."""
import os
import sys
import threading
import webbrowser

if sys.version_info < (3, 11):
    raise SystemExit('Se requiere Python 3.11 o superior con OpenSSL.')
from migrador import app
try:
    from migrador import preferences  # También registra la ruta si __init__.py era anterior.
except ImportError as exc:
    raise SystemExit('Actualización de temas incompleta: falta migrador/preferences.py. Ejecuta Reparar_Temas_PF.bat.') from exc
from migrador.core import __version__
from waitress import create_server


def main():
    try:
        port = int(os.environ.get('FLOW_PORT', '55480'))
    except ValueError:
        raise SystemExit('FLOW_PORT debe ser un número entero.')
    if not 1 <= port <= 65535:
        raise SystemExit('FLOW_PORT fuera de rango.')
    if not any(rule.rule == '/api/preferences' and {'GET', 'POST'} <= rule.methods for rule in app.url_map.iter_rules()):
        raise SystemExit('La ruta de preferencias no está registrada. Ejecuta Reparar_Temas_PF.bat.')
    try:
        # El puerto se enlaza ANTES de abrir el navegador. Una instancia anterior
        # ya no puede confundirse con un arranque nuevo que falló al enlazar.
        server = create_server(app, host='127.0.0.1', port=port, threads=16, channel_timeout=900)
    except OSError as exc:
        raise SystemExit(f'No se pudo abrir el puerto {port}. Cierra la instancia anterior del migrador y vuelve a iniciar. No se abrió el navegador.') from exc
    url = f'http://127.0.0.1:{port}'
    print(f'FlowMigrator v{__version__} — {url}', flush=True)
    print('Temas por usuario: rutas GET/POST activas.', flush=True)
    if os.environ.get('FLOW_OPEN_BROWSER', '1') == '1':
        timer = threading.Timer(1.5, lambda: webbrowser.open(url))
        timer.daemon = True
        timer.start()
    try:
        server.run()
    except KeyboardInterrupt:
        pass
    finally:
        server.close()

if __name__ == '__main__':
    main()
