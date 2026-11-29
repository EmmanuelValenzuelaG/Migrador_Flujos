#!/usr/bin/env python3
"""Revisión local sin abrir conexiones a Oracle, Tableau o Microsoft."""
import argparse
import importlib.metadata
import json
import os
from pathlib import Path
import ssl
import sys
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument('--config', action='store_true', help='Exigir configuración productiva; no comprueba conectividad.')
parser.add_argument('--env', type=Path, help='Ruta de configuración alternativa.')
args = parser.parse_args()
checks = []
def check(name, ok, detail=''):
    checks.append({'check': name, 'ok': bool(ok), 'detail': detail})
check('Python compatible', sys.version_info[:2] >= (3, 12), sys.version.split()[0])
check('OpenSSL habilitado', ssl.OPENSSL_VERSION.startswith('OpenSSL'), ssl.OPENSSL_VERSION)
try:
    from packaging.requirements import Requirement
    for line in (ROOT / 'requirements.lock').read_text().splitlines():
        if not line or line.startswith('#'): continue
        req = Requirement(line)
        if req.marker and not req.marker.evaluate(): continue
        try:
            actual = importlib.metadata.version(req.name)
            check('Dependencia ' + req.name, actual in req.specifier, actual)
        except importlib.metadata.PackageNotFoundError:
            check('Dependencia ' + req.name, False, 'No instalada')
except ImportError:
    check('Dependencias instaladas', False, 'Ejecuta pip install -r requirements.lock')
try:
    manifest = json.loads((ROOT / 'static/vue/.vite/manifest.json').read_text())['index.html']
    for name in [manifest['file'], *manifest.get('css', [])]:
        check('Recurso compilado ' + name, (ROOT / 'static/vue' / name).is_file())
except Exception:
    check('Manifest Vue', False, 'Falta el build')
for name in ('templates/login.html', 'templates/vue.html', 'static/pf-icon.svg'):
    check('Archivo ' + name, (ROOT / name).is_file())
if args.config:
    sys.path.insert(0, str(ROOT))
    from migrador.config import RuntimeConfig
    from migrador.paths import user_root
    from migrador.secret_store import system_secret_store
    path = args.env or user_root() / '.env'
    values = RuntimeConfig(path, system_secret_store()).refresh()
    check('Archivo de configuración', path.is_file(), 'Se omiten sus valores por seguridad.')
    for key in ('SOURCE_SERVER', 'SOURCE_PAT_NAME', 'SOURCE_PAT_VALUE', 'DEST_SERVER', 'DEST_PAT_NAME', 'DEST_PAT_VALUE'):
        check('Configurada ' + key, bool(values.get(key)))
    for key in ('SOURCE_SERVER', 'DEST_SERVER'):
        url = urlparse(values.get(key) or '')
        check('URL HTTPS ' + key, url.scheme == 'https' and bool(url.hostname) and not url.username and not url.password)
    source=(values.get('SOURCE_SERVER','').rstrip('/').casefold(),values.get('SOURCE_SITE','').casefold())
    dest=(values.get('DEST_SERVER','').rstrip('/').casefold(),values.get('DEST_SITE','').casefold())
    check('Origen y destino diferentes', source != dest)
    for name, aliases in [('Oracle usuario', ('ORA_USER','ORACLE_USER')),('Oracle clave',('ORA_PASSWORD','ORACLE_PASSWORD')),('Oracle DSN',('ORA_TNS_ALIAS','ORACLE_DSN'))]:
        check(name, any(values.get(k) for k in aliases))
    ca = values.get('TABLEAU_CA_BUNDLE')
    if ca: check('CA corporativa existe', Path(ca).is_file())
    roles = [values.get(key, default) for key, default in [('ROLE_ADMIN','224'),('ROLE_MIGRACION','225'),('ROLE_FUENTES','226'),('ROLE_LIBROS','227')]]
    check('Roles válidos y distintos', all(str(x).isdigit() and int(x)>0 for x in roles) and len(set(roles)) == 4)
result={'ok': all(x['ok'] for x in checks), 'mode':'configuration' if args.config else 'bundle', 'network_attempted':False, 'checks':checks}
print(json.dumps(result, ensure_ascii=False, indent=2))
sys.exit(0 if result['ok'] else 1)
