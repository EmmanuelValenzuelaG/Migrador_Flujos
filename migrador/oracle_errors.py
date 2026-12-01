"""Mensajes claros, en español y sin secretos, para los fallos de conexión a Oracle."""
import re
import socket

_HOST = re.compile(r"^\s*(?:[a-z]+://)?([^:/\s]+)")


def _dsn_host(dsn):
    match = _HOST.match(dsn or "")
    return match.group(1) if match else ""


def _chain(exc):
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        yield exc
        exc = exc.__cause__ or exc.__context__


def describe_oracle_error(exc, dsn=""):
    """Devuelve (código, mensaje) a partir de la excepción y del DSN configurado."""
    host = _dsn_host(dsn)
    where = f" «{host}»" if host else ""
    errors = list(_chain(exc))
    text = " ".join(str(error) for error in errors)
    if not (dsn or "").strip() or "Oracle no configurado" in text:
        return ("ORACLE_NOT_CONFIGURED",
                "Oracle no está configurado en este equipo. Pulsa «Importar configuración de la versión 5.1.1» "
                "y elige la carpeta donde está instalada la versión anterior, o ingresa con el usuario de configuración "
                "«adm» para completarla.")
    if any(isinstance(error, socket.gaierror) for error in errors) or "getaddrinfo" in text \
            or "nodename nor servname" in text or "Name or service not known" in text:
        return ("ORACLE_HOST_NOT_FOUND",
                f"No se encuentra el servidor Oracle{where}. Revisa que estés en la red de la empresa o en la VPN.")
    if "ORA-01017" in text:
        return ("ORACLE_BAD_SERVICE_CREDENTIALS",
                "Oracle rechazó el usuario o la clave del servicio (ORA_USER/ORA_PASSWORD) configurados en la app. "
                "Para corregirla, ingresa con el usuario de configuración «adm» y revisa la sección Oracle.")
    if "ORA-28000" in text:
        return ("ORACLE_ACCOUNT_LOCKED", "La cuenta de servicio de Oracle está bloqueada (ORA-28000).")
    if "ORA-28001" in text:
        return ("ORACLE_PASSWORD_EXPIRED", "La clave de la cuenta de servicio de Oracle expiró (ORA-28001).")
    if "ORA-12514" in text or "DPY-6001" in text:
        return ("ORACLE_SERVICE_UNKNOWN",
                f"El servidor Oracle{where} no reconoce el servicio indicado en ORA_TNS_ALIAS.")
    if "DPY-4001" in text or "DPY-4027" in text or "DPY-4026" in text:
        return ("ORACLE_CONFIG_INCOMPLETE",
                "Falta la clave de Oracle o el alias TNS no existe. Revisa ORA_PASSWORD, ORA_TNS_ALIAS y TNS_ADMIN.")
    if "DPY-6005" in text or "ORA-12541" in text or "ORA-12170" in text or "timed out" in text.lower() \
            or "refused" in text.lower():
        return ("ORACLE_UNREACHABLE",
                f"El servidor Oracle{where} no responde. Revisa la red, la VPN o el firewall.")
    if "DPY-4005" in text or "POOL_GETMODE" in text:
        return ("ORACLE_BUSY", "Oracle tardó demasiado en entregar una conexión. Intenta de nuevo en unos segundos.")
    return ("ORACLE_ERROR", "No se pudo conectar a Oracle. El detalle técnico quedó en la bitácora.")
