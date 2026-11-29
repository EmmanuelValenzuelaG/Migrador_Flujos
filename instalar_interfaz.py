"""Actualización reversible de interfaz y preferencias personales. No modifica credenciales."""
import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import tempfile
import uuid
import socket
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
ALLOWED = ('static/', 'templates/', 'frontend/')
BACKEND_FILES = frozenset(('migrador/__init__.py', 'migrador/preferences.py', 'flow_app.py', 'scripts/check_preferences.py'))


def safe_relative(value):
    p = PurePosixPath(value)
    if p.is_absolute() or '..' in p.parts or '\\' in value or (not value.startswith(ALLOWED) and value not in BACKEND_FILES):
        raise ValueError('Ruta no permitida en la actualización.')
    return Path(*p.parts)


def atomic_copy(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.pf-ui-', dir=destination.parent)
    os.close(fd)
    try:
        shutil.copyfile(source, temporary)
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def require_stopped(target):
    port_value = os.environ.get('FLOW_PORT', '55480')
    env_path = target / '.env'
    if env_path.is_file():
        for line in env_path.read_text(encoding='utf-8-sig').splitlines():
            key, separator, value = line.strip().partition('=')
            if separator and key.strip() == 'FLOW_PORT':
                port_value = value.strip().strip("\"'")
    try:
        port = int(port_value)
    except ValueError:
        raise ValueError('FLOW_PORT no es un número válido. Revisa .env sin compartir sus credenciales.')
    with socket.socket() as probe:
        probe.settimeout(0.5)
        if probe.connect_ex(('127.0.0.1', port)) == 0:
            raise RuntimeError(f'El puerto {port} está ocupado. Cierra la consola anterior del migrador con Ctrl+C y vuelve a ejecutar la reparación. No se modificó ningún archivo.')


def validate_installation(target):
    executable = target / '.venv' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    if not executable.is_file():
        executable = Path(sys.executable)
    result = subprocess.run([str(executable), str(target / 'scripts/check_preferences.py')], cwd=target,
                            capture_output=True, text=True, timeout=30)
    try:
        report = json.loads(result.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        report = {}
    if result.returncode or not report.get('ok'):
        raise RuntimeError('La verificación de las rutas de preferencias falló. Se restaurará la versión anterior; revisa que la carpeta elegida sea la instalación correcta.')
    return report


def install(target, package=ROOT):
    target = Path(target).expanduser().resolve()
    package = Path(package).resolve()
    if not (target / 'flow_app.py').is_file():
        raise ValueError('Selecciona la carpeta que contiene flow_app.py.')
    require_stopped(target)
    manifest = json.loads((package / 'archivos.json').read_text(encoding='utf-8'))
    if not isinstance(manifest, dict) or not manifest:
        raise ValueError('Manifest de actualización inválido.')
    for name, digest in manifest.items():
        rel = safe_relative(name)
        destination = target / rel
        if not destination.resolve().is_relative_to(target):
            raise ValueError('La ruta destino sale de la instalación.')
        if not (package / 'actualizacion' / rel).resolve().is_relative_to(package / 'actualizacion'):
            raise ValueError('La ruta de origen sale de la actualización.')
        if hashlib.sha256((package / 'actualizacion' / rel).read_bytes()).hexdigest() != digest:
            raise ValueError('Archivo de actualización incompleto o alterado: ' + name)
    backup = target / 'respaldos_interfaz' / (datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:6])
    backup.mkdir(parents=True)
    previous = []
    for name in manifest:
        rel = safe_relative(name)
        if (target / rel).is_file():
            atomic_copy(target / rel, backup / 'archivos' / rel)
            previous.append(name)
    (backup / 'respaldo.json').write_text(json.dumps(previous, ensure_ascii=False, indent=2), encoding='utf-8')
    # Recursos primero; el manifest y las plantillas que los referencian al final.
    ordered = sorted(manifest, key=lambda n: (n.startswith('templates/'), n.endswith('.vite/manifest.json'), n))
    try:
        for name in ordered:
            rel = safe_relative(name)
            atomic_copy(package / 'actualizacion' / rel, target / rel)
        report = validate_installation(target)
        (backup / 'verificacion_rutas.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    except Exception:
        for name in previous:
            rel = safe_relative(name)
            atomic_copy(backup / 'archivos' / rel, target / rel)
        raise
    return backup, len(manifest)


def restore(target, backup):
    target = Path(target).resolve()
    backup = Path(backup).resolve()
    names = json.loads((backup / 'respaldo.json').read_text(encoding='utf-8'))
    for name in names:
        rel = safe_relative(name)
        if not (target / rel).resolve().is_relative_to(target) or not (backup / 'archivos' / rel).resolve().is_relative_to(backup / 'archivos'):
            raise ValueError('Ruta de restauración no permitida.')
        if not (backup / 'archivos' / rel).is_file():
            raise ValueError('El respaldo está incompleto.')
    for name in names:
        rel = safe_relative(name)
        atomic_copy(backup / 'archivos' / rel, target / rel)
    return len(names)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', help='Carpeta del migrador, donde está flow_app.py')
    parser.add_argument('--restaurar', type=Path, help='Carpeta de respaldo creada por este instalador')
    args = parser.parse_args()
    try:
        if args.restaurar:
            count = restore(args.target, args.restaurar)
            print(f'Interfaz anterior restaurada: {count} archivos. Reinicia la aplicación.')
        else:
            backup, count = install(args.target)
            print(f'Reparación de temas instalada y rutas GET/POST verificadas: {count} archivos.')
            print(f'Respaldo de la interfaz anterior: {backup}')
            print('Inicia la aplicación como siempre y actualiza el navegador con Ctrl+F5.')
    except Exception as exc:
        print('No se pudo completar la actualización: ' + str(exc))
        raise SystemExit(1)
