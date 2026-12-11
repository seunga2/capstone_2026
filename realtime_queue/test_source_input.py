import ast
import copy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from source_input import (SourceClock, configure_resolution, configure_source,
                          resolve_source, validate_camera)


class SourceInputTest(unittest.TestCase):
    def test_sources_keep_calibration_and_continuity_separate(self):
        ast.parse(Path(__file__).with_name('run_model.py').read_text(encoding='utf-8-sig'))
        with tempfile.TemporaryDirectory() as folder:
            first = Path(folder) / 'first.mp4'
            second = Path(folder) / 'second.mp4'
            first.write_bytes(b'first-camera')
            second.write_bytes(b'second-camera')
            _, key_a, live_a = resolve_source(first)
            _, key_b, live_b = resolve_source(second)
            self.assertFalse(live_a or live_b)
            self.assertNotEqual(key_a, key_b)
            camera = {'video_sha256': key_a}
            validate_camera(camera, key_a, False)
            with self.assertRaises(ValueError):
                validate_camera(camera, key_b, False)
            config = {'discontinuity_frames': [261, 565, 619],
                      'reference_size': [1280, 720]}
            original = copy.deepcopy(config)
            configure_source(config, key_a, key_a)
            self.assertEqual(config, original)
            configure_source(config, key_b, key_a)
            self.assertEqual(config['discontinuity_frames'], [])
            image = SimpleNamespace(shape=(480, 640, 3))
            with self.assertRaises(ValueError):
                configure_resolution(config, image, True)
            configure_resolution(config, image, False)
            self.assertEqual(config['reference_size'], [640, 480])
            url = 'rtsp://user:secret@example.test/live'
            _, stream_key, live = resolve_source(url)
            self.assertTrue(live)
            self.assertNotIn('secret', stream_key)
            validate_camera({'source_key': stream_key}, stream_key, True)
            with self.assertRaises(ValueError):
                validate_camera(camera, stream_key, True)
            clock = SourceClock(False, 24)
            self.assertEqual(clock.timestamp(1, 100, 0), 0)
            # A later clip frame remains processable after the former 60s cap.
            self.assertEqual(clock.timestamp(2, 165, 0), 65)
            with self.assertRaises(ValueError):
                clock.timestamp(3, 164, 0)
            with self.assertRaises(ValueError):
                SourceClock(False, 24).timestamp(1, None, 0)
            live_clock = SourceClock(True, 24)
            self.assertEqual(live_clock.timestamp(1, None, 0), 0)
            self.assertEqual(live_clock.timestamp(2, -100, .1), .1)
            with self.assertRaises(ValueError):
                SourceClock(False, 0)

    def test_preview_window_jumps_near_start_with_continuous_time(self):
        try:
            import av
        except ImportError:
            self.skipTest('PyAV is required')
        from run_model import seek_frames
        clip = Path(__file__).with_name('test_fixtures') / 'kakao_31s.mp4'
        with av.open(str(clip)) as container:
            stream = container.streams.video[0]
            fps = float(stream.average_rate)
            decoder = enumerate(container.decode(video=0), 1)
            first_i, first = next(decoder)
            frames = seek_frames(container, stream, first, 25, fps)
            self.assertIsNotNone(frames)
            clock = SourceClock(False, fps)
            clock.timestamp(first_i, float(first.pts * first.time_base), 0)
            times = []
            for index, frame in frames:
                t = clock.timestamp(index, float(frame.pts * frame.time_base), 0)
                self.assertAlmostEqual(index, 1 + round(t * fps))
                times.append(t)
                if t >= 25:
                    break
        # Decoding resumes at a keyframe shortly before the window, not at 0 s.
        self.assertGreater(times[0], 15)
        self.assertLessEqual(times[0], 25)
        self.assertGreaterEqual(times[-1], 25)


if __name__ == '__main__':
    unittest.main()
