"""Regression checks for source binding and the Streamlit calibration workflow."""
import copy
import json
from pathlib import Path
import unittest

from streamlit.testing.v1 import AppTest
from streamlit_support import import_calibration, new_calibration, replace_lines

ROOT = Path(__file__).resolve().parent


class CalibrationTest(unittest.TestCase):
    def test_import_handles_optional_distance_setting_and_rejects_non_objects(self):
        current = new_calibration('a'*64, 'a.mp4', [100, 100])
        incoming = copy.deepcopy(current)
        incoming.pop('distance_setting')
        self.assertEqual(import_calibration(incoming, current)['distance_setting'], current['distance_setting'])
        with self.assertRaises(ValueError):
            import_calibration('[]', current)

    def test_import_rejects_another_source_without_changing_current_lines(self):
        current = new_calibration('a'*64, 'a.mp4', [100, 100])
        foreign = new_calibration('b'*64, 'b.mp4', [100, 100])
        with self.assertRaises(ValueError):
            import_calibration(json.dumps(foreign), current)
        self.assertEqual(current['lines'], {})

    def test_invalid_line_cannot_mutate_saved_calibration(self):
        current = new_calibration('a'*64, 'a.mp4', [100, 100])
        original = copy.deepcopy(current)
        with self.assertRaises(ValueError):
            replace_lines(current, {'boundary': [[0, 0], [101, 50]]})
        self.assertEqual(current, original)


class DashboardTest(unittest.TestCase):
    def test_load_sample_keeps_saved_lines_and_does_not_start_inference(self):
        app = AppTest.from_file(str(ROOT/'streamlit_app.py'), default_timeout=20).run()
        self.assertFalse(app.exception)
        app.button(key='load_sample').click().run()
        self.assertFalse(app.exception)
        expected = json.loads((ROOT/'samples/video2.camera.json').read_text(encoding='utf-8'))
        self.assertEqual(app.session_state.draft['lines'], expected['lines'])
        self.assertIsNone(app.session_state.job_id)
        app.segmented_control(key='view').set_value('기준선 설정').run()
        self.assertFalse(app.exception)
        app.button(key='FormSubmitter:coordinate_form-좌표 적용').click().run()
        self.assertFalse(app.exception)
        self.assertIsNone(app.session_state.job_id)


if __name__ == '__main__':
    unittest.main()
