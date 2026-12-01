"""Servidor local y ventana nativa del Migrador de Flujos."""
from contextlib import contextmanager
import os
from pathlib import Path
import platform
import shutil
import socket
import subprocess
from threading import Event, Thread
from time import monotonic
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

from waitress import create_server
from waitress.wasyncore import close_all

from .auth import close_oracle_pool
from .graph import stop_graph
from .logging_setup import logger
from .paths import APP_NAME, safe_filename
from .tableau import close_tableau_sessions


class StartupError(RuntimeError):
    """Falla de arranque con un mensaje que se puede mostrar tal cual."""


SHUTDOWN_TIMEOUT = 10
READY_TIMEOUT = 30


class NativeBridge:
    def __init__(self, root, file_dialog, importer=None):
        self._root = Path(root)
        self._file_dialog = file_dialog
        self._importer = importer
        self._window = None

    def import_previous(self):
        """Pantalla de ingreso: elige la carpeta de la 5.1.1 e importa su configuración."""
        if self._importer is None:
            return {"ok": False, "error": "La importación no está disponible en esta ventana."}
        result = self._window.create_file_dialog(self._file_dialog.FOLDER)
        if not result:
            return {"ok": False, "cancelled": True}
        try:
            fields, copied = self._importer(result[0])
        except FileNotFoundError as exc:
            return {"ok": False, "error": str(exc)}
        except Exception:
            logger.exception("Falló la importación de la versión anterior.")
            return {"ok": False, "error": "No se pudo importar la configuración. El detalle quedó en la bitácora."}
        if not fields and not copied:
            return {"ok": True, "message": "La configuración ya estaba completa: no había nada nuevo que importar."}
        logger.info("Configuración de la versión anterior importada (%d campo(s)).", len(fields))
        return {"ok": True, "message": f"Listo: se importó la configuración de la versión anterior "
                                       f"({len(fields)} campo(s)). Ya puedes ingresar."}

    def pick_folder(self):
        result = self._window.create_file_dialog(self._file_dialog.FOLDER)
        return result[0] if result else None

    def save_file(self, nombre):
        path = self._resolve(nombre)
        downloads = (self._root / "downloads").resolve()
        if path is None or not path.is_file() or not path.is_relative_to(downloads):
            return None
        result = self._window.create_file_dialog(
            self._file_dialog.SAVE, save_filename=safe_filename(path.name))
        if not result:
            self._remove_download(path)
            return None
        target = Path(result[0])
        if path != target.resolve():
            shutil.copyfile(path, target)
            self._remove_download(path)
        return str(target)

    def open_path(self, ruta):
        path = self._resolve(ruta)
        if path is None:
            return False
        if platform.system() == "Windows":
            if path.is_dir():
                os.startfile(str(path))
            else:
                subprocess.Popen(["explorer.exe", "/select,", str(path)])
        elif platform.system() == "Darwin":
            subprocess.Popen(["open", str(path)] if path.is_dir() else ["open", "-R", str(path)])
        else:
            return False
        return True

    def _remove_download(self, path):
        path.unlink(missing_ok=True)
        if path.parent != (self._root / "downloads").resolve():
            try:
                path.parent.rmdir()
            except OSError:
                # La carpeta puede contener otras descargas.
                pass

    def _resolve(self, value):
        if not isinstance(value, str):
            return None
        try:
            path = Path(value).resolve(strict=True)
            root = self._root.resolve()
            allowed = (root / "data" / "backups", root / "downloads")
            if any(path.is_relative_to(base) for base in allowed):
                return path
        except (OSError, RuntimeError, ValueError):
            return None
        return None


def responds(url, attempts=3):
    """True si un Migrador ya abierto contesta en esa dirección."""
    opener = build_opener(ProxyHandler({}))
    for _ in range(attempts):
        try:
            with opener.open(url + "/healthz", timeout=2) as response:
                if response.status == 200:
                    return True
        except (OSError, URLError):
            pass
    return False


def _wait_ready(url, exited):
    opener = build_opener(ProxyHandler({}))
    deadline = monotonic() + READY_TIMEOUT
    while not exited.is_set() and monotonic() < deadline:
        try:
            with opener.open(url + "/healthz", timeout=0.5) as response:
                if response.status == 200:
                    return
        except (OSError, URLError):
            exited.wait(0.05)
    raise StartupError("El servidor interno de la app no respondió al iniciar. Cierra la app, espera unos segundos y vuelve a abrirla; si se repite, revisa la bitácora.")


HOST = "127.0.0.1"
PORT_ATTEMPTS = 10


