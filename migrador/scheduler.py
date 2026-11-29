"""Operaciones de programación de Tableau."""
from urllib.parse import quote
from xml.etree import ElementTree as ET

from .cache import SharedState
from .core import CONFIG
from .tableau import TableauClient, TableauContentDownloadError, tableau_client

sched_state = SharedState({"connected": False})


def sched_connect():
    client = tableau_client("dest")
    sched_state["connected"] = True
    return client


def sched_ensure():
    return sched_connect()


def _schedule_to_dict(s):
    return {
        "id": s.id, "name": s.name, "state": s.state,
        "schedule_type": s.schedule_type,
        "priority": getattr(s, "priority", None),
        "frequency": getattr(s, "frequency", ""),
        "next_run_at": str(getattr(s, "next_run_at", "")) if getattr(s, "next_run_at", None) else "",
        "created_at": str(getattr(s, "created_at", "")) if getattr(s, "created_at", None) else "",
        "execution_order": getattr(s, "execution_order", "Parallel"),
    }

def _flow_to_dict(f):
    return {
        "id": f.id, "name": f.name,
        "project_name": getattr(f, "project_name", ""),
        "updated_at": str(getattr(f, "updated_at", "")),
    }

def _ds_to_dict(d):
    return {
        "id": d.id, "name": d.name,
        "project_name": getattr(d, "project_name", ""),
        "updated_at": str(getattr(d, "updated_at", "")),
    }

def _assign(server, schedule_id, kind, content_id):
    if isinstance(server, TableauClient):
        return server.call(lambda raw: _assign(raw, schedule_id, kind, content_id), retry=False)
    collection = "flows" if kind == "flow" else "extracts"
    url = (f"{CONFIG['DEST_SERVER']}/api/{server.version}/sites/{server.site_id}"
           f"/schedules/{quote(schedule_id, safe='')}/{collection}")
    root = ET.Element("tsRequest")
    ET.SubElement(root, kind, id=content_id)
    headers = {"X-Tableau-Auth": server.auth_token, "Content-Type": "application/xml",
               "Accept": "application/json"}
    response = server.session.put(url, data=ET.tostring(root).decode(), headers=headers,
                                  timeout=(15, 300), verify=server.session.verify)
    if response.status_code not in (200, 201):
        raise TableauContentDownloadError(response.status_code, url)
    return response


def _assign_flow_to_schedule(server, schedule_id, flow_id):
    return _assign(server, schedule_id, "flow", flow_id)


def _assign_ds_to_schedule(server, schedule_id, datasource_id):
    return _assign(server, schedule_id, "datasource", datasource_id)


def _assign_wb_to_schedule(server, schedule_id, workbook_id):
    return _assign(server, schedule_id, "workbook", workbook_id)
