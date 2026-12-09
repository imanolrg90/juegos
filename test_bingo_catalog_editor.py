from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import app
from bingo_catalog_editor import CatalogChangedError, save_catalog
from bingo_creation import register_song
from bingo_song_starts import save_song_start


class BingoCatalogEditorTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        (self.root / 'js').mkdir()
        self.path = self.root / 'js' / 'songs.js'
        self.backup = self.path.with_name('songs.js.bak')
        self.original = b'const sourceSongs = [\r\n    { file: "Old/Song.mp3", title: "Original" }\r\n];\r\n'
        self.path.write_bytes(self.original)
        root_patch = patch.object(app, 'root_path', str(self.root))
        root_patch.start()
        self.addCleanup(root_patch.stop)
        self.client = app.test_client()
        with self.client.session_transaction() as session:
            session['logged_in'] = True

    def load(self):
        response = self.client.get('/api/bingo/catalog')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        return response.get_json()

    def save(self, content, version):
        return self.client.post('/api/bingo/catalog', json={'content': content, 'version': version})

    def test_reads_real_catalog_and_saves_unicode_with_backup_and_original_newlines(self):
        catalog = self.load()
        self.assertEqual(catalog['content'].encode('utf-8'), self.original)
        self.assertEqual(catalog['version'], hashlib.sha256(self.original).hexdigest())
        edited = catalog['content'].replace('\r\n', '\n').replace('Original', 'Canci\u00f3n')
        response = self.save(edited, catalog['version'])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()['backup'], 'js/songs.js.bak')
        self.assertEqual(self.backup.read_bytes(), self.original)
        saved = self.path.read_bytes()
        self.assertIn('Canci\u00f3n'.encode('utf-8'), saved)
        self.assertNotIn(b'\n', saved.replace(b'\r\n', b''))
        self.assertEqual(response.get_json()['version'], hashlib.sha256(saved).hexdigest())
        self.assertEqual(self.load()['version'], response.get_json()['version'])
        second = self.save(edited.replace('Canci\u00f3n', 'Otra'), response.get_json()['version'])
        self.assertEqual(second.status_code, 200)
        self.assertEqual(self.backup.read_bytes(), saved)

    def test_rejects_stale_editor_after_download_or_saved_start_without_overwriting(self):
        for change in (
            lambda: register_song(str(self.path), {'file': 'New/Song.mp3', 'title': 'New'}),
            lambda: save_song_start(str(self.path), 'Old/Song.mp3', 12),
        ):
            with self.subTest(change=change):
                catalog = self.load()
                change()
                current = self.path.read_bytes()
                response = self.save(catalog['content'].replace('Original', 'Edited'), catalog['version'])
                self.assertEqual(response.status_code, 409)
                self.assertIn('ha cambiado', response.get_json()['error'])
                self.assertEqual(self.path.read_bytes(), current)
                self.assertFalse(self.backup.exists())

    def test_simultaneous_editors_cannot_overwrite_each_other(self):
        version = self.load()['version']

        def attempt(title):
            try:
                save_catalog(str(self.path), self.original.decode().replace('Original', title), version)
                return 'saved'
            except CatalogChangedError:
                return 'conflict'

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(attempt, ('First', 'Second')))
        self.assertCountEqual(results, ['saved', 'conflict'])
        self.assertEqual(self.backup.read_bytes(), self.original)

    def test_rejects_invalid_requests_without_touching_files(self):
        version = self.load()['version']
        for content, revision in (
            ('', version), ('   ', version), (None, version), ([], version),
            ('x' * 2000001, version), ('\u00e9' * 1000001, version),
            ('content', None), ('content', 'bad'),
        ):
            with self.subTest(content_type=type(content), revision=revision):
                response = self.save(content, revision)
                self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.post('/api/bingo/catalog', json=[]).status_code, 400)
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertFalse(self.backup.exists())

    def test_requires_login_and_same_origin(self):
        anonymous = app.test_client()
        self.assertEqual(anonymous.get('/api/bingo/catalog').status_code, 401)
        self.assertEqual(anonymous.post('/api/bingo/catalog', json={}).status_code, 401)
        response = self.client.post('/api/bingo/catalog', json={
            'content': 'edited', 'version': self.load()['version'],
        }, headers={'Origin': 'https://other.example'})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertFalse(self.backup.exists())

    def test_failed_backup_or_replacement_preserves_catalog_and_reports_error(self):
        replace = os.replace
        version = self.load()['version']
        for denied in (self.backup, self.path):
            with self.subTest(denied=denied):
                def replace_with_failure(source, target):
                    if Path(target) == denied:
                        raise PermissionError('denied')
                    replace(source, target)

                with patch('bingo_catalog_editor.os.replace', side_effect=replace_with_failure):
                    with self.assertLogs(app.logger, level='ERROR'):
                        response = self.save('const sourceSongs = [];\n', version)
                self.assertEqual(response.status_code, 500)
                self.assertEqual(self.path.read_bytes(), self.original)
                self.assertFalse(list(self.path.parent.glob('*.tmp')))

    def test_read_failure_is_reported(self):
        with patch('bingo_catalog_editor.Path.read_bytes', side_effect=PermissionError('denied')):
            with self.assertLogs(app.logger, level='ERROR'):
                response = self.client.get('/api/bingo/catalog')
        self.assertEqual(response.status_code, 500)
        self.assertIn('error', response.get_json())


if __name__ == '__main__':
    unittest.main()
