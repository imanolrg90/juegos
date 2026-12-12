import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import app, bingo_creator
from bingo_song_starts import save_song_start


class BingoMaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for path in ('js', 'assets/songs/Fiesta', 'assets/img/estandar', 'assets/img/Otros'):
            (self.root / path).mkdir(parents=True)
        self.catalog = self.root / 'js' / 'songs.js'
        self.catalog.write_text(
            'const sourceSongs = [\n'
            '  { file: "Fiesta/Artista - Tema.mp3", title: "Tema", artist: "Artista", year: 2001 },\n'
            '  { file: "Fiesta/Other.mp3", title: "Other" }\n'
            '];\n', encoding='utf-8')
        (self.root / 'assets/songs/Fiesta/Artista - Tema.mp3').write_bytes(b'audio')
        (self.root / 'assets/songs/Fiesta/Other.mp3').write_bytes(b'other')
        (self.root / 'assets/img/Otros/logo.png').write_bytes(b'logo')
        patcher = patch.object(app, 'root_path', str(self.root))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = app.test_client()
        with self.client.session_transaction() as session:
            session['logged_in'] = True

    def post(self, action, kind='songs', **data):
        return self.client.post('/api/bingo/maintenance', json={'kind': kind, 'action': action, **data})

    def state(self, kind='songs'):
        response = self.client.get('/api/bingo/maintenance', query_string={'kind': kind})
        self.assertEqual(response.status_code, 200)
        return response.get_json()

    def test_rename_delete_and_restore_preserve_metadata_and_start(self):
        save_song_start(str(self.catalog), 'Fiesta/Artista - Tema.mp3', 12.5)
        response = self.post('rename', folder='Fiesta', name='Artista - Tema.mp3', newName='Renombrada.mp3')
        self.assertEqual(response.status_code, 200)
        text = self.catalog.read_text(encoding='utf-8')
        self.assertIn('Fiesta/Renombrada.mp3', text)
        self.assertNotIn('Fiesta/Artista - Tema.mp3', text)
        self.assertIn('year: 2001', text)
        self.assertIn('12.5', text)
        self.assertEqual(self.post('delete', folder='Fiesta', name='Renombrada.mp3').status_code, 200)
        text = self.catalog.read_text(encoding='utf-8')
        self.assertNotIn('Fiesta/Renombrada.mp3', text)
        trash = self.state()['trash']
        self.assertEqual(len(trash), 1)
        self.assertEqual(self.post('restore', trashId=trash[0]['id']).status_code, 200)
        text = self.catalog.read_text(encoding='utf-8')
        self.assertIn('Fiesta/Renombrada.mp3', text)
        self.assertIn('year: 2001', text)
        self.assertIn('12.5', text)
        self.assertEqual((self.root / 'assets/songs/Fiesta/Renombrada.mp3').read_bytes(), b'audio')
        self.assertEqual(self.state()['trash'], [])

    def test_folder_delete_restore_and_conflict_do_not_overwrite(self):
        self.assertEqual(self.post('folder-rename', folder='Fiesta', newName='Nueva').status_code, 200)
        self.assertIn('Nueva/Other.mp3', self.catalog.read_text(encoding='utf-8'))
        self.assertEqual(self.post('folder-delete', folder='Nueva').status_code, 200)
        item = self.state()['trash'][0]
        self.assertNotIn('Nueva/Other.mp3', self.catalog.read_text(encoding='utf-8'))
        self.assertEqual(self.post('folder-create', folder='Nueva').status_code, 200)
        self.assertEqual(self.post('restore', trashId=item['id']).status_code, 409)
        (self.root / 'assets/songs/Nueva').rmdir()
        self.assertEqual(self.post('restore', trashId=item['id']).status_code, 200)
        self.assertEqual((self.root / 'assets/songs/Nueva/Other.mp3').read_bytes(), b'other')
        self.assertIn('Nueva/Other.mp3', self.catalog.read_text(encoding='utf-8'))

    def test_upload_replace_and_recover_original_after_removing_replacement(self):
        def upload(action, name, content, kind='songs', folder='Fiesta'):
            return self.client.post('/api/bingo/maintenance', data={
                'kind': kind, 'action': action, 'folder': folder, 'name': name,
                'file': (io.BytesIO(content), 'upload.mp3'),
            })
        self.assertEqual(upload('upload', 'Nuevo - Tema.mp3', b'first').status_code, 200)
        self.assertIn('Fiesta/Nuevo - Tema.mp3', self.catalog.read_text(encoding='utf-8'))
        self.assertEqual(upload('replace', 'Nuevo - Tema.mp3', b'second').status_code, 200)
        items = self.state()['trash']
        old = next(item for item in items if item['action'] == 'replace')
        self.assertEqual(self.post('restore', trashId=old['id']).status_code, 409)
        self.assertEqual(self.post('delete', folder='Fiesta', name='Nuevo - Tema.mp3').status_code, 200)
        self.assertEqual(self.post('restore', trashId=old['id']).status_code, 200)
        self.assertEqual((self.root / 'assets/songs/Fiesta/Nuevo - Tema.mp3').read_bytes(), b'first')
        self.assertIn('Fiesta/Nuevo - Tema.mp3', self.catalog.read_text(encoding='utf-8'))

    def test_upload_creates_catalog_item_even_when_only_saved_start_exists(self):
        save_song_start(str(self.catalog), 'Fiesta/Other.mp3', 18)
        source = self.catalog.read_text(encoding='utf-8')
        source = source.replace('  { file: "Fiesta/Other.mp3", title: "Other" }\n', '')
        self.catalog.write_text(source, encoding='utf-8')
        (self.root / 'assets/songs/Fiesta/Other.mp3').unlink()
        response = self.client.post('/api/bingo/maintenance', data={
            'kind': 'songs', 'action': 'upload', 'folder': 'Fiesta', 'name': 'Other.mp3',
            'file': (io.BytesIO(b'new audio'), 'Other.mp3'),
        })
        self.assertEqual(response.status_code, 200)
        updated = self.catalog.read_text(encoding='utf-8')
        self.assertIn('sourceSongs.push({ file: "Fiesta/Other.mp3",', updated)
        self.assertIn('"Fiesta/Other.mp3": 18', updated)
        self.assertEqual(self.post('delete', folder='Fiesta', name='Other.mp3').status_code, 200)
        self.assertNotIn('Fiesta/Other.mp3', self.catalog.read_text(encoding='utf-8'))

    def test_sponsors_and_security_guards(self):
        self.assertEqual(self.post('folder-delete', kind='sponsors', folder='estandar').status_code, 400)
        self.assertEqual(self.post('folder-rename', kind='sponsors', folder='estandar', newName='X').status_code, 400)
        self.assertEqual(self.post('delete', kind='sponsors', folder='Otros', name='logo.png').status_code, 200)
        item = self.state('sponsors')['trash'][0]
        self.assertEqual(self.client.get(f"/bingo-trash/{item['id']}/manifest.json").status_code, 404)
        self.assertEqual(self.post('restore', kind='sponsors', trashId=item['id']).status_code, 200)
        self.assertEqual((self.root / 'assets/img/Otros/logo.png').read_bytes(), b'logo')
        self.assertEqual(self.post('folder-create', folder='../escape').status_code, 400)
        self.assertEqual(self.post('delete', folder='Fiesta', name='../../js/songs.js').status_code, 400)
        self.assertEqual(app.test_client().get('/api/bingo/maintenance?kind=songs').status_code, 401)
        self.assertEqual(self.client.post('/api/bingo/maintenance', json={}, headers={'Origin': 'https://other.example'}).status_code, 403)
        self.assertEqual(self.client.get('/bingo-trash/test/manifest.json').status_code, 404)

    def test_active_download_and_catalog_failure_leave_files_unchanged(self):
        with bingo_creator.lock:
            previous = bingo_creator.job
            bingo_creator.job = {'status': 'running'}
        try:
            self.assertEqual(self.post('delete', folder='Fiesta', name='Other.mp3').status_code, 409)
        finally:
            with bingo_creator.lock:
                bingo_creator.job = previous
        before = self.catalog.read_bytes()
        with patch('bingo_maintenance._atomic_write', side_effect=PermissionError('denied')):
            with self.assertLogs(app.logger, level='ERROR'):
                response = self.post('delete', folder='Fiesta', name='Other.mp3')
        self.assertEqual(response.status_code, 500)
        self.assertTrue((self.root / 'assets/songs/Fiesta/Other.mp3').exists())
        self.assertEqual(self.catalog.read_bytes(), before)
        self.assertEqual(self.state()['trash'], [])

    def test_unsupported_catalog_format_fails_without_modifying_media(self):
        source = self.catalog.read_text(encoding='utf-8')
        self.catalog.write_text(source.replace('"Fiesta/Other.mp3"', "'Fiesta/Other.mp3'"), encoding='utf-8')
        response = self.post('delete', folder='Fiesta', name='Other.mp3')
        self.assertEqual(response.status_code, 400)
        self.assertIn('formato', response.get_json()['error'])
        self.assertTrue((self.root / 'assets/songs/Fiesta/Other.mp3').exists())
        self.assertEqual(self.state()['trash'], [])


if __name__ == '__main__':
    unittest.main()
