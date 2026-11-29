"""Estado compartido con lecturas atómicas y caducidad de entradas."""
from collections.abc import MutableMapping
from threading import RLock
from time import monotonic


class SharedState(MutableMapping):
    def __init__(self, initial=None, ttl=None):
        self._lock = RLock()
        self._entries = {}
        self._ttl = ttl
        self._generation = 0
        self.update(initial or {})

    def __getitem__(self, key):
        with self._lock:
            value, expires = self._entries[key]
            if expires is not None and monotonic() >= expires:
                del self._entries[key]
                raise KeyError(key)
            return value

    def __setitem__(self, key, value):
        with self._lock:
            ttl = self._ttl.get(key) if isinstance(self._ttl, dict) else self._ttl
            self._entries[key] = (value, None if ttl is None else monotonic() + ttl)

    def __delitem__(self, key):
        with self._lock:
            del self._entries[key]
            self._generation += 1

    def __iter__(self):
        with self._lock:
            return iter([key for key in self._entries.copy() if key in self])

    def __len__(self):
        return sum(1 for _ in self)

    def get(self, key, default=None):
        with self._lock:
            return super().get(key, default)

    def pop(self, key, *default):
        with self._lock:
            return super().pop(key, *default)

    def update(self, *args, **kwargs):
        with self._lock:
            super().update(*args, **kwargs)

    def clear(self, *, keep=()):
        with self._lock:
            self._entries = {key: self._entries[key] for key in keep if key in self._entries}
            self._generation += 1

    def invalidate(self, key):
        with self._lock:
            self._entries.pop(key, None)
            self._generation += 1

    def get_or_load(self, key, loader, *, force=False):
        with self._lock:
            cached = self.get(key)
            if not force and cached is not None:
                return cached
            if force:
                self.invalidate(key)
            generation = self._generation
        value = loader()
        with self._lock:
            if self._generation == generation:
                self[key] = value
        return value
