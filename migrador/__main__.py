"""Punto de entrada del Migrador de Flujos."""
import argparse
from contextlib import ExitStack
import os
import sys
import webbrowser
from pathlib import Path


STARTUP_WAIT = 15


def _acquire_instance(stack, root):
    """Toma el bloqueo; si una ejecución anterior quedó colgada sin responder, la cierra."""
    from .desktop import responds
    from .instance import InstanceRunning, instance_lock, terminate

    try:
        return stack.enter_context(instance_lock(root, wait=STARTUP_WAIT))
    except InstanceRunning as exc:
        if not exc.pid or exc.pid == os.getpid():
            raise
        if exc.port and responds(f"http://127.0.0.1:{exc.port}"):
            raise
        if not terminate(exc.pid):
            raise
        stack.callback(_log_stale, exc.pid)
        return stack.enter_context(instance_lock(root, wait=10))


def _log_stale(pid):
    from .logging_setup import logger
    logger.warning("Se cerró una ejecución anterior (proceso %s) que había quedado abierta sin responder.", pid)


def _configured_port(value, browser):
    from .logging_setup import logger
    try:
        port = int(value) if str(value or "").strip() else (55480 if browser else 0)
    except ValueError:
        logger.warning("FLOW_PORT no es un número; se usa un puerto libre.")
        return 0
    if not 0 <= port <= 65535:
        logger.warning("FLOW_PORT fuera de rango; se usa un puerto libre.")
        return 0
    return port


def main(argv=None):
    parser = argparse.ArgumentParser(description="Migrador de Flujos Tableau")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--browser", action="store_true", help="Abre la interfaz en el navegador.")
    modes.add_argument("--smoke-test", action="store_true", help="Ejecuta migraciones simuladas sin red.")
    parser.add_argument("--port", type=int, help="Puerto local (0 elige uno libre).")
    parser.add_argument("--importar", metavar="CARPETA",
                        help="Carpeta de una instalación 5.1.1 de la que importar .env y data/ (sólo la primera vez).")
    args = parser.parse_args(argv)
    if args.smoke_test:
        from .smoke_test import run
        return run()

    from .desktop import StartupError, local_server, run_desktop, show_message
    from .instance import InstanceRunning
    from .logging_setup import logger
    from .paths import exe_dir, user_root
    from .runtime import prepare_runtime

    root = user_root()
    try:
        with ExitStack() as stack:
            publish_port = _acquire_instance(stack, root)
            app, config = prepare_runtime(root, Path(args.importar).expanduser() if args.importar else exe_dir(),
                                          explicit_import=bool(args.importar))
            port = args.port
            if port is None:
                port = _configured_port(config.get("FLOW_PORT"), args.browser)
            if not 0 <= port <= 65535:
                raise StartupError("El puerto indicado con --port está fuera de rango (0 a 65535).")
            if args.browser:
                with local_server(app, port) as (url, exited):
                    publish_port(int(url.rsplit(":", 1)[1]), "browser")
                    print(f"Migrador de Flujos disponible en {url}", flush=True)
                    if config.get("FLOW_OPEN_BROWSER", "1") == "1":
                        webbrowser.open(url)
                    exited.wait()
                return 1
            run_desktop(app, root, port, publish_port)
    except InstanceRunning as exc:
        if exc.mode == "browser" and exc.port:
            # La app ya corre en el navegador (modo de respaldo): se vuelve a abrir la pestaña.
            webbrowser.open(f"http://127.0.0.1:{exc.port}")
            return 0
        message = str(exc)
        print(message + (f" (127.0.0.1:{exc.port})" if exc.port else ""), file=sys.stderr)
        if not args.browser:
            show_message(message)
        return 1
    except KeyboardInterrupt:
        return 0
    except Exception as exc:
        if isinstance(exc, StartupError):
            message = str(exc)
        else:
            message = ("No se pudo iniciar el Migrador de Flujos. El detalle quedó en la bitácora: "
                       f"{root / 'logs' / 'flow_app.log'}")
        logger.exception("Falló el arranque.")
        print(message, file=sys.stderr)
        if not args.browser:
            show_message(message)
        return 1
    return 0


def _exit(code):
    """Termina el proceso aunque quede algún hilo de red colgado (evita procesos sin ventana)."""
    import logging
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None:
                stream.flush()
        except (OSError, ValueError):
            pass
    logging.shutdown()
    os._exit(code)


if __name__ == "__main__":
    _exit(main() or 0)
