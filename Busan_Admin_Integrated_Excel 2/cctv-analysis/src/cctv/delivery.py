"""Durable delivery-only outbox. No prediction model or external client is built in."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import queue
from .excel_storage import transaction
import threading
import time
from typing import Protocol


class Receiver(Protocol):
    def send(self, envelope: dict) -> dict:
        """Return {record_id, acknowledged: True}; this is NOT a prediction result.

        Future clients must set their own bounded I/O timeout and deduplicate by
        record_id. Receipt may be lost after acceptance; retries can be duplicates.
        """


class MockReceiver:
    def __init__(self, path, delay_s=0):
        self.path = Path(path)
        self.delay_s = delay_s

    def send(self, envelope):
        if self.delay_s:
            # Only the delivery worker waits. Analysis never sleeps for video time.
            threading.Event().wait(self.delay_s)
        received = {'record_id': envelope['record_id'],
                    'received_at': datetime.now(timezone.utc).isoformat(),
                    'delivery_acknowledged': True, 'prediction_performed': False,
                    'envelope': envelope}
        with self.path.open('a', encoding='utf-8', newline='') as f:
            f.write(json.dumps(received, ensure_ascii=False) + '\n')
            f.flush()
            os.fsync(f.fileno())
        return {'record_id': envelope['record_id'], 'acknowledged': True}


class _WorkerLock:
    """OS lock is automatically released on process exit, including crashes."""
    def __init__(self, path):
        self.file = Path(path).open('a+b')
        self.file.seek(0)
        if not self.file.read(1):
            self.file.write(b'0')
            self.file.flush()
        self.file.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.file.close()
            raise RuntimeError('An outbox worker already owns this outbox; retry after it exits.')

    def close(self):
        self.file.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(self.file.fileno(), fcntl.LOCK_UN)
        self.file.close()


class DeliveryWorker:
    """Excel is the durable outbox; receiver calls run outside file locks."""
    def __init__(self, path, options, receiver=None, retry_failed=False):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.options = dict(options)
        self.lock = _WorkerLock(self.path.with_suffix('.worker.lock'))
        try:
            now = time.time()
            with transaction(self.path) as tables:
                tables.setdefault('records', [])
                tables.setdefault('attempts', [])
                for attempt in tables['attempts']:
                    if attempt.get('finished_at') is None:
                        attempt.update(finished_at=now, error='interrupted_before_local_ack')
                for row in tables['records']:
                    if row['status'] == 'inflight':
                        row.update(status='pending', next_attempt_at=now)
                    if row['status'] == 'pending' and row['cycle_attempts'] >= options['max_attempts']:
                        row['status'] = 'failed'
                    if retry_failed and row['status'] == 'failed':
                        row.update(status='pending', cycle_attempts=0, next_attempt_at=now)
        except BaseException:
            self.lock.close()
            raise
        self.receiver = receiver if receiver is not None else MockReceiver(
            self.path.parent / 'mock_received.jsonl', options['mock_delay_s'])
        self.signals = queue.Queue(maxsize=options['queue_capacity'])
        self.closing = threading.Event()
        self.deadline = None
        self.session_started = time.time()
        self.max_memory_queue_depth = 0
        self.queue_full_events = 0
        self.max_pending_records = self._pending()
        self.error = None
        self.closed = False
        self.final_stats = None
        self.thread = threading.Thread(target=self._loop, name='cctv-outbox', daemon=True)
        self.thread.start()

    def _pending(self):
        with transaction(self.path) as tables:
            return sum(row['status'] in ('pending', 'inflight') for row in tables['records'])

    def enqueue(self, serialized_envelope):
        if self.closed:
            raise RuntimeError('Outbox is already closed.')
        envelope = json.loads(serialized_envelope)
        rid = envelope['record_id']
        with transaction(self.path) as tables:
            existing = next((row for row in tables['records'] if row['record_id'] == rid), None)
            if existing:
                if existing['envelope'] != serialized_envelope:
                    raise ValueError('Same record_id was reused with different content.')
                return False
            now = time.time()
            tables['records'].append(dict(seq=len(tables['records']) + 1, record_id=rid,
                envelope=serialized_envelope, status='pending', attempts=0, cycle_attempts=0,
                created_at=now, next_attempt_at=now, acknowledged_at=None, last_error=None))
            pending = sum(row['status'] in ('pending', 'inflight') for row in tables['records'])
        self.max_pending_records = max(self.max_pending_records, pending)
        try:
            self.signals.put_nowait(rid)
            self.max_memory_queue_depth = max(self.max_memory_queue_depth, self.signals.qsize())
        except queue.Full:
            self.queue_full_events += 1
        return True

    def _claim(self):
        with transaction(self.path) as tables:
            row = next((row for row in tables['records'] if row['status'] == 'pending'
                and row['cycle_attempts'] < self.options['max_attempts'] and row['next_attempt_at'] <= time.time()), None)
            if row is None:
                return None
            before = dict(row)
            row.update(status='inflight', attempts=row['attempts'] + 1, cycle_attempts=row['cycle_attempts'] + 1)
            tables['attempts'].append(dict(record_id=row['record_id'], number=row['attempts'],
                started_at=time.time(), finished_at=None, acknowledged=0, error=None))
            return before

    def _send(self, row):
        rid, error = row['record_id'], None
        try:
            receipt = self.receiver.send(json.loads(row['envelope']))
            if not isinstance(receipt, dict) or receipt.get('acknowledged') is not True or receipt.get('record_id') != rid:
                raise ValueError('Receiver did not confirm this record_id.')
        except Exception as exc:
            error = f'{type(exc).__name__}: {exc}'
        now = time.time()
        with transaction(self.path) as tables:
            attempt = next(a for a in tables['attempts'] if a['record_id'] == rid and a['number'] == row['attempts'] + 1)
            attempt.update(finished_at=now, acknowledged=int(error is None), error=error)
            current = next(r for r in tables['records'] if r['record_id'] == rid)
            if error is None:
                current.update(status='acknowledged', acknowledged_at=now, last_error=None)
            else:
                current.update(status='failed' if row['cycle_attempts'] + 1 >= self.options['max_attempts'] else 'pending',
                    next_attempt_at=now + self.options['retry_delay_s'], last_error=error)

    def _loop(self):
        try:
            while True:
                if self.closing.is_set() and (time.monotonic() >= self.deadline or self._pending() == 0):
                    break
                try:
                    self.signals.get_nowait()
                except queue.Empty:
                    pass
                row = self._claim()
                if row:
                    self._send(row)
                else:
                    try:
                        self.signals.get(timeout=.02)
                    except queue.Empty:
                        pass
        except BaseException as exc:
            self.error = f'{type(exc).__name__}: {exc}'
        finally:
            self.lock.close()

    def stats(self):
        if self.final_stats is not None:
            return dict(self.final_stats)
        from collections import Counter
        with transaction(self.path) as tables:
            rows, attempt_rows = tables['records'], tables['attempts']
        counts = Counter(row['status'] for row in rows)
        attempts = {'n': len(attempt_rows), 'ack': sum(a['acknowledged'] for a in attempt_rows),
            'failures': sum(a.get('finished_at') is not None and not a['acknowledged'] for a in attempt_rows)}
        waits = [row['acknowledged_at'] - row['created_at'] for row in rows if row.get('acknowledged_at') is not None]
        delays = {'maximum': max(waits) if waits else None, 'average': sum(waits) / len(waits) if waits else None}
        unacked = [row['created_at'] for row in rows if row['status'] in ('pending', 'inflight', 'failed')]
        oldest = min(unacked) if unacked else None
        attempted_records = sum(row['attempts'] > 0 for row in rows)
        return {'outbox': str(self.path), 'attempts': attempts['n'], 'confirmed_attempts': attempts['ack'] or 0,
                'attempted_records': attempted_records,
                'failed_attempts': attempts['failures'] or 0, 'acknowledged': counts.get('acknowledged', 0),
                'pending': counts.get('pending', 0), 'inflight': counts.get('inflight', 0), 'failed': counts.get('failed', 0),
                'unacknowledged': sum(counts.get(k, 0) for k in ('pending', 'inflight', 'failed')),
                'records': sum(counts.values()), 'max_pending_records': self.max_pending_records,
                'max_memory_queue_depth': self.max_memory_queue_depth, 'queue_capacity': self.options['queue_capacity'],
                'queue_full_events': self.queue_full_events,
                'max_delivery_delay_s': max(0, delays['maximum']) if delays['maximum'] is not None else None,
                'mean_delivery_delay_s': max(0, delays['average']) if delays['average'] is not None else None,
                'oldest_unacknowledged_age_s': max(0, time.time() - oldest) if oldest is not None else 0,
                'worker_alive': self.thread.is_alive(), 'worker_error': self.error,
                'prediction_performed': False}

    def close(self):
        if not self.closed:
            self.closed = True
            self.deadline = time.monotonic() + self.options['shutdown_timeout_s']
            self.closing.set()
            self.thread.join(timeout=self.options['shutdown_timeout_s'])
            self.final_stats = self.stats()
        return self.stats()
