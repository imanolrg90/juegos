import hashlib
import os
from pathlib import Path
import tempfile

from bingo_song_starts import catalog_lock


MAX_CATALOG_BYTES = 2_000_000


class CatalogChangedError(RuntimeError):
    pass


def read_catalog(catalog_path):
    with catalog_lock:
        content = Path(catalog_path).read_bytes()
        return {
            'content': content.decode('utf-8'),
            'version': hashlib.sha256(content).hexdigest(),
        }


def _atomic_write(path, content):
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, suffix='.tmp')
    try:
        with os.fdopen(descriptor, 'wb') as output:
            output.write(content)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def save_catalog(catalog_path, content, version):
    if not isinstance(content, str) or not content.strip():
        raise ValueError('El contenido de songs.js no puede estar vacio.')
    if not isinstance(version, str) or len(version) != 64:
        raise ValueError('Carga el archivo antes de guardarlo.')
    encoded = content.encode('utf-8')
    if len(encoded) > MAX_CATALOG_BYTES:
        raise ValueError('songs.js no puede superar 2 MB.')
    path = Path(catalog_path)
    with catalog_lock:
        original = path.read_bytes()
        if hashlib.sha256(original).hexdigest() != version:
            raise CatalogChangedError(
                'songs.js ha cambiado desde que lo cargaste (por una descarga, un inicio guardado u otra edicion). '
                'Copia tus cambios antes de recargar el archivo y vuelve a aplicarlos.'
            )
        newline = '\r\n' if b'\r\n' in original else '\n'
        normalized = content.replace('\r\n', '\n').replace('\r', '\n')
        updated = normalized.replace('\n', newline).encode('utf-8')
        if len(updated) > MAX_CATALOG_BYTES:
            raise ValueError('songs.js no puede superar 2 MB.')
        _atomic_write(path.with_name(path.name + '.bak'), original)
        _atomic_write(path, updated)
        return hashlib.sha256(updated).hexdigest()
