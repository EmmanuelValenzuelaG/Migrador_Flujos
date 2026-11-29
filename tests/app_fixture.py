"""Aplicación Flask con datos desechables y conexiones simuladas por cada prueba."""
import tempfile

from migrador import create_app

_root = tempfile.TemporaryDirectory()
app = create_app({"FLOW_DATA_DIR": _root.name})
