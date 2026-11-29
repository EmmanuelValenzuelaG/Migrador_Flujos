"""Comprueba registro y protección de las rutas, sin conectar a Oracle/Tableau."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

def check():
    import migrador
    from migrador import app
    from migrador import preferences  # Registro explícito, idempotente.
    if Path(migrador.__file__).resolve().parent != ROOT / 'migrador':
        raise RuntimeError('Se está cargando otro paquete migrador fuera de esta instalación.')
    methods = set()
    for rule in app.url_map.iter_rules():
        if rule.rule == '/api/preferences':
            methods.update(rule.methods)
    if not {'GET', 'POST'} <= methods:
        raise RuntimeError('No están registradas las rutas GET/POST de preferencias.')
    client = app.test_client()
    statuses = [client.get('/api/preferences').status_code,
                client.post('/api/preferences', json={'theme': 'dark'}).status_code]
    if statuses != [401, 401]:
        raise RuntimeError('La ruta de preferencias no responde con la protección esperada.')
    return {'ok': True, 'preferences_registered': True, 'get_without_session': statuses[0],
            'post_without_session': statuses[1], 'network_attempted': False}

if __name__ == '__main__':
    try:
        print(json.dumps(check(), ensure_ascii=False))
    except Exception as exc:
        print(json.dumps({'ok': False, 'error': str(exc), 'network_attempted': False}, ensure_ascii=False))
        raise SystemExit(1)
