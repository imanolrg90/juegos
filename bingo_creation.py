import importlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
from threading import Lock, Thread
import time
import unicodedata
from uuid import uuid4

from bingo_song_starts import START_MARKER, catalog_lock


logger = logging.getLogger(__name__)
PREFERRED_MAX_BYTES = 10_000_000


class CreationBusyError(RuntimeError):
    pass


def parse_request(data):
    if not isinstance(data, dict):
        raise ValueError('Se esperaba un objeto JSON.')
    name = data.get('name')
    text = data.get('songs')
    if not isinstance(name, str) or not isinstance(text, str):
        raise ValueError('Indica el nombre de la lista y las canciones.')
    name = unicodedata.normalize('NFC', name.strip())
    if (
        not name or len(name) > 80 or name.endswith(('.', ' '))
        or re.search(r'[<>:"/\\|?*\x00-\x1f#%]', name) or name in ('.', '..')
        or re.match(r'^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)', name, re.I)
    ):
        raise ValueError('El nombre no es valido para una carpeta. Evita caracteres especiales y usa hasta 80 caracteres.')
    if len(text) > 100000:
        raise ValueError('La lista es demasiado larga.')
    songs = list(dict.fromkeys(
        line.strip() for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith('#')
    ))
    if not songs or len(songs) > 300 or any(len(song) > 250 for song in songs):
        raise ValueError('Introduce entre 1 y 300 canciones, una por linea (hasta 250 caracteres cada una).')
    if any(re.search(r'[\x00-\x1f]', song) for song in songs):
        raise ValueError('Las canciones contienen caracteres de control no permitidos.')
    return name, songs


def song_filename(song):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f#%]', '_', song).rstrip('. ')
    if re.match(r'^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)', name, re.I):
        name = '_' + name
    if not name:
        raise ValueError('Una cancion no tiene un nombre de archivo valido.')
    return name[:120].rstrip('. ') + '.mp3'


def register_song(catalog_path, song):
    with catalog_lock:
        with open(catalog_path, encoding='utf-8', newline='') as source:
            original = source.read()
        newline = '\r\n' if '\r\n' in original else '\n'
        normalized = original.replace('\r\n', '\n')
        existing = {
            json.loads(match.group(1))
            for match in re.finditer(r'\bfile\s*:\s*("(?:\\.|[^"\\])*")', normalized)
        }
        if song['file'] in existing:
            return
        index = normalized.find(START_MARKER)
        base, starts = (normalized, '') if index == -1 else (normalized[:index], normalized[index:])
        entry = ', '.join(f'{key}: {json.dumps(value, ensure_ascii=True)}' for key, value in song.items())
        updated = base + ('' if base.endswith('\n') else '\n') + f'sourceSongs.push({{ {entry} }});\n' + starts
        descriptor, temporary = tempfile.mkstemp(dir=os.path.dirname(catalog_path), suffix='.tmp')
        try:
            with os.fdopen(descriptor, 'w', encoding='utf-8', newline='') as output:
                output.write(updated.replace('\n', newline))
            os.replace(temporary, catalog_path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)


def download_song(query, folder, filename, youtube_dl, ffmpeg, log, progress):
    options = {
        'format': 'bestaudio/best',
        'noplaylist': True,
        'quiet': True,
        'no_warnings': True,
        'socket_timeout': 20,
        'retries': 2,
        'fragment_retries': 2,
        'ffmpeg_location': ffmpeg,
        'postprocessors': [{'key': 'FFmpegExtractAudio', 'preferredcodec': 'mp3', 'preferredquality': '192'}],
        'progress_hooks': [progress],
    }

    class DownloadLogger:
        def debug(self, message):
            pass

        def warning(self, message):
            logger.debug('Aviso de yt-dlp: %s', message)

        def error(self, message):
            log(f'Error de descarga: {message}')

    options['logger'] = DownloadLogger()
    with tempfile.TemporaryDirectory(prefix='.bingo-', dir=folder) as temporary:
        options['outtmpl'] = os.path.join(temporary, 'audio.%(ext)s')
        fallback = Path(temporary, 'fallback.mp3')
        seen_ids = set()
        for suffix in ('', ' Audio'):
            log(f'Buscando: {query}{suffix}')
            with youtube_dl(options) as downloader:
                try:
                    results = downloader.extract_info(f'ytsearch5:{query}{suffix}', download=False)
                except Exception as error:
                    log(f'Fallo de busqueda: {error}')
                    continue
                entries = (results or {}).get('entries') or []
                for index, entry in enumerate(entries, 1):
                    if not entry:
                        continue
                    video_id = entry.get('id')
                    if not video_id or video_id in seen_ids:
                        continue
                    seen_ids.add(video_id)
                    log(f'Probando resultado {index}: {entry.get("title", video_id)}')
                    try:
                        downloader.extract_info(f'https://www.youtube.com/watch?v={video_id}', download=True)
                    except Exception as error:
                        log(f'Resultado no disponible: {error}')
                    else:
                        audio = Path(temporary, 'audio.mp3')
                        if audio.is_file() and audio.stat().st_size:
                            size = audio.stat().st_size
                            if size <= PREFERRED_MAX_BYTES:
                                log(f'MP3 de {size / 1000000:.2f} MB: cumple el limite de 10 MB.')
                                os.replace(audio, folder / filename)
                                return
                            log(f'MP3 de {size / 1000000:.2f} MB: supera 10 MB. Buscando otra alternativa.')
                            if not fallback.exists():
                                os.replace(audio, fallback)
                        else:
                            log('El conversor no genero un MP3 valido.')
                    # Do not let a failed candidate's partial media contaminate the next one.
                    for artifact in Path(temporary).iterdir():
                        if artifact.is_file() and artifact != fallback:
                            artifact.unlink()
        if fallback.is_file():
            size = fallback.stat().st_size
            os.replace(fallback, folder / filename)
            log(f'No se encontro una alternativa de hasta 10 MB. Se guarda la version de {size / 1000000:.2f} MB.')
            return
    raise RuntimeError('No se pudo descargar tras las dos busquedas y sus resultados alternativos.')


