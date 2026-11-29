"""Copia de entradas ZIP por bloques, sin cargar extractos completos en memoria."""
import shutil
import zipfile

_CHUNK = 1 << 20
_SUPPORTED = (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)


def copy_entry(source, info, destination):
    """Copia una entrada tal cual (misma compresión y fecha), leyendo de a 1 MB.

    La lectura completa valida el CRC de la entrada: un extracto dañado levanta
    ``zipfile.BadZipFile`` en vez de publicarse."""
    target = zipfile.ZipInfo(info.filename, date_time=info.date_time)
    target.compress_type = info.compress_type if info.compress_type in _SUPPORTED else zipfile.ZIP_DEFLATED
    target.external_attr = info.external_attr
    target.comment = info.comment
    if info.is_dir():
        destination.writestr(target, b"")
        return
    with source.open(info) as reader, destination.open(target, "w", force_zip64=True) as writer:
        shutil.copyfileobj(reader, writer, _CHUNK)
