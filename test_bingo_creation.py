import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app import app
from bingo_creation import BingoCreator, register_song
from bingo_song_starts import START_MARKER, save_song_start


class BingoCreationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        (self.root / 'js').mkdir()
        self.catalog = self.root / 'js' / 'songs.js'
        self.catalog.write_text('const sourceSongs = [\n{ file: "Old/Song.mp3", title: "Original" }\n];\n', encoding='utf-8')
        self.creator = BingoCreator()
        self.client = app.test_client()
        with self.client.session_transaction() as session:
            session['logged_in'] = True
        self.calls = []
        self.searches = {}
        self.fail_ids = set()
        self.audio_sizes = {}
        self.progress_values = []
        self.downloader_warnings = []
        owner = self

        class FakeDownloader:
            def __init__(self, options):
                self.options = options

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def extract_info(self, query, download):
                owner.calls.append((query, download))
                for message in owner.downloader_warnings:
                    self.options['logger'].warning(message)
                if not download:
                    search = query.removeprefix('ytsearch5:')
                    return {'entries': owner.searches.get(search, [{'id': search, 'title': search}])}
                if query.rsplit('=', 1)[-1] in owner.fail_ids:
                    self.options['logger'].error('Resultado restringido')
                    Path(self.options['outtmpl'].replace('%(ext)s', 'mp3')).write_bytes(b'partial')
                    raise RuntimeError('Resultado restringido')
                for hook in self.options['progress_hooks']:
                    hook({'status': 'downloading', 'downloaded_bytes': 5, 'total_bytes': 10})
                    owner.progress_values.append(owner.creator.snapshot()['songPercent'])
                    hook({'status': 'finished', 'downloaded_bytes': 10, 'total_bytes': 10})
                audio = Path(self.options['outtmpl'].replace('%(ext)s', 'mp3'))
                audio.write_bytes(b'test mp3')
                size = owner.audio_sizes.get(query.rsplit('=', 1)[-1])
                if size is not None:
                    with audio.open('ab') as output:
                        output.truncate(size)
                return {'id': 'downloaded'}

        patches = [
            patch.object(app, 'root_path', str(self.root)),
            patch('app.bingo_creator', self.creator),
            patch('bingo_creation.importlib', SimpleNamespace(
                import_module=lambda name: SimpleNamespace(YoutubeDL=FakeDownloader)
            )),
            patch('bingo_creation.shutil.which', return_value='ffmpeg'),
            patch('bingo_creation.Thread', side_effect=lambda target, args, daemon: SimpleNamespace(start=lambda: target(*args))),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def create(self, songs, name='Fiesta'):
        return self.client.post('/api/bingo/creation', json={'name': name, 'songs': songs})

    def test_creates_persistent_mp3s_and_catalog_and_skips_on_retry(self):
        response = self.create('# comentario\nABBA - Luz\n\nABBA - Luz\nPe\u00f1a - "Sol"')
        self.assertEqual(response.status_code, 202)
        job = response.get_json()['job']
        self.assertEqual((job['status'], job['total'], job['completed'], job['downloaded']), ('done', 2, 2, 2))
        self.assertEqual(job['failed'], [])
        self.assertEqual(set(self.progress_values), {50})
        for song in job['songs']:
            self.assertEqual((self.root / 'assets' / 'songs' / song['file']).read_bytes(), b'test mp3')
        self.assertEqual(job['songs'][1]['title'], '"Sol"')
        catalog = self.catalog.read_text(encoding='utf-8')
        self.assertIn('sourceSongs.push({ file: "Fiesta/ABBA - Luz.mp3"', catalog)
        calls = len(self.calls)
        retry = self.create('ABBA - Luz\nPe\u00f1a - "Sol"').get_json()['job']
        self.assertEqual((retry['skipped'], retry['downloaded']), (2, 0))
        self.assertEqual(len(self.calls), calls)
        self.assertEqual(self.catalog.read_text(encoding='utf-8'), catalog)
        status = self.client.get('/api/bingo/creation')
        self.assertEqual(status.get_json()['job']['id'], retry['id'])
        self.assertEqual(status.headers['Cache-Control'], 'no-store')
        self.assertFalse(any((self.root / 'assets' / 'songs' / 'Fiesta').glob('.bingo-*')))

    def test_alternatives_and_second_search_continue_after_failed_song(self):
        self.searches = {
            'Retry': [{'id': 'restricted'}],
            'Retry Audio': [{'id': 'restricted'}, {'id': 'works'}],
            'Missing': [], 'Missing Audio': [],
        }
        self.fail_ids = {'restricted'}
        with self.assertLogs('bingo_creation', level='ERROR'):
            job = self.create('Retry\nMissing\nLast').get_json()['job']
        self.assertEqual((job['status'], job['completed'], job['downloaded']), ('partial', 3, 2))
        self.assertEqual([failure['song'] for failure in job['failed']], ['Missing'])
        self.assertIn(('ytsearch5:Retry Audio', False), self.calls)
        self.assertTrue(any('Resultado restringido' in line for line in job['log']))
        self.assertEqual((self.root / 'assets' / 'songs' / 'Fiesta' / 'Retry.mp3').read_bytes(), b'test mp3')
        self.assertFalse((self.root / 'assets' / 'songs' / 'Fiesta' / 'Missing.mp3').exists())

    def test_hides_technical_warnings_but_keeps_errors_and_progress(self):
        self.downloader_warnings = ['[youtube] No supported JavaScript runtime could be found.']
        self.searches['Song'] = [{'id': 'restricted'}, {'id': 'working'}]
        self.fail_ids = {'restricted'}
        job = self.create('Song').get_json()['job']
        self.assertEqual((job['status'], job['downloaded']), ('done', 1))
        log = '\n'.join(job['log'])
        self.assertNotIn('No supported JavaScript runtime', log)
        self.assertNotIn('Aviso:', log)
        self.assertIn('Error de descarga: Resultado restringido', log)
        self.assertIn('Guardada:', log)
        self.assertIn(50, self.progress_values)

    def test_catalog_failure_is_not_counted_as_success_and_can_resume(self):
        def replace_except_catalog(source, destination):
            if str(destination) == str(self.catalog):
                raise PermissionError('catalog denied')
            Path(source).rename(destination)

        with patch('bingo_creation.os.replace', side_effect=replace_except_catalog):
            with self.assertLogs('bingo_creation', level='ERROR'):
                failed = self.create('Artist - Title').get_json()['job']
        self.assertEqual((failed['status'], failed['downloaded'], len(failed['failed'])), ('partial', 0, 1))
        calls = len(self.calls)
        resumed = self.create('Artist - Title').get_json()['job']
        self.assertEqual((resumed['status'], resumed['skipped']), ('done', 1))
        self.assertEqual(len(self.calls), calls)

    def test_prefers_actual_mp3_under_10_mb_over_large_first_result(self):
        self.searches['Song'] = [
            {'id': 'large', 'filesize': 1},
            {'id': 'small', 'filesize': 40000000},
            {'id': 'unused'},
        ]
        self.audio_sizes = {'large': 40000000, 'small': 8000000}
        job = self.create('Song').get_json()['job']
        self.assertEqual(job['status'], 'done')
        audio = self.root / 'assets' / 'songs' / job['songs'][0]['file']
        self.assertEqual(audio.stat().st_size, 8000000)
        self.assertNotIn(('https://www.youtube.com/watch?v=unused', True), self.calls)
        self.assertTrue(any('10 MB' in line for line in job['log']))
        self.assertFalse(any(audio.parent.glob('.bingo-*')))

    def test_accepts_exact_10_mb_but_rejects_one_byte_over(self):
        self.searches['Song'] = [{'id': 'too-large'}, {'id': 'exact'}]
        self.audio_sizes = {'too-large': 10000001, 'exact': 10000000}
        job = self.create('Song').get_json()['job']
        audio = self.root / 'assets' / 'songs' / job['songs'][0]['file']
        self.assertEqual(audio.stat().st_size, 10000000)
        self.assertNotIn(('ytsearch5:Song Audio', False), self.calls)

    def test_checks_second_search_for_smaller_version_without_redownloading_same_id(self):
        self.searches = {
            'Song': [{'id': 'large'}],
            'Song Audio': [{'id': 'large'}, {'id': 'small'}],
        }
        self.audio_sizes = {'large': 40000000, 'small': 9000000}
        job = self.create('Song').get_json()['job']
        audio = self.root / 'assets' / 'songs' / job['songs'][0]['file']
        self.assertEqual(audio.stat().st_size, 9000000)
        self.assertEqual(self.calls.count(('https://www.youtube.com/watch?v=large', True)), 1)

    def test_keeps_large_fallback_only_after_exhausting_both_searches(self):
        self.searches = {
            'Song': [{'id': 'large'}, {'id': 'restricted'}],
            'Song Audio': [],
        }
        self.audio_sizes = {'large': 40000000}
        self.fail_ids = {'restricted'}
        job = self.create('Song').get_json()['job']
        self.assertEqual((job['status'], job['downloaded'], job['failed']), ('done', 1, []))
        audio = self.root / 'assets' / 'songs' / job['songs'][0]['file']
        self.assertEqual(audio.stat().st_size, 40000000)
        self.assertIn(('ytsearch5:Song Audio', False), self.calls)
        self.assertTrue(any('10 MB' in line and 'alternativa' in line for line in job['log']))
        self.assertFalse(any(audio.parent.glob('.bingo-*')))

    def test_catalog_preserves_saved_starts_and_new_song_accepts_start(self):
        save_song_start(str(self.catalog), 'Old/Song.mp3', 12)
        job = self.create('New - Song').get_json()['job']
        song = job['songs'][0]
        register_song(str(self.catalog), song)
        response = self.client.post('/api/bingo/song-start', json={'file': song['file'], 'startTime': 23.125})
        self.assertEqual(response.status_code, 200)
        source = self.catalog.read_text(encoding='utf-8')
        self.assertLess(source.index('sourceSongs.push('), source.index(START_MARKER))
        self.assertEqual(source.count('sourceSongs.push('), 1)
        starts = json.loads(source.split('const BINGO_SONG_START_TIMES = ')[1].split(';\n')[0])
        self.assertEqual(starts, {'Old/Song.mp3': 12, song['file']: 23.125})

    def test_rejects_bad_names_lists_and_colliding_filenames_before_writing(self):
        for name in ('../escape', '..', 'CON', 'NUL.txt', 'x/y', 'x\\y', 'x.', 'x#y', 'x%y'):
            with self.subTest(name=name):
                self.assertEqual(self.create('Song', name).status_code, 400)
        for songs in ('', '# comment', 'x' * 251, '\n'.join(str(index) for index in range(301)), 'A?\nA*'):
            with self.subTest(songs=songs[:40]):
                self.assertEqual(self.create(songs).status_code, 400)
        self.assertEqual(self.client.post('/api/bingo/creation', json=[]).status_code, 400)
        self.assertEqual(self.client.post('/api/bingo/creation', json={'name': True, 'songs': 'x'}).status_code, 400)
        self.assertFalse((self.root / 'assets').exists())

    def test_requires_login_same_origin_and_serializes_jobs(self):
        anonymous = app.test_client()
        self.assertEqual(anonymous.get('/api/bingo/creation').status_code, 401)
        self.assertEqual(anonymous.post('/api/bingo/creation', json={}).status_code, 401)
        self.assertEqual(self.client.post('/api/bingo/creation', json={'name': 'Fiesta', 'songs': 'Song'},
                                         headers={'Origin': 'https://other.example'}).status_code, 403)
        with patch('bingo_creation.Thread') as thread:
            first = self.create('Song').get_json()['job']
            self.assertEqual(first['status'], 'running')
            self.assertEqual(self.create('Other').status_code, 409)
            thread.assert_called_once()

    def test_missing_dependencies_are_explicit_and_do_not_create_folders(self):
        with patch('bingo_creation.importlib.import_module', side_effect=ImportError('missing')):
            with self.assertLogs(app.logger, level='ERROR'):
                response = self.create('Song')
        self.assertEqual(response.status_code, 503)
        self.assertIn('pip install', response.get_json()['error'])
        self.assertIn(f'& "{sys.executable}" -m pip install -U yt-dlp', response.get_json()['error'])
        with patch('bingo_creation.shutil.which', return_value=None):
            with self.assertLogs(app.logger, level='ERROR'):
                response = self.create('Song')
        self.assertEqual(response.status_code, 503)
        self.assertIn('FFmpeg', response.get_json()['error'])
        self.assertFalse((self.root / 'assets').exists())


if __name__ == '__main__':
    unittest.main()
