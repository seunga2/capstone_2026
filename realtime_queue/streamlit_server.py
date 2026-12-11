"""Same-origin model API alongside the original dashboard in Streamlit."""
from contextlib import asynccontextmanager
from functools import lru_cache
import json
from pathlib import Path
from tempfile import SpooledTemporaryFile
from urllib.parse import unquote

import streamlit as st
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, RedirectResponse
from starlette.routing import Route

from analysis_service import AnalysisService, MAX_UPLOAD_BYTES, UPLOAD_EXTENSIONS, upload_limit_label

ROOT = Path(__file__).resolve().parent
HEADERS = {'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'}


@lru_cache(maxsize=1)
def service():
    return AnalysisService(ROOT / 'analysis_jobs' / 'streamlit')


def response(status, payload):
    return JSONResponse(payload, status_code=status, headers=HEADERS)


async def upload(request, backend):
    if request.headers.get('content-type', '').split(';')[0] != 'application/octet-stream':
        raise ValueError('Binary video upload required')
    length = int(request.headers.get('content-length', '0'))
    if not 0 < length <= MAX_UPLOAD_BYTES:
        raise ValueError('Video must be 1 byte to ' + upload_limit_label())
    directory = ROOT / 'uploads'
    directory.mkdir(exist_ok=True)
    # Large videos are spooled to disk, not duplicated as a whole bytes object.
    with SpooledTemporaryFile(max_size=1024*1024, dir=str(directory)) as handle:
        received = 0
        async for chunk in request.stream():
            received += len(chunk)
            if received > length:
                raise ValueError('Video upload length differs')
            await run_in_threadpool(handle.write, chunk)
        if received != length:
            raise ValueError('Video upload ended early')
        handle.seek(0)
        result = await run_in_threadpool(backend.upload_source, handle, length,
                                         request.headers.get('x-video-sha256', ''),
                                         unquote(request.headers.get('x-video-name', '')))
    return response(201, result)


async def api(request: Request):
    path = request.path_params['path']
    backend = service()
    if request.method == 'POST':
        port = request.scope['server'][1]
        allowed = {f'127.0.0.1:{port}', f'localhost:{port}'}
        if request.headers.get('host') not in allowed or request.headers.get('origin') not in ({None} | {'http://' + host for host in allowed}):
            return response(403, {'error': 'Local same-origin request required'})
    try:
        if request.method == 'GET':
            if path == 'limits':
                return response(200, {'max_upload_bytes': MAX_UPLOAD_BYTES, 'max_upload_label': upload_limit_label(),
                                       'extensions': list(UPLOAD_EXTENSIONS)})
            if path.startswith('sources/'):
                registered = await run_in_threadpool(backend.source_registered, path.removeprefix('sources/'))
                return response(200, {'registered': registered})
            if path.startswith('jobs/'):
                identity = path.removeprefix('jobs/')
                if '/csv/' in identity:
                    identity, name = identity.split('/csv/', 1)
                    target = await run_in_threadpool(backend.csv_file, identity, unquote(name))
                    return FileResponse(target, media_type='text/csv; charset=utf-8', filename=target.name, headers=HEADERS)
                return response(200, await run_in_threadpool(backend.snapshot, identity))
        else:
            if path == 'sources/upload':
                return await upload(request, backend)
            if request.headers.get('content-type', '').split(';')[0] != 'application/json':
                return response(415, {'error': 'JSON request required'})
            length = int(request.headers.get('content-length', '0'))
            if not 0 < length <= 1024*1024:
                raise ValueError('JSON body must be 1 byte to 1MB')
            chunks = []
            received = 0
            async for chunk in request.stream():
                received += len(chunk)
                if received > length:
                    raise ValueError('JSON body length differs')
                chunks.append(chunk)
            if received != length:
                raise ValueError('JSON body length differs')
            body = json.loads(b''.join(chunks))
            if not isinstance(body, dict):
                raise ValueError('JSON body must be an object')
            if path == 'jobs':
                job = await run_in_threadpool(backend.start, body.get('calibration'), body.get('max_seconds'),
                                              body.get('demonstration', False), body.get('loop', False),
                                              start_seconds=body.get('start_seconds'))
                return response(202, job)
            if path == 'streams':
                job = await run_in_threadpool(backend.start_stream, body.get('url'), body.get('calibration'), body.get('max_seconds'))
                return response(202, job)
            if path.startswith('jobs/') and path.endswith('/calibration'):
                identity = path[len('jobs/'):-len('/calibration')]
                return response(202, await run_in_threadpool(backend.update_calibration, identity,
                                                             body.get('calibration'), body.get('expected_revision')))
            if path.startswith('jobs/') and path.endswith('/stop'):
                identity = path[len('jobs/'):-len('/stop')]
                return response(200, await run_in_threadpool(backend.stop, identity))
        return response(404, {'error': 'API route not found'})
    except (ValueError, UnicodeDecodeError) as error:
        return response(400, {'error': str(error)})
    except (KeyError, FileNotFoundError):
        return response(404, {'error': 'Job or file not found'})
    except OSError as error:
        return response(400, {'error': str(error)})
    except RuntimeError as error:
        return response(409, {'error': str(error)})


@asynccontextmanager
async def lifespan(app):
    try:
        yield
    finally:
        await run_in_threadpool(service().close)
        service.cache_clear()


class OriginalDashboardView(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        # Streamlit's supported embed mode removes its extra toolbar around the
        # existing full-page dashboard, without patching private DOM selectors.
        if request.url.path == '/' and request.query_params.get('embed') != 'true':
            return RedirectResponse(str(request.url.include_query_params(embed='true')))
        return await call_next(request)


app = st.App(str(ROOT / 'streamlit_app.py'), routes=[Route('/api/{path:path}', api, methods=['GET', 'POST'])],
             middleware=[Middleware(OriginalDashboardView)], lifespan=lifespan)
