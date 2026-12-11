"""Source identity and timing, independent of decoder/model dependencies."""
import hashlib
import math
from pathlib import Path
from urllib.parse import urlsplit


def resolve_source(value):
    value = str(value)
    if value.lower().startswith(('rtsp://', 'rtsps://', 'http://', 'https://')):
        if not urlsplit(value).hostname:
            raise ValueError('Stream URL must include a host')
        # Persist an identity without exposing URL credentials in output files.
        key = 'stream:' + hashlib.sha256(value.encode('utf-8')).hexdigest()
        return value, key, True
    path = Path(value).expanduser().resolve(strict=True)
    if not path.is_file():
        raise ValueError('Source must be a video file or RTSP/HTTP(S) URL')
    with path.open('rb') as handle:
        key = hashlib.file_digest(handle, 'sha256').hexdigest()
    return str(path), key, False


def configure_source(config, source_key, original_key):
    # Cut markers belong to the original test clip, never to other cameras.
    if source_key != original_key:
        config['discontinuity_frames'] = []


def validate_camera(camera, source_key, live):
    field = 'source_key' if live else 'video_sha256'
    if camera.get(field) != source_key:
        raise ValueError('Camera configuration must bind to this source via ' + field)


def configure_resolution(config, image, calibrated):
    size = list(image.shape[:2][::-1])
    if calibrated and list(config['reference_size']) != size:
        raise ValueError('Camera reference_size differs from input; redraw calibration')
    config['reference_size'] = size


class SourceClock:
    def __init__(self, live, fps):
        self.live = live
        self.fps = float(fps)
        if not math.isfinite(self.fps) or self.fps <= 0:
            raise ValueError('Video FPS must be positive and finite')
        self.origin = None
        self.previous = None

    def timestamp(self, index, pts_s, elapsed_s):
        # Live timestamps follow reception time; file timestamps follow media PTS.
        if self.live:
            value = float(elapsed_s)
        elif pts_s is None:
            raise ValueError('File frame has no PTS; continuity cannot be verified')
        else:
            raw = float(pts_s)
            if self.origin is None:
                self.origin = raw
            value = raw - self.origin
        if not math.isfinite(value) or value < 0:
            raise ValueError('Invalid source timestamp')
        if self.previous is not None and value <= self.previous:
            raise ValueError('Source timestamp did not advance')
        self.previous = value
        return value
