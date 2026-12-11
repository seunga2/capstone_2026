"""Keep the original controls and model API contract during Streamlit hosting."""
import json
from pathlib import Path
import re
import unittest
from unittest.mock import Mock, patch

from starlette.requests import Request
import streamlit_dashboard as dashboard
from streamlit_server import api


def request(path, method='GET', body=b'', content_type='application/json', origin=None, length=None):
    headers = [(b'host', b'127.0.0.1:8765'), (b'content-type', content_type.encode()),
               (b'content-length', str(len(body) if length is None else length).encode())]
    if origin:
        headers.append((b'origin', origin.encode()))
    async def receive():
        return {'type': 'http.request', 'body': body, 'more_body': False}
    return Request({'type': 'http', 'method': method, 'path': '/api/'+path, 'path_params': {'path': path},
                    'headers': headers, 'server': ('127.0.0.1', 8765), 'query_string': b'', 'scheme': 'http'}, receive)


class OriginalDashboardTest(unittest.TestCase):
    def test_all_original_ids_tools_and_interactions_are_preserved(self):
        root = Path(__file__).resolve().parent / 'web'
        original = (root/'index.html').read_text(encoding='utf-8')
        self.assertEqual(set(re.findall(r'id="([^"]+)"', original)), set(re.findall(r'id="([^"]+)"', dashboard.HTML)))
        for key in ('boundary', 'entry_direction', 'queue_start', '5', '10', '15'):
            self.assertIn(f'data-tool="{key}"', dashboard.HTML)
        self.assertIn((root/'app.js').read_text(encoding='utf-8'), dashboard.JS)
        expected_css = (root/'style.css').read_text(encoding='utf-8').replace(':root', ':host').replace('body{', '.queue-body{')
        self.assertEqual(dashboard.CSS, expected_css)


class ApiTest(unittest.IsolatedAsyncioTestCase):
    async def test_existing_job_options_and_runtime_updates_are_forwarded(self):
        backend = Mock()
        backend.start.return_value = {'id': 'job', 'status': 'starting'}
        backend.update_calibration.return_value = {'requested_revision': 1}
        calibration = {'lines': {}}
        with patch('streamlit_server.service', return_value=backend):
            body = json.dumps({'calibration': calibration, 'demonstration': True, 'loop': False,
                               'max_seconds': 8, 'start_seconds': 4}).encode()
            result = await api(request('jobs', 'POST', body))
            self.assertEqual(result.status_code, 202)
            backend.start.assert_called_once_with(calibration, 8, True, False, start_seconds=4)
            body = json.dumps({'calibration': calibration, 'expected_revision': 0}).encode()
            result = await api(request('jobs/job/calibration', 'POST', body))
            self.assertEqual(result.status_code, 202)
            backend.update_calibration.assert_called_once_with('job', calibration, 0)

    async def test_upload_is_forwarded_once_with_exact_bytes(self):
        backend = Mock()
        received = []
        def consume(handle, length, key, name):
            received.append(handle.read())
            return {'registered': True}
        backend.upload_source.side_effect = consume
        with patch('streamlit_server.service', return_value=backend):
            result = await api(request('sources/upload', 'POST', b'video-bytes', 'application/octet-stream'))
        self.assertEqual(result.status_code, 201)
        self.assertEqual(received, [b'video-bytes'])
        backend.upload_source.assert_called_once()

    async def test_cross_origin_and_wrong_body_lengths_are_rejected(self):
        backend = Mock()
        with patch('streamlit_server.service', return_value=backend):
            result = await api(request('jobs', 'POST', b'{}', origin='https://example.com'))
            self.assertEqual(result.status_code, 403)
            result = await api(request('jobs', 'POST', b'{}', length=3))
            self.assertEqual(result.status_code, 400)
            result = await api(request('sources/upload', 'POST', b'abc', 'application/octet-stream', length=4))
            self.assertEqual(result.status_code, 400)
        backend.start.assert_not_called()
        backend.upload_source.assert_not_called()

    async def test_status_stream_stop_and_csv_routes_match_the_original(self):
        backend = Mock()
        backend.snapshot.return_value = {'id': 'job', 'status': 'running'}
        backend.start_stream.return_value = {'id': 'stream'}
        backend.stop.return_value = {'id': 'job', 'status': 'stopping'}
        backend.csv_file.return_value = Path(__file__).resolve().parent / 'test_fixtures' / 'example.csv'
        with patch('streamlit_server.service', return_value=backend):
            self.assertEqual((await api(request('jobs/job'))).status_code, 200)
            body = json.dumps({'url': 'rtsp://example.invalid/live', 'calibration': {}}).encode()
            self.assertEqual((await api(request('streams', 'POST', body))).status_code, 202)
            backend.start_stream.assert_called_once_with('rtsp://example.invalid/live', {}, None)
            self.assertEqual((await api(request('jobs/job/stop', 'POST', b'{}'))).status_code, 200)
            result = await api(request('jobs/job/csv/example.csv'))
            self.assertEqual(result.headers['cache-control'], 'no-store')
            backend.csv_file.assert_called_once_with('job', 'example.csv')


if __name__ == '__main__':
    unittest.main()
