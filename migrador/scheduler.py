"""Módulo scheduler del Migrador de Flujos (generado desde flow_app.py)."""
import os, re, sys, json, copy, shutil, tempfile, zipfile, socket
import webbrowser, threading, logging
import xml.etree.ElementTree as ET
from defusedxml.ElementTree import fromstring as safe_fromstring, parse as safe_parse
from datetime import datetime
from logging.handlers import RotatingFileHandler
try:
    from dotenv import load_dotenv
except Exception:
    pass
try:
    from flask import Flask, render_template, jsonify, request, session, redirect
except Exception:
    pass
try:
    import tableauserverclient as TSC
except Exception:
    pass
try:
    import requests as http_requests
except Exception:
    pass
try:
    import msal  # Microsoft Authentication Library (OneDrive/SharePoint vía Graph)
except Exception:
    pass
import secrets, functools
import oracledb, bcrypt
from .core import (CONFIG)
from .tableau import (_server_conn, tb_disconnect)

sched_state = {"server": None, "connected": False}

def sched_connect():
    if sched_state["server"]:
        try:
            tb_disconnect(sched_state["server"])
        except Exception:
            pass
    s = _server_conn("dest")
    sched_state["server"] = s
    sched_state["connected"] = True
    return s

def sched_ensure():
    if not sched_state["server"]:
        return sched_connect()
    try:
        sched_state["server"].server_info.get()
        return sched_state["server"]
    except Exception:
        try:
            tb_disconnect(sched_state["server"])
        except Exception:
            pass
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

def _assign_flow_to_schedule(server, schedule_id, flow_id):
    url = (
        f"{CONFIG['DEST_SERVER']}/api/{server.version}"
        f"/sites/{server.site_id}/schedules/{schedule_id}/flows"
    )
    xml = f'<tsRequest><flow id="{flow_id}"/></tsRequest>'
    h = {
        "X-Tableau-Auth": server.auth_token,
        "Content-Type": "application/xml",
        "Accept": "application/json",
    }
    r = server.session.put(url, data=xml, headers=h, timeout=(15, 300), verify=server.session.verify)
    if r.status_code not in (200, 201):
        raise Exception(f"{r.status_code}: {r.text[:300]}")
    return r

def _assign_ds_to_schedule(server, schedule_id, datasource_id):
    url = (
        f"{CONFIG['DEST_SERVER']}/api/{server.version}"
        f"/sites/{server.site_id}/schedules/{schedule_id}/extracts"
    )
    xml = f'<tsRequest><datasource id="{datasource_id}"/></tsRequest>'
    h = {
        "X-Tableau-Auth": server.auth_token,
        "Content-Type": "application/xml",
        "Accept": "application/json",
    }
    r = server.session.put(url, data=xml, headers=h, timeout=(15, 300), verify=server.session.verify)
    if r.status_code not in (200, 201):
        raise Exception(f"{r.status_code}: {r.text[:300]}")
    return r

def _assign_wb_to_schedule(server, schedule_id, workbook_id):
    url = (
        f"{CONFIG['DEST_SERVER']}/api/{server.version}"
        f"/sites/{server.site_id}/schedules/{schedule_id}/extracts"
    )
    xml = f'<tsRequest><workbook id="{workbook_id}"/></tsRequest>'
    h = {
        "X-Tableau-Auth": server.auth_token,
        "Content-Type": "application/xml",
        "Accept": "application/json",
    }
    r = server.session.put(url, data=xml, headers=h, timeout=(15, 300), verify=server.session.verify)
    if r.status_code not in (200, 201):
        raise Exception(f"{r.status_code}: {r.text[:300]}")
    return r

