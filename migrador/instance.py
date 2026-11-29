"""Bloqueo exclusivo entre procesos durante toda la ejecución."""
from contextlib import contextmanager
import errno
import json
import os
from pathlib import Path


class InstanceRunning(RuntimeError):
    def __init__(self, port):
        super().__init__("El Migrador de Flujos ya está abierto.")
        self.port = port


def _lock(handle):
    if os.name == "nt":
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(handle):
    if os.name == "nt":
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle, fcntl.LOCK_UN)


@contextmanager
def instance_lock(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "migrador.lock").open("a+b") as handle:
        try:
            _lock(handle)
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise
            try:
                handle.seek(1)
                port = json.loads(handle.read()).get("port")
            except (OSError, ValueError, AttributeError):
                port = None
            raise InstanceRunning(port) from None

        def publish(port):
            handle.seek(0)
            handle.truncate()
            handle.write(b" " + json.dumps({"pid": os.getpid(), "port": port}).encode())
            handle.flush()

        try:
            publish(None)
            yield publish
        finally:
            _unlock(handle)
