"""Prueba de ejecución local que recorre las rutas con servicios simulados."""
from io import BytesIO
import json
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

import bcrypt

from . import create_app, auth, tableau

FLOW = SimpleNamespace(id="flujo-1", name="Flujo de prueba", project_id="prueba")
SOURCE = SimpleNamespace(id="fuente-1", name="Fuente de prueba", project_id="prueba")
BOOK = SimpleNamespace(id="libro-1", name="Libro de prueba", project_id="prueba")
PROJECT = SimpleNamespace(id="prueba", name="Pruebas", parent_id=None)


class Endpoint:
    def __init__(self, baseurl, items):
        self.baseurl = baseurl
        self.items = items

    def get(self, _options):
        return self.items, SimpleNamespace(total_available=None)

    def get_by_id(self, identifier):
        return next(item for item in self.items if item.id == identifier)

    def publish(self, *args, **kwargs):
        raise AssertionError("La simulación intentó publicar.")


def _package(name, content):
    stream = BytesIO()
    with ZipFile(stream, "w") as package:
        package.writestr(name, content)
    return stream.getvalue()


class FixtureTableau:
    def __init__(self, source):
        self.version = "3.25"
        self.auth = SimpleNamespace(sign_out=lambda: None)
        self.auth_token = "token-ficticio-smoke"
        self.flows = Endpoint("https://fixture.invalid/flows", [FLOW] if source else [])
        self.datasources = Endpoint("https://fixture.invalid/datasources", [SOURCE] if source else [])
        self.workbooks = Endpoint("https://fixture.invalid/workbooks", [BOOK] if source else [])
        self.users = Endpoint("https://fixture.invalid/users", [])
        self.projects = Endpoint("https://fixture.invalid/projects", [PROJECT])
        self.session = SimpleNamespace(get=self._download, verify=True)

    def _download(self, url, **_):
        fixtures = {
            FLOW.id: ("flujo.tflx", "flow", json.dumps({"nodes": {}, "connections": {}})),
            SOURCE.id: ("fuente.tdsx", "fuente.tds", "<datasource/>"),
            BOOK.id: ("libro.twbx", "libro.twb", "<workbook><datasources/></workbook>"),
        }
        filename, member, text = fixtures[url.split("/")[-2]]
        content = _package(member, text)
        return SimpleNamespace(status_code=200,
                               headers={"Content-Disposition": f'attachment; filename="{filename}"'},
                               iter_content=lambda _: iter([content]), close=lambda: None)


def _oracle_fixture(password):
    row = {"id": 1, "name": "Usuario de prueba", "email": "smoke@example.invalid",
           "status": 1, "password": bcrypt.hashpw(password.encode(), bcrypt.gensalt(4)).decode()}

    def query(sql, params=None, one=False):
        if "USER_ROLES" in sql:
            return [{"role_id": role, "status": 1} for role in (225, 226, 227)]
        return row if one else [row]

    return query


def _request(client, path, body=None):
    response = client.get(path) if body is None else client.post(path, json=body)
    payload = response.get_json()
    if response.status_code != 200 or not payload or not payload.get("ok"):
        raise AssertionError(f"Falló {path} (HTTP {response.status_code}).")
    return payload


def _exercise(client, password):
    login = _request(client, "/api/login", {"username": "smoke@example.invalid", "password": password})
    if set(login["user"]["perms"]) != {"migracion", "fuentes", "libros"}:
        raise AssertionError("El usuario de prueba no recibió sus tres roles.")
    catalogues = [
        ("/api/connect", "flows", FLOW.name),
        ("/api/ds/list", "items", SOURCE.name),
        ("/api/wb/list", "items", BOOK.name),
    ]
    for path, field, expected in catalogues:
        entries = _request(client, path, {})[field]
        if not any((entry["name"] if isinstance(entry, dict) else entry) == expected for entry in entries):
            raise AssertionError(f"Contenido de prueba ausente en {path}.")
    _request(client, "/api/inspect", {"flow": FLOW.name})
    _request(client, "/api/wb/deps", {"id": BOOK.id})
    migrations = [
        ("/api/migrate", {"flow": FLOW.name, "output_project": PROJECT.name}),
        ("/api/ds/migrate", {"id": SOURCE.id}),
        ("/api/wb/migrate", {"id": BOOK.id}),
    ]
    for path, item in migrations:
        result = _request(client, path, {**item, "dest_project": PROJECT.name, "dry_run": True})
        if not result.get("dry_run") or not result.get("simulation_token"):
            raise AssertionError(f"Falta el resultado de simulación de {path}.")


def run():
    password = "clave-exclusiva-de-prueba"
    tableau.close_tableau_sessions()
    auth.invalidate_user_cache()
    try:
        with tempfile.TemporaryDirectory() as root:
            app = create_app({"FLOW_DATA_DIR": root})
            with patch.object(auth, "ora_query", side_effect=_oracle_fixture(password)),                     patch.dict(tableau.CONFIG, SOURCE_SERVER="origen", DEST_SERVER="destino"),                     patch.object(tableau, "tb_connect", side_effect=lambda url, *_: FixtureTableau(url == "origen")):
                _exercise(app.test_client(), password)
    except AssertionError as exc:
        print(f"Prueba de ejecución fallida: {exc}")
        return 1
    finally:
        tableau.close_tableau_sessions()
        auth.invalidate_user_cache()
    print("Prueba de ejecución correcta. Se simularon un flujo, una fuente y un libro.")
    return 0
