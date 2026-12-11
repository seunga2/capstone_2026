"""Media and calibration helpers for the Streamlit dashboard."""
import copy
import hashlib
import io
import json
from pathlib import Path

import av
from PIL import Image, ImageDraw

from calibration_bridge import normalize_web_calibration

ROOT = Path(__file__).resolve().parent
LINE_LABELS = {'boundary': '입퇴장 판별선', 'entry_direction': '입장 방향',
               'queue_start': '대기 시작선 · 0m', '5': '거리선 1', '10': '거리선 2', '15': '거리선 3'}
COLORS = {'boundary': '#ff7878', 'entry_direction': '#54dec2', 'queue_start': '#ffffff',
          '5': '#ffce66', '10': '#71b8ff', '15': '#d3a0ff'}


def fingerprint(path):
    with Path(path).open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def media_frame(source, seconds=0.0, live=False):
    """Decode only the selected keyframe window; close the decoder on every call."""
    with av.open(str(source), mode='r', timeout=(8.0, 8.0) if live else None) as container:
        stream = container.streams.video[0]
        fps = float(stream.average_rate or 24)
        duration = float(stream.duration * stream.time_base) if stream.duration else 0.0
        if seconds > 0 and stream.time_base:
            container.seek(int(seconds / stream.time_base) + (stream.start_time or 0), stream=stream)
        for frame in container.decode(video=0):
            timestamp = float((frame.pts - (stream.start_time or 0)) * stream.time_base) if frame.pts is not None else seconds
            if timestamp + 0.5 / fps < seconds:
                continue
            image = frame.to_image()
            buffer = io.BytesIO()
            image.save(buffer, format='JPEG', quality=85)
            return buffer.getvalue(), [image.width, image.height], duration
    raise ValueError('영상 프레임을 읽을 수 없습니다.')


def new_calibration(key, name, size, live=False):
    return {'schema_version': 2, 'coordinate_space': 'source_pixels',
            'source_key' if live else 'video_sha256': key, 'source_name': name,
            'reference_size': size, 'lines': {}, 'include_internal_wait': False,
            'initial_inside': None, 'available_stalls': None, 'average_stall_use_s': None,
            'distance_setting': {'mode': 'measured', 'reference': 'queue_start', 'origin_m': 0,
                                 'units': 'm', 'values': {'5': 5, '10': 10, '15': 15},
                                 'auto_generated_lines': []}, 'csv_export': {'enabled': False}}


def import_calibration(data, current):
    draft = json.loads(data) if isinstance(data, (str, bytes)) else copy.deepcopy(data)
    if not isinstance(draft, dict):
        raise ValueError('설정 JSON은 객체 형식이어야 합니다.')
    identity = 'source_key' if 'source_key' in current else 'video_sha256'
    if draft.get(identity) != current.get(identity) or draft.get('reference_size') != current['reference_size']:
        raise ValueError('현재 영상과 설정 파일의 영상 ID 또는 해상도가 다릅니다.')
    if draft.get('distance_setting') is None:
        draft['distance_setting'] = copy.deepcopy(current['distance_setting'])
    normalize_web_calibration(draft, allow_incomplete=True)
    return draft


def replace_lines(draft, lines, generated=None):
    candidate = copy.deepcopy(draft)
    candidate['lines'] = copy.deepcopy(lines)
    setting = candidate['distance_setting']
    setting['auto_generated_lines'] = [key for key in setting.get('auto_generated_lines', [])
                                       if key in lines and lines[key] == draft['lines'].get(key)]
    if generated is not None:
        setting['auto_generated_lines'] = generated
        if generated:
            setting.update(mode='user_defined', scale_basis='image_extent_arbitrary')
    normalize_web_calibration(candidate, allow_incomplete=True)
    return candidate


def annotated_frame(jpeg, draft, row):
    image = Image.open(io.BytesIO(jpeg)).convert('RGB')
    draw = ImageDraw.Draw(image)
    for key, pair in draft.get('lines', {}).items():
        draw.line([tuple(p) for p in pair], fill=COLORS[key], width=4)
        draw.text(tuple(pair[0]), key, fill=COLORS[key], stroke_width=2, stroke_fill='black')
    queue = (row.get('analysis') or {}).get('queue_estimate') or {}
    confirmed = set(queue.get('confirmed_track_ids') or [])
    candidates = set(queue.get('candidate_track_ids') or [])
    if queue.get('status') not in ('collecting_evidence', 'provisional_estimate'):
        candidates.clear()
    excluded = set()
    for key in ('moving_track_ids', 'disconnected_track_ids', 'pending_track_ids', 'suppressed_duplicate_track_ids'):
        excluded.update(queue.get(key) or [])
    for person in row.get('tracked_persons') or []:
        if sum(other['id'] == person['id'] for other in row['tracked_persons']) != 1:
            continue
        if person['id'] not in candidates or person['id'] in excluded:
            continue
        box = person['xyxy']
        color = '#54dec2' if person['id'] in confirmed else '#ffce66'
        draw.rectangle(box, outline=color, width=3)
        draw.text((box[0], max(0, box[1]-16)), f"ID {person['id']}", fill=color, stroke_width=2, stroke_fill='black')
    return image
