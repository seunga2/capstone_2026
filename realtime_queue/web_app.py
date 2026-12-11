"""Local calibration UI and model-job API. Run: python web_app.py."""
import argparse
import json
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit,unquote,quote
from analysis_service import AnalysisService, MAX_UPLOAD_BYTES, UPLOAD_EXTENSIONS, upload_limit_label

WEB_ROOT = Path(__file__).resolve().parent / 'web'
ASSETS = {'/': 'index.html', '/index.html': 'index.html',
          '/app.js': 'app.js', '/style.css': 'style.css'}


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WEB_ROOT), **kwargs)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path=='/api/limits':
            self.json_response(200,{'max_upload_bytes':MAX_UPLOAD_BYTES,'max_upload_label':upload_limit_label(),'extensions':list(UPLOAD_EXTENSIONS)});return
        if path.startswith('/api/sources/'):
            self.json_response(200,{'registered':self.server.analysis_service.source_registered(path.removeprefix('/api/sources/'))});return
        if path.startswith('/api/jobs/'):
            if '/csv/' in path:
                identity,name=path.removeprefix('/api/jobs/').split('/csv/',1)
                try:
                    target=self.server.analysis_service.csv_file(identity,unquote(name))
                    data=target.read_bytes()
                    self.send_response(200);self.send_header('Content-Type','text/csv; charset=utf-8')
                    # The file grows during a run; a cached early copy would look empty.
                    self.send_header('Cache-Control','no-store')
                    self.send_header('Content-Disposition',"attachment; filename*=UTF-8''"+quote(target.name))
                    self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
                except (KeyError,FileNotFoundError):self.json_response(404,{'error':'CSV file not found'})
                except ValueError as error:self.json_response(400,{'error':str(error)})
                return
            identity=path.removeprefix('/api/jobs/')
            try:self.json_response(200,self.server.analysis_service.snapshot(identity))
            except KeyError:self.json_response(404,{'error':'Job not found'})
            return
        if path not in ASSETS:
            self.send_error(404)
            return
        self.path = '/' + ASSETS[path]
        super().do_GET()

    def json_response(self,status,payload):
        data=json.dumps(payload,ensure_ascii=False).encode('utf-8')
        self.send_response(status);self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)

    def do_POST(self):
        host=self.headers.get('Host','')
        allowed={f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}'}
        origin=self.headers.get('Origin')
        if host not in allowed or (origin is not None and origin not in {'http://'+item for item in allowed}):
            self.json_response(403,{'error':'Local same-origin request required'});return
        if urlsplit(self.path).path=='/api/sources/upload':
            try:
                if self.headers.get_content_type()!='application/octet-stream':raise ValueError('Binary video upload required')
                self.connection.settimeout(30)
                result=self.server.analysis_service.upload_source(self.rfile,int(self.headers.get('Content-Length','0')),
                    self.headers.get('X-Video-Sha256',''),unquote(self.headers.get('X-Video-Name','')))
                self.json_response(201,result)
            except (ValueError,OSError) as error:self.json_response(400,{'error':str(error)})
            return
        if self.headers.get_content_type()!='application/json':
            self.json_response(415,{'error':'JSON request required'});return
        try:
            length=int(self.headers.get('Content-Length','0'))
            if not 0<length<=1024*1024:raise ValueError('JSON body must be 1 byte to 1MB')
            body=json.loads(self.rfile.read(length))
            if not isinstance(body,dict):raise ValueError('JSON body must be an object')
            path=urlsplit(self.path).path
            if path=='/api/jobs':
                job=self.server.analysis_service.start(body.get('calibration'),body.get('max_seconds'),body.get('demonstration',False),body.get('loop',False),start_seconds=body.get('start_seconds'))
                self.json_response(202,job)
            elif path=='/api/streams':
                self.json_response(202,self.server.analysis_service.start_stream(body.get('url'),body.get('calibration'),body.get('max_seconds')))
            elif path.startswith('/api/jobs/') and path.endswith('/calibration'):
                identity=path[len('/api/jobs/'):-len('/calibration')]
                self.json_response(202,self.server.analysis_service.update_calibration(identity,body.get('calibration'),body.get('expected_revision')))
            elif path.startswith('/api/jobs/') and path.endswith('/stop'):
                identity=path[len('/api/jobs/'):-len('/stop')]
                self.json_response(200,self.server.analysis_service.stop(identity))
            else:self.json_response(404,{'error':'API route not found'})
        except (ValueError,UnicodeDecodeError) as error:self.json_response(400,{'error':str(error)})
        except RuntimeError as error:self.json_response(409,{'error':str(error)})
        except KeyError:self.json_response(404,{'error':'Job not found'})

    def do_HEAD(self):
        if urlsplit(self.path).path not in ASSETS:
            self.send_error(404)
            return
        self.path = '/' + ASSETS[urlsplit(self.path).path]
        super().do_HEAD()

    def end_headers(self):
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy',
                         "default-src 'self'; media-src 'self' blob:; img-src 'self' data:; "
                         "style-src 'self' 'unsafe-inline'; object-src 'none'; "
                         "base-uri 'none'; frame-ancestors 'none'")
        super().end_headers()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8875)
    args = parser.parse_args()
    server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    server.analysis_service=AnalysisService()
    print(f'Local: http://127.0.0.1:{server.server_port}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.analysis_service.close()
        server.server_close()


if __name__ == '__main__':
    main()
