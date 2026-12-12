import json
import os
from pathlib import Path
import re
import tempfile
import unicodedata
from uuid import uuid4

from bingo_catalog_editor import _atomic_write
from bingo_song_starts import START_MARKER, END_MARKER, catalog_lock


ROOTS = {'songs': ('assets', 'songs'), 'sponsors': ('assets', 'img')}
EXTENSIONS = {
    'songs': {'.mp3'},
    'sponsors': {'.jpg', '.jpeg', '.png', '.gif', '.webp', '.svg', '.avif', '.bmp'},
}
FILE_FIELD = re.compile(r'\bfile\s*:\s*("(?:\\.|[^"\\])*")')
ANY_FILE_FIELD = re.compile(r'\bfile\s*:')
MAX_UPLOAD = 50_000_000


def valid_name(value):
    if not isinstance(value, str) or not value or value != value.strip() or len(value) > 160:
        raise ValueError('El nombre no es valido.')
    if (value in ('.', '..') or value.endswith('.') or
            re.search(r'[<>:"/\\|?*\x00-\x1f#%]', value) or
            re.match(r'^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)', value, re.I)):
        raise ValueError('El nombre contiene caracteres no permitidos.')
    return unicodedata.normalize('NFC', value)


def root_for(root, kind):
    if not isinstance(kind, str) or kind not in ROOTS:
        raise ValueError('Tipo de carpeta no valido.')
    base = Path(root).joinpath(*ROOTS[kind])
    if base.is_symlink() or not base.is_dir():
        raise ValueError('La carpeta base no existe o es un enlace.')
    return base


def child(parent, name, directory=False, must_exist=True):
    path = parent / valid_name(name)
    if path.is_symlink() or path.resolve().parent != parent.resolve():
        raise ValueError('No se permiten enlaces.')
    if must_exist and not (path.is_dir() if directory else path.is_file()):
        raise FileNotFoundError('El archivo o carpeta ya no existe.')
    if not must_exist and path.exists():
        raise FileExistsError('Ya existe un archivo o carpeta con ese nombre.')
    return path


def file_path(root, kind, folder, name, must_exist=True):
    parent = child(root_for(root, kind), folder, directory=True)
    path = child(parent, name, must_exist=must_exist)
    if path.suffix.lower() not in EXTENSIONS[kind]:
        raise ValueError('Tipo de archivo no permitido.')
    return path


def catalog_parts(source):
    normalized = source.replace('\r\n', '\n')
    if normalized.count(START_MARKER) > 1:
        raise ValueError('El bloque de inicios no es valido.')
    index = normalized.find(START_MARKER)
    if index < 0:
        base, block = normalized, ''
    else:
        base, block = normalized[:index], normalized[index:]
    if len(ANY_FILE_FIELD.findall(base)) != len(FILE_FIELD.findall(base)):
        raise ValueError('El catalogo contiene rutas en un formato no compatible; editalas manualmente.')
    if index < 0:
        return base, None, ''
    prefix = START_MARKER + 'const BINGO_SONG_START_TIMES = '
    if not block.startswith(prefix) or not block.endswith(END_MARKER + '\n'):
        raise ValueError('El bloque de inicios no es valido.')
    data, separator, suffix = block[len(prefix):].partition(';\n')
    if not separator:
        raise ValueError('El bloque de inicios no es valido.')
    starts = json.loads(data)
    if not isinstance(starts, dict):
        raise ValueError('El bloque de inicios no es valido.')
    return base, starts, suffix


def update_catalog(source, mapping, restore_entries=(), restore_starts=None, additions=()):
    newline = '\r\n' if '\r\n' in source else '\n'
    base, starts, suffix = catalog_parts(source)
    lines = base.splitlines(keepends=True)
    removed = []
    for index, line in enumerate(lines):
        matches = list(FILE_FIELD.finditer(line))
        relevant = [match for match in matches if json.loads(match.group(1)) in mapping]
        if not relevant:
            continue
        if len(matches) != 1 or len(relevant) != 1:
            raise ValueError('No se puede actualizar automaticamente una linea compleja del catalogo.')
        match = relevant[0]
        old = json.loads(match.group(1))
        new = mapping[old]
        if new is not None:
            lines[index] = line[:match.start(1)] + json.dumps(new, ensure_ascii=True) + line[match.end(1):]
        else:
            stripped = line.strip()
            if stripped.startswith('sourceSongs.push(') and stripped.endswith(');'):
                entry = stripped[len('sourceSongs.push('):-2]
            elif stripped.startswith('{') and stripped.rstrip(',').endswith('}'):
                entry = stripped.rstrip(',')
            else:
                raise ValueError('No se puede borrar automaticamente una entrada compleja del catalogo.')
            removed.append(entry)
            lines[index] = ''
    base = ''.join(lines)
    known = {json.loads(match.group(1)) for match in FILE_FIELD.finditer(base)}
    for entry in list(restore_entries) + list(additions):
        matches = list(FILE_FIELD.finditer(entry))
        if len(matches) != 1:
            raise ValueError('La entrada del catalogo no es valida.')
        song_file = json.loads(matches[0].group(1))
        if song_file in known:
            raise ValueError('La cancion ya existe en el catalogo.')
        base += ('' if base.endswith('\n') else '\n') + f'sourceSongs.push({entry});\n'
    removed_starts = {}
    if starts is not None:
        for old, new in mapping.items():
            if old in starts:
                value = starts.pop(old)
                if new is None:
                    removed_starts[old] = value
                elif new in starts:
                    raise ValueError('Ya existe un inicio guardado para el nuevo nombre.')
                else:
                    starts[new] = value
        for key, value in (restore_starts or {}).items():
            if key in starts:
                raise ValueError('Ya existe un inicio guardado para la cancion restaurada.')
            starts[key] = value
        base += START_MARKER + 'const BINGO_SONG_START_TIMES = ' + json.dumps(starts, ensure_ascii=False, indent=4, sort_keys=True) + ';\n' + suffix
    elif restore_starts:
        raise ValueError('Falta el bloque de inicios necesario para restaurar.')
    return base.replace('\n', newline), removed, removed_starts


