"""Respaldo y restauración de descripciones y permisos explícitos."""
from datetime import datetime
import xml.etree.ElementTree as ET

import tableauserverclient as TSC

from .core import CONFIG
from .permission_rules import _grantee_kind
from .tableau import _Endpoint
from .errors import _tech_log, classify_tableau_error

def _prod_note_entry(user_note, executor):
    """Una entrada de bitácora: '[YYYY-MM-DD HH:MM:SS] <ejecutor>: <texto>'."""
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    un = (user_note or "").replace("\x00", "").strip()[:3500] or "(sin comentario)"
    return f"[{ts}] {executor or 'usuario'}: {un}"

def _prod_note(user_note, executor):
    """Compat: devuelve la entrada de bitácora (una línea)."""
    return _prod_note_entry(user_note, executor)

_ENDPOINT_TAG = {"Flows": "flow", "Datasources": "datasource", "Workbooks": "workbook"}

def _set_description_rest(endpoint, item_id, description):
    """Envía explícitamente el atributo de descripción mediante REST."""
    if isinstance(endpoint, _Endpoint):
        return endpoint.call(lambda raw: _set_description_rest(raw, item_id, description),
                             retry=False)
    max_chars = max(1000, int(CONFIG["TABLEAU_DESCRIPTION_MAX_CHARS"]))
    description = (description or "").replace("\x00", "")
    if len(description) > max_chars:
        marker = "[Historial anterior truncado por límite de Tableau]\n"
        description = marker + description[-(max_chars - len(marker)):]
    tag = _ENDPOINT_TAG.get(endpoint.__class__.__name__, "workbook")
    root = ET.Element("tsRequest")
    el = ET.SubElement(root, tag)
    el.attrib["description"] = description or ""
    endpoint.put_request("{0}/{1}".format(endpoint.baseurl, item_id), ET.tostring(root))

def _snapshot_prod_content(endpoint, name, project_id=None):
    """Snapshot de metadata y permisos explícitos antes de un Overwrite en Producción."""
    snap = {"description": "", "rules": [], "item_id": None}
    candidates = [x for x in TSC.Pager(endpoint)
                  if (getattr(x, "name", "") or "").casefold() == (name or "").casefold()
                  and (not project_id or getattr(x, "project_id", None) == project_id)]
    if len(candidates) > 1:
        raise ValueError("Contenido ambiguo en el proyecto destino.")
    if not candidates:
        return snap
    old = candidates[0]
    snap["item_id"] = old.id
    snap["name"] = old.name
    snap["project_id"] = old.project_id
    snap["description"] = getattr(endpoint.get_by_id(old.id), "description", "") or ""
    endpoint.populate_permissions(old)
    snap["rules"] = [TSC.PermissionsRule(grantee=r.grantee, capabilities=dict(r.capabilities))
                     for r in (old.permissions or [])]
    return snap

def _apply_prod_extras(dest, endpoint, item, note, viewer_ids, snapshot=None):
    """Escribe la nota (descripción) y otorga permiso VER a los usuarios elegidos.
    Devuelve una lista de mensajes (type, msg). No es fatal si algo falla."""
    msgs = []
    snapshot = snapshot or {}
    # Restaurar primero todas las reglas explícitas que existían antes del Overwrite.
    old_rules = snapshot.get("rules") or []
    if old_rules:
        restored = failed = 0
        for offset in range(0, len(old_rules), 20):
            batch = old_rules[offset:offset + 20]
            try:
                endpoint.update_permissions(item, batch)
                restored += len(batch)
            except Exception:
                # Aísla la regla defectuosa: un 500 puntual no debe perder las demás.
                for rule in batch:
                    try:
                        endpoint.update_permissions(item, [rule])
                        restored += 1
                    except Exception as exc:
                        failed += 1
                        info = classify_tableau_error(exc)
                        _tech_log(action="restore_permission", rid=item.id,
                                  kind=info["kind"], http=info["http"],
                                  result="error", detail=info["summary"])
        if restored:
            msgs.append(("success", f"Se restauraron {restored} regla(s) de permisos existentes."))
        if failed:
            msgs.append(("warning", f"{failed} regla(s) no pudieron restaurarse; las demás se conservaron."))
    # ── Nota en Tableau como BITÁCORA (se anexa, sin perder la anterior) ──
    if note or snapshot.get("description"):
        try:
            cur = snapshot.get("description") or ""
            if not cur:
                try:
                    cur = getattr(endpoint.get_by_id(item.id), "description", "") or ""
                except Exception:
                    cur = getattr(item, "description", "") or ""
            nueva = (cur.rstrip() + "\n" + note) if cur.strip() else note
            _set_description_rest(endpoint, item.id, nueva)
            msgs.append(("success", "Nota registrada en la bitácora (descripción) de Tableau."))
        except Exception as e:
            _tech_log(action="set_description", rid=item.id, result="error", detail=classify_tableau_error(e)["summary"])
            msgs.append(("warning", "No se pudo actualizar la descripción en Tableau. El contenido sí se publicó."))
    # ── Permisos de visualización (capacidad Ver = Read) ──
    if viewer_ids:
        try:
            umap = {u.id: u for u in TSC.Pager(dest.users)}
            caps = {TSC.Permission.Capability.Read: TSC.Permission.Mode.Allow}
            existing_read = {
                r.grantee.id for r in old_rules
                if _grantee_kind(r.grantee) == "user"
                and str(r.capabilities.get(TSC.Permission.Capability.Read)) == "Allow"
            }
            rules = [TSC.PermissionsRule(grantee=umap[uid], capabilities=caps)
                     for uid in viewer_ids if uid in umap and uid not in existing_read]
            if rules:
                granted = failed = 0
                for rule in rules:
                    try:
                        endpoint.update_permissions(item, [rule])
                        granted += 1
                    except Exception as exc:
                        failed += 1
                        info = classify_tableau_error(exc)
                        _tech_log(action="grant_view", rid=item.id,
                                  kind=info["kind"], http=info["http"],
                                  result="error", detail=info["summary"])
                if granted:
                    msgs.append(("success", f"Permiso de visualización otorgado a {granted} usuario(s)."))
                if failed:
                    msgs.append(("warning", f"No se pudo otorgar visualización a {failed} usuario(s)."))
            omitted = sum(1 for uid in viewer_ids if uid in existing_read)
            if omitted:
                msgs.append(("info", f"{omitted} permiso(s) de visualización ya existían y se conservaron."))
        except Exception as e:
            _tech_log(action="grant_view", rid=item.id, result="error", detail=classify_tableau_error(e)["summary"])
            msgs.append(("warning", "No se pudieron dar los accesos de visualización. El contenido sí se publicó."))
    return msgs

