"""One local-network integration check; no physical CCTV or accuracy assertion."""
import base64
import copy
import csv
import io
import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request,urlopen

import av
import cv2
import numpy as np
from analysis_service import AnalysisService,BASE
from calibration_bridge import normalize_web_calibration
from web_app import Handler


class LiveStreamTest(unittest.TestCase):
    def test_network_video_preview_runtime_lines_and_stop(self):
        sample=json.loads((BASE/'test_fixtures/kakao_31s.camera.json').read_text(encoding='utf-8-sig'))
        sample['csv_export']={'enabled':True,'restroom_id':'TOILET_A','video_id':'SIM_DISCONNECT',
            'capture_start':'2026-09-15T12:58:00+09:00','capture_time_kind':'virtual'}
        disconnect=threading.Event();pause=threading.Event()
        class Camera(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_GET(self):
                self.send_response(200)
                self.send_header('Content-Type','multipart/x-mixed-replace; boundary=frame');self.end_headers()
                try:
                    with av.open(str(BASE/'test_fixtures/kakao_31s.mp4')) as container:
                        count=0;epoch=time.monotonic()
                        for index,frame in enumerate(container.decode(video=0)):
                            if index%3:continue
                            while pause.is_set() and not disconnect.is_set():time.sleep(.05)
                            if disconnect.is_set():break
                            wait=epoch+count*.125-time.monotonic()
                            if wait>0:time.sleep(wait)
                            _,encoded=cv2.imencode('.jpg',frame.to_ndarray(format='bgr24'))
                            data=encoded.tobytes()
                            self.wfile.write(b'--frame\r\nContent-Type: image/jpeg\r\nContent-Length: '+str(len(data)).encode()+b'\r\n\r\n'+data+b'\r\n');self.wfile.flush()
                            count+=1
                except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):pass
        camera=ThreadingHTTPServer(('127.0.0.1',0),Camera)
        camera_thread=threading.Thread(target=camera.serve_forever,daemon=True);camera_thread.start()
        service=AnalysisService()
        class QuietHandler(Handler):
            def log_message(self,*args):pass
        server=ThreadingHTTPServer(('127.0.0.1',0),QuietHandler);server.analysis_service=service
        worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
        base=f'http://127.0.0.1:{server.server_port}';job=None
        def request(path,body=None):
            req=Request(base+path,data=json.dumps(body).encode() if body is not None else None,
                headers={'Content-Type':'application/json','Origin':base})
            with urlopen(req,timeout=10) as response:return json.load(response)
        def wait_for(predicate,timeout=40):
            deadline=time.monotonic()+timeout
            while time.monotonic()<deadline:
                state=request('/api/jobs/'+job['id'])
                if predicate(state):return state
                if state['status']=='failed':self.fail(state['error'])
                time.sleep(.2)
            self.fail('Timed out waiting for CCTV stream state')
        try:
            with urlopen(base+'/') as response:
                page=response.read().decode()
            self.assertIn('id="connect-stream"',page);self.assertIn('id="live-preview"',page)
            with self.assertRaises(HTTPError) as error:
                request('/api/streams',{'url':'file:///private.mp4','calibration':sample})
            self.assertEqual(error.exception.code,400)
            job=request('/api/streams',{'url':f'http://127.0.0.1:{camera.server_port}/camera','calibration':sample})
            self.assertTrue(job['source_key'].startswith('stream:'))
            state=wait_for(lambda s:s.get('preview') is not None)
            self.assertEqual(state['source_type'],'stream')
            self.assertIsNone(state['latest']['analysis']['snapshot']['entries'])
            preview=state['preview']
            image=cv2.imdecode(np.frombuffer(base64.b64decode(preview['jpeg_base64']),np.uint8),cv2.IMREAD_COLOR)
            self.assertEqual(image.shape[:2],(720,1280))
            self.assertEqual(preview['reference_size'],[1280,720])
            self.assertEqual(preview['row'],state['latest'])
            draft=copy.deepcopy(sample);draft.pop('video_sha256');draft['source_key']=job['source_key'];draft['source_name']='CCTV'
            pid=service.jobs[job['id']]['process'].pid;before=state['latest']['time_s']
            request('/api/jobs/'+job['id']+'/calibration',{'calibration':draft,'expected_revision':0})
            state=wait_for(lambda s:s.get('latest') is not None and s['latest']['calibration_revision']==1)
            self.assertGreater(state['latest']['time_s'],before)
            self.assertEqual(service.jobs[job['id']]['process'].pid,pid)
            self.assertTrue(state['latest']['analysis']['runtime_calibration']['entry_counting_active'])
            self.assertEqual(state['latest']['analysis']['calibration']['lines'],normalize_web_calibration(draft)['web_calibration']['lines'])
            pause.set()
            state=wait_for(lambda s:s.get('source_health')=='stale',timeout=10)
            self.assertEqual(state['status'],'running');self.assertGreater(state['preview_age_s'],3)
            disconnect.set();pause.clear()
            state=wait_for(lambda s:s['status']=='failed',timeout=20)
            self.assertIsNotNone(state['summary']);self.assertIsNotNone(state['summary']['source_failure'])
            self.assertEqual(state['summary']['calibration_revision'],1)
            self.assertTrue(state['csv_files'])
            saved=list(csv.reader(io.StringIO(service.csv_file(job['id'],state['csv_files'][0]['name']).read_text(encoding='utf-8-sig'))))
            self.assertIn('영상연결끊김',saved[-1][7]);self.assertIn('부분구간',saved[-1][7])
            previous_id=job['id'];previous_pid=pid
            disconnect.clear()
            job=request('/api/streams',{'url':f'http://127.0.0.1:{camera.server_port}/camera','calibration':sample})
            self.assertNotEqual(job['id'],previous_id)
            state=wait_for(lambda s:s.get('preview') is not None)
            self.assertIsNone(state['latest']['analysis']['snapshot']['entries'])
            self.assertNotEqual(service.jobs[job['id']]['process'].pid,previous_pid)
            request('/api/jobs/'+job['id']+'/calibration',{'calibration':draft,'expected_revision':0})
            state=wait_for(lambda s:s.get('latest') is not None and s['latest']['calibration_revision']==1)
            frames=service.jobs[job['id']]['folder']/'model/frames.jsonl'
            rows=[json.loads(line) for line in frames.read_text(encoding='utf-8').splitlines()]
            first=next(row for row in rows if row['calibration_revision']==1)
            self.assertEqual(first['analysis']['snapshot']['entries'],0)
            self.assertEqual(first['analysis']['snapshot']['exits'],0)
            self.assertFalse(first['analysis']['entry_exit_events'])
            # The live connection has no implicit five-minute/file-loop duration limit.
            request('/api/jobs/'+job['id']+'/stop',{})
            state=wait_for(lambda s:s['status']=='stopped',timeout=20)
            self.assertIsNone(state['summary']['max_source_seconds'])
            self.assertEqual(state['summary']['demonstration_mode'],'live_stream')
            self.assertEqual(state['summary']['calibration_revision'],1)
            private=service.jobs[job['id']]['folder']/'stream.private.json'
            deadline=time.monotonic()+2
            while private.exists() and time.monotonic()<deadline:time.sleep(.05)
            self.assertFalse(private.exists())
            print('Network stream -> stale detection -> disconnect summary/CSV -> isolated reconnection -> clean stop: OK',flush=True)
        finally:
            disconnect.set();pause.clear()
            if job:service.stop(job['id'])
            service.close();server.shutdown();camera.shutdown();server.server_close();camera.server_close()
            worker.join(3);camera_thread.join(3)


if __name__=='__main__':unittest.main()
