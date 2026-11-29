"""Lectura de permisos y expansión de visores por contenido."""
import time
import tableauserverclient as TSC

from .core import CONFIG, logger
from .permission_cache import _CONTENT_PERM_CACHE, _GMEMBERS_CACHE
from .permission_rules import _grantee_kind
from .tableau import tableau_client, _server_users

def _permission_rows(item_rules, umap, gobjs, members):
    out = []
    viewers = {}   # nombre -> via (Directo gana sobre Grupo)
    for rule in item_rules:
        g = rule.grantee
        kind_g = _grantee_kind(g)
        if not kind_g:
            continue
        gname = (umap.get(g.id) if kind_g == "user"
                 else (gobjs[g.id].name if g.id in gobjs else None)) or getattr(g, "name", "") or ""
        for cap, mode in rule.capabilities.items():
            out.append({"granteeType": kind_g, "granteeId": g.id, "granteeName": gname,
                        "capability": getattr(cap, "name", None) or str(cap),
                        "mode": getattr(mode, "name", None) or str(mode)})
        can_read = str(rule.capabilities.get(TSC.Permission.Capability.Read)) == "Allow"
        if not can_read:
            continue
        if kind_g == "user":
            if gname:
                viewers[gname] = "Directo"
        else:
            for mn in members(g.id, gname):
                if viewers.get(mn) != "Directo":
                    viewers[mn] = "Grupo: " + gname
    vlist = [{"name": n, "via": v} for n, v in viewers.items()]
    vlist.sort(key=lambda x: (x["via"] != "Directo", x["name"].lower()))
    return out, vlist


def _content_permissions_full(kind, item_id, server_key="source"):
    """Permisos NORMALIZADOS del contenido + descripción + VISORES expandidos.
    'viewers' = usuarios con Ver (Read=Allow) directos + miembros de grupos con Ver.
    CACHÉ (TTL 60s): content_viewers y content_permissions se llaman casi juntos al
    seleccionar contenido; con caché el segundo es instantáneo y re-seleccionar también."""
    ckey = (server_key, kind, item_id)
    now = time.time()
    hit = _CONTENT_PERM_CACHE.get(ckey)
    if hit and hit[0] > now:
        return hit[1]
    s = tableau_client(server_key)
    ep = {"flow": s.flows, "ds": s.datasources, "wb": s.workbooks}.get(kind)
    if ep is None:
        return {"permissions": [], "description": "", "name": "", "viewers": []}
    item = ep.get_by_id(item_id)
    desc = getattr(item, "description", "") or ""
    name = getattr(item, "name", "") or ""
    ep.populate_permissions(item)
    item_rules = item.permissions or []
    umap = {u["id"]: u["name"] for u in _server_users(server_key)}

    # ¿hay algún grantee de tipo grupo? Solo entonces listamos grupos (caro).
    group_ids = [rule.grantee.id for rule in item_rules
                 if _grantee_kind(rule.grantee) == "group"]
    gobjs = {}
    completed = True
    if group_ids:
        try:
            gobjs = {g.id: g for g in TSC.Pager(s.groups)}
        except Exception:
            completed = False
            logger.warning("No se pudieron listar los grupos de Tableau.", exc_info=True)

    def _members(gid, gname):
        """Nombres de miembros de un grupo (cacheados 5 min, datos planos)."""
        nonlocal completed
        k = (server_key, gid)
        h = _GMEMBERS_CACHE.get(k)
        if h and h[0] > now:
            return h[1]
        names = []
        grp = gobjs.get(gid)
        if grp is None:
            completed = False
            return []
        try:
            s.groups.populate_users(grp)
            names = [umap.get(m.id) or getattr(m, "name", "") or "" for m in (grp.users or [])]
            names = [n for n in names if n]
        except Exception:
            completed = False
            logger.warning("No se pudieron expandir miembros del grupo %s", gname, exc_info=True)
            return []
        _GMEMBERS_CACHE[k] = (now + int(CONFIG["GROUP_MEMBERS_CACHE_TTL"]), names)
        return names

    out, vlist = _permission_rows(item_rules, umap, gobjs, _members)
    result = {"permissions": out, "description": desc, "name": name, "viewers": vlist}
    if completed:
        _CONTENT_PERM_CACHE[ckey] = (now + int(CONFIG["CONTENT_PERM_CACHE_TTL"]), result)
    return result

def _content_current_viewers(kind, item_id, server_key="source"):
    """{names, description}: quiénes pueden VER el contenido (directos + miembros de
    grupos con permiso Ver) y su descripción — para precargar el select y la nota."""
    info = _content_permissions_full(kind, item_id, server_key)
    names = sorted({v["name"] for v in info.get("viewers", [])})
    return {"names": names, "description": info.get("description", "")}

