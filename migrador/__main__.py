"""Punto de entrada del Migrador de Flujos."""
import argparse
import sys
import webbrowser
from pathlib import Path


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

    from .desktop import local_server, run_desktop, show_message
    from .instance import InstanceRunning, instance_lock
    from .logging_setup import logger
    from .paths import exe_dir, user_root
    from .runtime import prepare_runtime

    root = user_root()
    try:
        with instance_lock(root) as publish_port:
            app, config = prepare_runtime(root, Path(args.importar).expanduser() if args.importar else exe_dir(),
                                          explicit_import=bool(args.importar))
            port = args.port
            if port is None:
                port = int(config.get("FLOW_PORT") or (55480 if args.browser else 0))
            if not 0 <= port <= 65535:
                raise ValueError("Puerto fuera de rango.")
            if args.browser:
                with local_server(app, port) as (url, exited):
                    publish_port(int(url.rsplit(":", 1)[1]))
                    print(f"Migrador de Flujos disponible en {url}", flush=True)
                    if config.get("FLOW_OPEN_BROWSER", "1") == "1":
                        webbrowser.open(url)
                    exited.wait()
                return 1
            run_desktop(app, root, port, publish_port)
    except InstanceRunning as exc:
        message = str(exc)
        if exc.port:
            message += f" La instancia escucha en 127.0.0.1:{exc.port}."
        print(message, file=sys.stderr)
        if not args.browser:
            show_message(message)
        return 1
    except KeyboardInterrupt:
        return 0
    except Exception:
        message = "No se pudo iniciar el Migrador de Flujos. Revisa el puerto, la configuración y la bitácora."
        logger.exception("Falló el arranque.")
        print(message, file=sys.stderr)
        if not args.browser:
            show_message(message)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