def catalog_change(root, mapping=None, entries=(), starts=None, additions=()):
    path = Path(root) / 'js' / 'songs.js'
    raw = path.read_bytes()
    updated, removed, removed_starts = update_catalog(
        raw.decode('utf-8'), mapping or {}, entries, starts, additions
    )
    return path, raw, updated.encode('utf-8'), removed, removed_starts


def catalog_files(source, folder, name=None):
    base, starts, _ = catalog_parts(source)
    result = set()
    values = [json.loads(match.group(1)) for match in FILE_FIELD.finditer(base)]
    values.extend(starts or {})
    for value in values:
        if (value == f'{folder}/{name}') if name is not None else value.startswith(folder + '/'):
            result.add(value)
    return result


def snapshot(root, kind):
    base = root_for(root, kind)
    folders = []
    for folder in sorted(base.iterdir(), key=lambda item: item.name.casefold()):
        if folder.is_symlink() or not folder.is_dir() or folder.name.startswith('.'):
            continue
        files = [
            {'name': item.name, 'size': item.stat().st_size}
            for item in sorted(folder.iterdir(), key=lambda item: item.name.casefold())
            if not item.is_symlink() and item.is_file() and item.suffix.lower() in EXTENSIONS[kind]
        ]
        folders.append({'name': folder.name, 'files': files})
    trash = Path(root) / 'bingo-trash'
    items = []
    if trash.is_dir() and not trash.is_symlink():
        for folder in trash.iterdir():
            if folder.is_dir() and not folder.is_symlink() and (folder / 'manifest.json').is_file():
                metadata = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
                if metadata['kind'] == kind:
                    items.append({'id': folder.name, 'folder': metadata['folder'], 'name': metadata.get('name'), 'action': metadata['action']})
    return {'folders': folders, 'trash': items}


def create_folder(root, kind, name):
    folder = child(root_for(root, kind), name, must_exist=False)
    folder.mkdir()


