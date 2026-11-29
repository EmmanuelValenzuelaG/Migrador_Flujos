"""Catálogo y análisis compartido de flujos."""
import tempfile
from .tableau import _download_flow, ensure_source_connected, source_flows
from .flow_settings import extract_flow_json_from_tflx
from .cache import SharedState

_FLOW_ANALYSIS_CACHE = SharedState(ttl=120)
def _flow_item_by_name(name):
    candidates = [flow for flow in source_flows() if flow.name.casefold() == (name or "").casefold()]
    if len(candidates) > 1:
        raise ValueError("Hay flujos con nombres duplicados en origen; asigna nombres únicos antes de migrar.")
    return candidates[0] if candidates else None



def _cached_flow_json(flow, force=False):
    """Descarga y parsea el paquete una vez; Excel y fuentes reutilizan el resultado."""
    def load():
        with tempfile.TemporaryDirectory() as directory:
            path = _download_flow(ensure_source_connected(), flow.id, directory)
            flow_json, _ = extract_flow_json_from_tflx(path)
            return flow_json

    return _FLOW_ANALYSIS_CACHE.get_or_load(flow.id, load, force=force)
