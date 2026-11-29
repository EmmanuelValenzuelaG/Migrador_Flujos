"""Representaciones de las reglas y sus beneficiarios."""
import tableauserverclient as TSC

_CAPABILITY_ES = {
    "Read": "Ver",
    "Write": "Editar",
    "ExportData": "Descargar datos",
    "ExportImage": "Descargar imagen",
    "ExportXml": "Descargar resumen",
    "Filter": "Filtrar",
    "AddComment": "Comentar",
    "ViewComments": "Ver comentarios",
    "ShareView": "Compartir",
    "Download": "Descargar",
    "WebAuthoring": "Edición web",
    "RunExplainData": "Explicar datos",
    "ChangePermissions": "Cambiar permisos",
    "ProjectLeader": "Líder de proyecto",
    "Delete": "Eliminar",
    "Save": "Guardar",
}

def _caps_list(caps):
    """Capacidades legibles y en español para la interfaz."""
    out = []
    for k, v in caps.items():
        kn = getattr(k, "name", None) or str(k)
        vn = getattr(v, "name", None) or str(v)
        out.append(f"{_CAPABILITY_ES.get(kn, kn)}: {'Permitir' if vn == 'Allow' else 'Denegar'}")
    return sorted(out)

def _grantee_kind(g):
    """Tipo del beneficiario de una regla: 'user' | 'group' | ''.
    Las reglas pueden contener referencias con tag_name, además de usuarios y grupos."""
    tag = (getattr(g, "tag_name", "") or "").lower()
    if tag in ("user", "group"):
        return tag
    if isinstance(g, TSC.UserItem):
        return "user"
    if isinstance(g, TSC.GroupItem):
        return "group"
    return ""

