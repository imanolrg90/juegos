import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from app import app
from bingo_song_starts import START_MARKER, save_song_start


class BingoSongStartsTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        os.makedirs(os.path.join(self.directory.name, 'js'))
        self.path = os.path.join(self.directory.name, 'js', 'songs.js')
        self.song = 'Halloween/Pe\u00f1a - "Luz".mp3'
        self.original = (
            'const sourceSongs = [\r\n'
            f'    {{ file: {json.dumps(self.song, ensure_ascii=False)}, title: "Luz", startTime: 3 }},\r\n'
            '    { file: "Normal/ABBA.mp3", title: "Queen" }\r\n'
            '];\r\n'
        )
        with open(self.path, 'w', encoding='utf-8', newline='') as catalog:
            catalog.write(self.original)
        self.root_patch = patch.object(app, 'root_path', self.directory.name)
        self.root_patch.start()
        self.addCleanup(self.root_patch.stop)
        self.client = app.test_client()

    def read_catalog(self):
        with open(self.path, encoding='utf-8', newline='') as catalog:
            return catalog.read()

    def saved_starts(self):
        text = self.read_catalog().replace('\r\n', '\n')
        return json.loads(text.split('const BINGO_SONG_START_TIMES = ')[1].split(';\n')[0])

    def test_saves_and_replaces_start_preserving_original_catalog(self):
        for seconds in (24.125, 45.75, 0):
            response = self.client.post('/api/bingo/song-start', json={'file': self.song, 'startTime': seconds})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.get_json(), {'file': self.song, 'startTime': seconds})
            self.assertEqual(self.saved_starts(), {self.song: seconds})
            text = self.read_catalog()
            self.assertTrue(text.startswith(self.original))
            self.assertEqual(text.replace('\r\n', '\n').count(START_MARKER), 1)
            self.assertNotIn('\n', text.replace('\r\n', ''))

    def test_other_songs_and_concurrent_saves_are_preserved(self):
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(save_song_start, self.path, self.song, 10),
                executor.submit(save_song_start, self.path, 'Normal/ABBA.mp3', 20)
            ]
            for future in futures:
                future.result()
        self.assertEqual(self.saved_starts(), {self.song: 10, 'Normal/ABBA.mp3': 20})

    def test_rounds_to_milliseconds(self):
        response = self.client.post('/api/bingo/song-start', json={'file': self.song, 'startTime': 12.34567})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()['startTime'], 12.346)
        self.assertEqual(self.saved_starts()[self.song], 12.346)

    def test_invalid_requests_do_not_modify_file(self):
        for value in (-1, True, None, '12', float('inf'), float('nan'), {}, []):
            with self.subTest(value=value):
                response = self.client.post('/api/bingo/song-start', json={'file': self.song, 'startTime': value})
                self.assertEqual(response.status_code, 400)
                self.assertEqual(self.read_catalog(), self.original)
        response = self.client.post('/api/bingo/song-start', json=[])
        self.assertEqual(response.status_code, 400)

    def test_unknown_song_and_cross_origin_are_rejected(self):
        response = self.client.post('/api/bingo/song-start', json={'file': '../app.py', 'startTime': 10})
        self.assertEqual(response.status_code, 404)
        response = self.client.post('/api/bingo/song-start', json={'file': self.song, 'startTime': 10},
                                    headers={'Origin': 'https://other.example'})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.read_catalog(), self.original)

    def test_write_failure_reports_error_and_preserves_catalog(self):
        with patch('bingo_song_starts.os.replace', side_effect=PermissionError('denied')):
            with self.assertLogs(app.logger, level='ERROR'):
                response = self.client.post('/api/bingo/song-start', json={'file': self.song, 'startTime': 10})
        self.assertEqual(response.status_code, 500)
        self.assertEqual(self.read_catalog(), self.original)
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ['songs.js'])

    def test_malformed_block_reports_error_without_overwriting(self):
        with open(self.path, 'a', encoding='utf-8') as catalog:
            catalog.write(START_MARKER + 'broken\n// END BINGO SONG START TIMES\n')
        before = self.read_catalog()
        with self.assertLogs(app.logger, level='ERROR'):
            response = self.client.post('/api/bingo/song-start', json={'file': self.song, 'startTime': 10})
        self.assertEqual(response.status_code, 500)
        self.assertEqual(self.read_catalog(), before)


class BingoRemoteStateTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        for name, value in (
            ('bingo_command_queue', []),
            ('bingo_remote_state', None),
            ('bingo_remote_state_time', 0.0),
        ):
            context = patch('app.' + name, value)
            context.start()
            self.addCleanup(context.stop)
        self.state = {
            'songId': 'session-1', 'position': 12.345, 'duration': 90.5,
            'paused': True, 'canSave': True, 'saveResult': None,
        }

    def test_publishes_state_without_changing_command_queue_protocol(self):
        self.client.post('/api/bingo/send-command', json={'cmd': 'seek:session-1:12.345'})
        response = self.client.post('/api/bingo/get-command', json=self.state)
        self.assertEqual(response.get_json()['cmd'], 'seek:session-1:12.345')
        self.assertIsNone(self.client.get('/api/bingo/get-command').get_json()['cmd'])
        response = self.client.get('/api/bingo/remote-state')
        self.assertEqual(response.get_json()['state'], self.state)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')

    def test_stale_and_invalid_state(self):
        with patch('app.time.monotonic', return_value=100):
            self.client.post('/api/bingo/get-command', json=self.state)
        with patch('app.time.monotonic', return_value=103):
            self.assertIsNone(self.client.get('/api/bingo/remote-state').get_json()['state'])
        for invalid in (None, {}, {**self.state, 'position': float('nan')},
                        {**self.state, 'paused': 'yes'}, {**self.state, 'saveResult': []}):
            with self.subTest(state=invalid):
                response = self.client.post('/api/bingo/get-command', json=invalid)
                self.assertEqual(response.status_code, 400)

    def test_publishes_save_progress_and_result(self):
        for result in (
            {'id': 'request-1', 'pending': True},
            {'id': 'request-1', 'ok': True, 'message': 'Inicio guardado.'},
            {'id': 'request-2', 'ok': False, 'message': 'No se pudo guardar.'},
        ):
            with self.subTest(result=result):
                state = {**self.state, 'saveResult': result}
                self.assertEqual(self.client.post('/api/bingo/get-command', json=state).status_code, 200)
                self.assertEqual(self.client.get('/api/bingo/remote-state').get_json()['state'], state)

    def test_publishes_and_validates_revealed_number(self):
        for result in (None, {'number': 42, 'rhyme': 'La frase del número'},
                       {'number': 42, 'rhyme': 'La frase del número',
                        'title': 'Canción', 'artist': 'Artista'}):
            with self.subTest(result=result):
                state = {**self.state, 'result': result}
                self.assertEqual(self.client.post('/api/bingo/get-command', json=state).status_code, 200)
                self.assertEqual(self.client.get('/api/bingo/remote-state').get_json()['state'], state)
        for result in ({'number': 0, 'rhyme': 'x'}, {'number': 91, 'rhyme': 'x'},
                       {'number': True, 'rhyme': 'x'}, {'number': 1, 'rhyme': 3},
                       {'number': 1, 'rhyme': 'x', 'extra': True},
                       {'number': 1, 'rhyme': 'x', 'title': 1},
                       {'number': 1, 'rhyme': 'x', 'artist': None}):
            with self.subTest(result=result):
                self.assertEqual(self.client.post('/api/bingo/get-command',
                                                  json={**self.state, 'result': result}).status_code, 400)


if __name__ == '__main__':
    unittest.main()
