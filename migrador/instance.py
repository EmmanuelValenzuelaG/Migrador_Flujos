"""Bloqueo exclusivo entre procesos durante toda la ejecución."""
from contextlib import contextmanager
import errno
import json
import os
from pathlib import Path
import signal
from time import monotonic, sleep


class InstanceRunning(RuntimeError):
    def __init__(self, port, pid=None, mode=None):
        super().__init__("El Migrador de Flujos ya está abierto. Búscalo en la barra de tareas.")
        self.port = port
        self.pid = pid
        self.mode = mode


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


def terminate(pid):
    """Cierra un proceso anterior del Migrador que quedó sin responder."""
    try:
        os.kill(int(pid), signal.SIGTERM)
        return True
    except (OSError, ValueError, TypeError):
        return False


def _owner(handle):
    try:
        handle.seek(1)
        data = json.loads(handle.read())
        return data.get("port"), data.get("pid"), data.get("mode")
    except (OSError, ValueError, AttributeError):
        return None, None, None


@contextmanager
def instance_lock(directory, wait=0):
    """Bloqueo exclusivo; con wait espera hasta esos segundos a que se libere (p. ej. al reabrir)."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "migrador.lock").open("a+b") as handle:
        deadline = monotonic() + wait
        while True:
            try:
                _lock(handle)
                break
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                if monotonic() >= deadline:
                    raise InstanceRunning(*_owner(handle)) from None
                sleep(0.25)

        def publish(port, mode=None):
            handle.seek(0)
            handle.truncate()
            handle.write(b" " + json.dumps({"pid": os.getpid(), "port": port, "mode": mode}).encode())
            handle.flush()

        try:
            publish(None)
            yield publish
        finally:
            _unlock(handle)
