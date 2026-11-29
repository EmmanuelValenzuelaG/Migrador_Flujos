"""Respaldo local de contenido, descripción y permisos antes de reemplazar."""
import json
import hashlib
import os
import tempfile
from datetime import datetime, timezone
from .core import data_dir
from .tableau import _download_content

def backup_content(server, endpoint, snapshot, kind):
    if not snapshot.get('item_id'):
        return None
    root = os.path.join(data_dir(), 'backups')
    os.makedirs(root, mode=0o700, exist_ok=True)
    folder = tempfile.mkdtemp(prefix=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ-'), dir=root)
    os.chmod(folder, 0o700)
    ext = {'flow': '.tflx', 'ds': '.tdsx', 'wb': '.twbx'}[kind]
    path = _download_content(server, endpoint, snapshot['item_id'], folder, ext)
    os.chmod(path, 0o600)
    digest = hashlib.sha256()
    with open(path, 'rb') as content:
        for chunk in iter(lambda: content.read(1024 * 1024), b''):
            digest.update(chunk)
    rules = [{'grantee_id': r.grantee.id, 'grantee_type': getattr(r.grantee, 'tag_name', type(r.grantee).__name__),
              'capabilities': dict(r.capabilities)} for r in snapshot.get('rules', [])]
    with open(os.path.join(folder, 'metadata.json'), 'w', encoding='utf-8') as handle:
        json.dump({'kind': kind, 'item_id': snapshot['item_id'], 'description': snapshot['description'],
                   'rules': rules, 'content_file': os.path.basename(path), 'sha256': digest.hexdigest(),
                   'name': snapshot.get('name'), 'project_id': snapshot.get('project_id')}, handle, ensure_ascii=False, indent=2)
    os.chmod(os.path.join(folder, 'metadata.json'), 0o600)
    return folder
