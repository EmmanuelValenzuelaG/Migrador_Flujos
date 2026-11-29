"""Servidor de recursos para Playwright. No altera autenticación ni integra redes."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from migrador import create_app
from waitress import serve
serve(create_app(), host='127.0.0.1', port=55481, threads=4)