def _try_bind(port):
    """Reserva el puerto en exclusiva o devuelve None si está ocupado o reservado."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if exclusive is not None:
            # Windows: sin esto Waitress usa SO_REUSEADDR y podría compartir un puerto ya ocupado.
            sock.setsockopt(socket.SOL_SOCKET, exclusive, 1)
        sock.bind((HOST, port))
        sock.listen(1024)
        return sock
    except OSError:
        sock.close()
        return None


def bind_local_socket(port):
    """Usa el puerto pedido; si está ocupado prueba los siguientes y, si no, uno libre del sistema."""
    if port:
        for candidate in range(port, min(port + PORT_ATTEMPTS, 65536)):
            sock = _try_bind(candidate)
            if sock is not None:
                if candidate != port:
                    logger.warning("El puerto %s está ocupado; se usa el %s.", port, candidate)
                return sock
    sock = _try_bind(0)
    if sock is None:
        raise StartupError("No hay un puerto local disponible para iniciar el Migrador de Flujos. Reinicia el equipo y vuelve a intentarlo.")
    if port:
        logger.warning("Los puertos %s a %s están ocupados; se usa el %s.", port,
                       min(port + PORT_ATTEMPTS, 65536) - 1, sock.getsockname()[1])
    return sock


@contextmanager
def local_server(app, port):
    channels = {}
    sock = bind_local_socket(port)
    try:
        server = create_server(app, map=channels, sockets=[sock], threads=16,
                               channel_timeout=900, asyncore_loop_timeout=0.25)
    except Exception:
        sock.close()
        raise
    url = f"http://{HOST}:{server.effective_port}"
    exited = Event()

    def serve():
        try:
            server.run()
        except Exception:
            logger.exception("Falló el servidor local.")
        finally:
            exited.set()

    thread = Thread(target=serve, name="waitress", daemon=True)
    try:
        thread.start()
        _wait_ready(url, exited)
        yield url, exited
    finally:
        try:
            server.close()
            close_all(channels, ignore_all=True)
            if thread.ident is not None:
                thread.join(timeout=5)
            server.task_dispatcher.shutdown()
        finally:
            _close_sessions()


def _close_sessions():
    """Cierra Graph, Tableau y Oracle sin dejar el proceso colgado si la red no responde."""
    def run():
        for step in (stop_graph, close_tableau_sessions, close_oracle_pool):
            try:
                step()
            except Exception:
                logger.warning("No se pudo cerrar una sesión al salir.", exc_info=True)

    worker = Thread(target=run, name="cierre", daemon=True)
    worker.start()
    worker.join(SHUTDOWN_TIMEOUT)
    if worker.is_alive():
        logger.warning("El cierre de sesiones tardó más de %s s; la app se cierra igual.", SHUTDOWN_TIMEOUT)


def _importer(app, root):
    def run(folder):
        from .auth import _reload_runtime_config
        from .core import operation_guard
        from .runtime import import_previous_installation

        config = app.extensions["migrador_config"]
        with operation_guard("__configuration__"):
            fields, copied = import_previous_installation(config, root, folder)
            _reload_runtime_config(config.values)
        return fields, copied
    return run


IDLE_LIMIT = 20 * 60
BROWSER_FALLBACK_MESSAGE = (
    "Este equipo no permitió abrir la ventana propia del Migrador de Flujos, así que se abrió en tu navegador. "
    "Puedes trabajar normalmente ahí. Para volver a la app, ábrela de nuevo desde su acceso directo. "
    "Se cierra sola 20 minutos después de cerrar la pestaña.")


def unblock_windows_components(base=None):
    """Quita la marca «descargado de internet» de las DLL de la ventana (si no, .NET se niega a cargarlas)."""
    import sys
    base = Path(base or sys.prefix) / "Lib" / "site-packages"
    removed = 0
    for package in ("pythonnet", "clr_loader", "webview"):
        folder = base / package
        if not folder.is_dir():
            continue
        for dll in folder.rglob("*.dll"):
            try:
                os.remove(f"{dll}:Zone.Identifier")
                removed += 1
            except OSError:
                pass
    if removed:
        logger.info("Se desbloquearon %s componentes de la ventana marcados como descargados.", removed)
    return removed


def run_in_browser(app, url, exited, idle_limit=None):
    """Modo de respaldo: la app sigue en el navegador y termina tras un rato sin uso."""
    import webbrowser
    idle_limit = IDLE_LIMIT if idle_limit is None else idle_limit
    webbrowser.open(url)
    while not exited.wait(min(30, idle_limit)):
        if monotonic() - app.extensions.get("last_request", monotonic()) > idle_limit:
            logger.info("Se cierra el modo navegador tras %s minutos sin uso.", idle_limit // 60)
            return


def _open_window(app, root, url):
    """Abre la ventana nativa. Devuelve False si no se pudo mostrar en este equipo."""
    shown = Event()
    try:
        import webview

        bridge = NativeBridge(root, webview.FileDialog, importer=_importer(app, root))
        bridge._window = webview.create_window(
            APP_NAME, url, width=1360, height=860, min_size=(1100, 700), js_api=bridge)
        try:
            bridge._window.events.shown += shown.set
        except Exception:
            pass
        options = {"gui": "edgechromium"} if platform.system() == "Windows" else {}
        webview.start(**options)
        return True
    except Exception:
        if shown.is_set():
            raise
        logger.exception("No se pudo abrir la ventana de escritorio; se usa el navegador.")
        return False


def run_desktop(app, root, port, publish_port):
    if platform.system() == "Windows":
        unblock_windows_components()
    app.config["DESKTOP"] = True
    with local_server(app, port) as (url, exited):
        port_number = int(url.rsplit(":", 1)[1])
        publish_port(port_number)
        if _open_window(app, root, url):
            return
        app.config["DESKTOP"] = False
        publish_port(port_number, "browser")
        Thread(target=show_message, args=(BROWSER_FALLBACK_MESSAGE,), daemon=True).start()
        run_in_browser(app, url, exited)


def show_message(message):
    """Muestra avisos de inicio en aplicaciones sin consola."""
    if platform.system() == "Windows":
        from ctypes import windll
        windll.user32.MessageBoxW(None, message, APP_NAME, 0x40)
    elif platform.system() == "Darwin":
        subprocess.run(["osascript", "-e",
                        "on run argv\n display alert \"Migrador de Flujos\" message (item 1 of argv)\nend run",
                        message], check=False)