class BingoCreator:
    def __init__(self):
        self.lock = Lock()
        self.job = None

    def snapshot(self):
        with self.lock:
            return json.loads(json.dumps(self.job)) if self.job else None

    def update(self, **values):
        with self.lock:
            self.job.update(values)

    def log(self, message):
        with self.lock:
            self.job['log'].append(str(message))
            self.job['log'] = self.job['log'][-2000:]

    def start(self, root, data):
        name, songs = parse_request(data)
        filenames = [song_filename(song) for song in songs]
        if len({filename.casefold() for filename in filenames}) != len(filenames):
            raise ValueError('Dos canciones generan el mismo nombre de archivo. Diferencia sus titulos.')
        root = Path(root)
        songs_root = (root / 'assets' / 'songs').resolve()
        folder = songs_root / name
        if folder.is_symlink() or folder.resolve().parent != songs_root:
            raise ValueError('La carpeta de destino no esta permitida.')
        try:
            youtube_dl = importlib.import_module('yt_dlp').YoutubeDL
        except ImportError as error:
            raise RuntimeError(
                'Falta yt-dlp en el Python del servidor. En PowerShell ejecuta:\n'
                f'& "{sys.executable}" -m pip install -U yt-dlp\n'
                'Despues reinicia el servidor.'
            ) from error
        ffmpeg = shutil.which('ffmpeg')
        if not ffmpeg and (root / 'ffmpeg.exe').is_file():
            ffmpeg = str(root / 'ffmpeg.exe')
        if not ffmpeg:
            raise RuntimeError('Falta FFmpeg. Instalalo y anadelo al PATH, o coloca ffmpeg.exe y ffprobe.exe junto a app.py.')
        with self.lock:
            if self.job and self.job['status'] == 'running':
                raise CreationBusyError('Ya hay una lista descargandose. Espera a que termine.')
            self.job = {
                'id': uuid4().hex, 'name': name, 'status': 'running',
                'total': len(songs), 'completed': 0, 'downloaded': 0, 'skipped': 0,
                'failed': [], 'current': '', 'songPercent': None, 'log': [], 'songs': [],
            }
        try:
            Thread(target=self.run, args=(root, folder, songs, filenames, youtube_dl, ffmpeg), daemon=True).start()
        except RuntimeError:
            self.log('No se pudo iniciar el proceso de descarga.')
            self.update(status='error')
            raise
        return self.snapshot()

    def run(self, root, folder, songs, filenames, youtube_dl, ffmpeg):
        try:
            folder.mkdir(parents=True, exist_ok=True)
            self.log(f'Carpeta: assets/songs/{folder.name}')
            for index, (query, filename) in enumerate(zip(songs, filenames), 1):
                self.update(current=query, songPercent=None)
                self.log(f'[{index}/{len(songs)}] {query}')
                last_progress = 0.0

                def progress(event):
                    nonlocal last_progress
                    now = time.monotonic()
                    if now - last_progress < 0.5 and event.get('status') != 'finished':
                        return
                    last_progress = now
                    total = event.get('total_bytes') or event.get('total_bytes_estimate')
                    percent = min(100, round(100 * event.get('downloaded_bytes', 0) / total)) if total else None
                    self.update(songPercent=percent)

                try:
                    target = folder / filename
                    if target.is_symlink():
                        raise ValueError('El archivo de destino no puede ser un enlace.')
                    existed = target.is_file() and target.stat().st_size > 0
                    if not existed:
                        download_song(query, folder, filename, youtube_dl, ffmpeg, self.log, progress)
                    artist, separator, title = query.partition(' - ')
                    song = {
                        'file': f'{folder.name}/{filename}',
                        'title': title if separator else query,
                        'artist': artist if separator else '',
                    }
                    register_song(str(root / 'js' / 'songs.js'), song)
                    with self.lock:
                        self.job['songs'].append(song)
                        self.job['skipped' if existed else 'downloaded'] += 1
                    self.log(f'{"Ya existia" if existed else "Guardada"}: {filename}')
                except Exception as error:
                    logger.exception('Error creando la cancion %s', query)
                    with self.lock:
                        self.job['failed'].append({'song': query, 'error': str(error)})
                    self.log(f'ERROR: {query}: {error}')
                self.update(completed=index, songPercent=None)
            failures = self.snapshot()['failed']
            for failure in failures:
                self.log(f'Pendiente: {failure["song"]}: {failure["error"]}')
            self.log('Proceso terminado. Las canciones disponibles ya estan en el catalogo.')
            self.update(status='partial' if failures else 'done', current='')
        except Exception as error:
            logger.exception('Error creando el bingo')
            self.log(f'ERROR: {error}')
            self.update(status='error', current='', songPercent=None)
