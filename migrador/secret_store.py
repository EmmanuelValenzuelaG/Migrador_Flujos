"""Almacén seguro del usuario del sistema operativo."""
import platform

SERVICE = "Migrador de Flujos"


class SecretStore:
    def __init__(self, backend, service=SERVICE):
        self.backend = backend
        self.service = service

    def get(self, name):
        return self.backend.get_password(self.service, name)

    def set(self, name, value):
        self.backend.set_password(self.service, name, value)

    def delete(self, name):
        if self.get(name) is not None:
            self.backend.delete_password(self.service, name)


def system_secret_store():
    """Abre únicamente los backends del sistema compatibles."""
    try:
        match platform.system():
            case "Darwin":
                from keyring.backends.macOS import Keyring
                backend = Keyring()
            case "Windows":
                from keyring.backends.Windows import WinVaultKeyring
                backend = WinVaultKeyring()
            case _:
                return None
        store = SecretStore(backend)
        store.get("SOURCE_PAT_VALUE")
        return store
    except Exception:
        return None


def _blob_manifest(store, name):
    import json

    raw = store.get(name)
    return json.loads(raw) if raw else None


def get_blob(store, name):
    manifest = _blob_manifest(store, name)
    if manifest is None:
        return None
    version, count = manifest
    chunks = [store.get(f"{name}.{version}.{index}") for index in range(count)]
    if any(chunk is None for chunk in chunks):
        raise ValueError("Almacén seguro incompleto.")
    return "".join(chunks)


def _delete_chunks(store, name, manifest):
    if manifest:
        version, count = manifest
        for index in range(count):
            store.delete(f"{name}.{version}.{index}")


def set_blob(store, name, text):
    """Publica la caché por fragmentos para respetar el límite de WinVault."""
    import json
    from uuid import uuid4

    current = _blob_manifest(store, name)
    version = uuid4().hex
    chunks = [text[pos:pos + 1000] for pos in range(0, len(text), 1000)]
    manifest = (version, len(chunks))
    try:
        for index, chunk in enumerate(chunks):
            store.set(f"{name}.{version}.{index}", chunk)
        store.set(name, json.dumps(manifest))
    except Exception:
        _delete_chunks(store, name, manifest)
        raise
    _delete_chunks(store, name, current)


def delete_blob(store, name):
    current = _blob_manifest(store, name)
    store.delete(name)
    _delete_chunks(store, name, current)
