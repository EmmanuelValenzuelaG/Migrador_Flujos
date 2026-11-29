"""Cachés compartidas de permisos y su invalidación."""
from .cache import SharedState

_CONTENT_PERM_CACHE = SharedState(ttl=600)
_GMEMBERS_CACHE = SharedState(ttl=600)
_SCAN_FAILURES = SharedState(ttl=600)
_SCAN_CACHE = SharedState(ttl=600)


def _content_perm_invalidate(server_key=None):
    for cache in (_CONTENT_PERM_CACHE, _GMEMBERS_CACHE, _SCAN_CACHE, _SCAN_FAILURES):
        if server_key is None:
            cache.clear()
        else:
            for key in cache:
                if key[0] == server_key:
                    cache.pop(key, None)