def transaction(root, kind, action, folder, name=None, new_name=None, upload=None, trash_id=None):
    base = root_for(root, kind)
    trash = Path(root) / 'bingo-trash'
    if trash.is_symlink():
        raise ValueError('La papelera no puede ser un enlace.')
    with catalog_lock:
        catalog = Path(root) / 'js' / 'songs.js'
        original = catalog.read_bytes()
        text = original.decode('utf-8')
        metadata = {'kind': kind, 'folder': folder, 'name': name, 'action': action, 'entries': [], 'starts': {}}
        source = target = None
        replacement = None
        mapping = {}
        additions = []
        if action == 'restore':
            if not isinstance(trash_id, str) or not re.fullmatch(r'[0-9a-f]{32}', trash_id):
                raise ValueError('Identificador de papelera no valido.')
            record = child(trash, trash_id, directory=True)
            metadata = json.loads((record / 'manifest.json').read_text(encoding='utf-8'))
            if metadata['kind'] != kind:
                raise ValueError('Tipo de papelera incorrecto.')
            folder, name = metadata['folder'], metadata['name']
            if name is None:
                target = child(base, folder, must_exist=False)
            else:
                target = file_path(root, kind, folder, name, must_exist=False)
            source = child(record, 'payload', directory=metadata.get('directory', False))
        elif action == 'folder-delete':
            if kind == 'sponsors' and folder == 'estandar':
                raise ValueError('La carpeta estandar es obligatoria y no se puede borrar.')
            source = child(base, folder, directory=True)
            if any(item.is_symlink() for item in source.rglob('*')):
                raise ValueError('No se puede borrar una carpeta que contiene enlaces.')
            if kind == 'songs':
                mapping = {path: None for path in catalog_files(text, folder)}
            metadata['directory'] = True
        elif action == 'folder-rename':
            if kind == 'sponsors' and folder == 'estandar':
                raise ValueError('La carpeta estandar es obligatoria y no se puede renombrar.')
            source = child(base, folder, directory=True)
            target = child(base, new_name, must_exist=False)
            if kind == 'songs':
                mapping = {path: f'{target.name}/{path.split("/", 1)[1]}' for path in catalog_files(text, folder)}
        elif action in ('delete', 'rename'):
            source = file_path(root, kind, folder, name)
            if action == 'rename':
                target = file_path(root, kind, folder, new_name, must_exist=False)
            if kind == 'songs':
                old = f'{folder}/{name}'
                mapping = {old: f'{folder}/{target.name}' if target else None}
        elif action in ('upload', 'replace'):
            if upload is None:
                raise ValueError('Selecciona un archivo.')
            if action == 'replace':
                source = file_path(root, kind, folder, name)
                target = source
                if kind == 'songs':
                    _, _, _, metadata['entries'], metadata['starts'] = catalog_change(
                        root, {f'{folder}/{name}': None}
                    )
            else:
                target = file_path(root, kind, folder, name, must_exist=False)
            descriptor, temporary = tempfile.mkstemp(dir=target.parent, suffix='.upload')
            try:
                with os.fdopen(descriptor, 'wb') as output:
                    size = 0
                    while True:
                        chunk = upload.stream.read(1024 * 1024)
                        if not chunk:
                            break
                        size += len(chunk)
                        if size > MAX_UPLOAD:
                            raise ValueError('El archivo supera 50 MB.')
                        output.write(chunk)
                    if not size:
                        raise ValueError('El archivo esta vacio.')
                replacement = Path(temporary)
            except Exception:
                os.unlink(temporary)
                raise
            if kind == 'songs' and action == 'upload':
                song_file = f'{folder}/{target.name}'
                existing_files = {json.loads(match.group(1)) for match in FILE_FIELD.finditer(catalog_parts(text)[0])}
                if song_file not in existing_files:
                    artist, separator, title = target.stem.partition(' - ')
                    song = {'file': song_file, 'title': title if separator else target.stem, 'artist': artist if separator else ''}
                    additions.append('{ ' + ', '.join(f'{key}: {json.dumps(value, ensure_ascii=True)}' for key, value in song.items()) + ' }')
        else:
            raise ValueError('Operacion no valida.')

        record = None if action == 'restore' else trash / uuid4().hex
        moved = False
        try:
            existing = {json.loads(match.group(1)) for match in FILE_FIELD.finditer(catalog_parts(text)[0])}
            if any(new is not None and new in existing and new not in mapping for new in mapping.values()):
                raise ValueError('El nuevo nombre ya existe en el catalogo.')
            if kind == 'songs':
                restore_entries = metadata['entries'] if action == 'restore' else ()
                restore_starts = metadata['starts'] if action == 'restore' else None
                if action == 'restore' and metadata['action'] == 'replace':
                    restore_entries = [
                        entry for entry in restore_entries
                        if json.loads(FILE_FIELD.search(entry).group(1)) not in existing
                    ]
                    current_starts = catalog_parts(text)[1] or {}
                    restore_starts = {key: value for key, value in restore_starts.items() if key not in current_starts}
                _, _, updated, entries, starts = catalog_change(
                    root, mapping, restore_entries, restore_starts, additions
                )
                if action != 'replace':
                    metadata['entries'], metadata['starts'] = entries, starts
            else:
                updated = original
            keep = action in ('delete', 'folder-delete', 'replace')
            if keep:
                record.mkdir(parents=True)
                (record / 'manifest.json').write_text(json.dumps(metadata, ensure_ascii=False), encoding='utf-8')
                os.replace(source, record / 'payload')
                moved = True
            elif action in ('rename', 'folder-rename', 'restore'):
                os.replace(source, target)
                moved = True
            if replacement:
                os.replace(replacement, target)
                replacement = None
            if updated != original:
                _atomic_write(catalog, updated)
        except Exception:
            if replacement and replacement.exists():
                replacement.unlink()
            if moved:
                if action == 'replace' and target.exists():
                    target.unlink()
                if keep:
                    os.replace(record / 'payload', source)
                elif action in ('rename', 'folder-rename', 'restore'):
                    os.replace(target, source)
            elif action == 'upload' and target and target.exists():
                target.unlink()
            if record and record.exists():
                manifest = record / 'manifest.json'
                if manifest.exists():
                    manifest.unlink()
                record.rmdir()
            raise
        if action == 'restore':
            (source.parent / 'manifest.json').unlink()
            source.parent.rmdir()
        return {'message': 'Operacion completada. Recarga el bingo para aplicar los cambios.'}
