"""One HTTP-to-real-model integration test on a bounded local clip."""
import copy
import os
import csv
import io
import json
import threading
import time
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from urllib.parse import quote
from minute_history_csv import FIELDS

from analysis_service import AnalysisService, BASE
from web_app import Handler, ThreadingHTTPServer


class AnalysisServiceTest(unittest.TestCase):
    def test_http_job_uses_real_model_and_preserves_user_calibration(self):
        (Path(__file__).resolve().parent/'outputs').mkdir(exist_ok=True)
        value=os.environ.get('CCTV_TEST_CAMERA')
        if not value:self.skipTest('Set CCTV_TEST_CAMERA and register the source for real-model integration')
        camera=Path(value)
        calibration=json.loads(camera.read_text(encoding='utf-8-sig'))
        calibration['csv_export']={'enabled':True,'restroom_id':'TOILET_A',
              'video_id':'SIM_CSV_INTEGRATION','capture_start':'2026-09-15T12:58:00+09:00','capture_time_kind':'virtual'}
        before=copy.deepcopy(calibration)
        service=AnalysisService()
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        server.analysis_service=service
        worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
        base=f'http://127.0.0.1:{server.server_port}'
        def post(path,body,origin=None):
            headers={'Content-Type':'application/json'}
            if origin is not None:headers['Origin']=origin
            request=Request(base+path,data=json.dumps(body).encode('utf-8'),headers=headers,method='POST')
            with urlopen(request,timeout=10) as response:
                return response.status,json.load(response)
        try:
            with urlopen(base+'/',timeout=10) as response:
                page=response.read().decode('utf-8')
                for field in ('analyze','stop-analysis','metric-queue','metric-wait','tracked-boxes'):
                    self.assertIn('id="'+field+'"',page)
            with self.assertRaises(HTTPError) as error:
                post('/api/jobs',{'calibration':calibration},'https://example.test')
            self.assertEqual(error.exception.code,403)
            unregistered=copy.deepcopy(calibration);unregistered['video_sha256']='not-registered'
            with self.assertRaises(HTTPError) as error:post('/api/jobs',{'calibration':unregistered})
            self.assertEqual(error.exception.code,400)
            with self.assertRaises(HTTPError) as error:post('/api/jobs',{'calibration':calibration,'max_seconds':0})
            self.assertEqual(error.exception.code,400)
            code,job=post('/api/jobs',{'calibration':calibration,'max_seconds':30},base)
            self.assertEqual(code,202)
            with self.assertRaises(HTTPError) as error:post('/api/jobs',{'calibration':calibration})
            self.assertEqual(error.exception.code,409)
            deadline=time.monotonic()+60
            stop_sent=False
            while True:
                with urlopen(base+'/api/jobs/'+job['id'],timeout=10) as response:state=json.load(response)
                if not stop_sent and state['status']=='running' and state['latest'] is not None:
                    code,stop_state=post('/api/jobs/'+job['id']+'/stop',{})
                    self.assertEqual(code,200)
                    self.assertIn(stop_state['status'],('stopping','stopped'))
                    stop_sent=True
                if state['status'] in ('completed','failed','stopped'):break
                if time.monotonic()>deadline:self.fail('Real model job did not finish within 60 seconds')
                time.sleep(.25)
            self.assertTrue(stop_sent)
            self.assertEqual(state['status'],'stopped',state.get('error'))
            self.assertGreater(state['summary']['frames_processed'],0)
            self.assertEqual(state['summary']['model_policy'],'shared')
            self.assertIsNone(state['summary']['applied_model_profile_source'])
            self.assertEqual(state['latest']['model_policy'],'shared')
            self.assertEqual(state['latest']['model_signature'],state['summary']['model_signature'])
            self.assertEqual(len(state['summary']['model_signature']),64)
            self.assertLess(state['summary']['frames_processed'],900)
            self.assertEqual(state['summary']['max_source_seconds'],30)
            self.assertTrue(state['summary']['stop_requested'])
            self.assertIsNotNone(state['latest'])
            self.assertIsNone(state['latest']['analysis']['snapshot']['expected_wait_s'])
            self.assertFalse(state['accuracy_validated'])
            self.assertEqual(len(state['csv_files']),1)
            csv_name=state['csv_files'][0]['name']
            with urlopen(base+'/api/jobs/'+job['id']+'/csv/'+quote(csv_name),timeout=10) as response:
                self.assertEqual(response.status,200)
                self.assertIn('text/csv',response.headers['Content-Type'])
                csv_bytes=response.read()
                csv_rows=list(csv.reader(io.StringIO(csv_bytes.decode('utf-8-sig'),newline='')))
            self.assertEqual(csv_rows[0],FIELDS)
            self.assertEqual(len(csv_rows),2)
            self.assertEqual(len(csv_rows[1]),9)
            self.assertIn('부분구간',csv_rows[1][7])
            self.assertIn('모의시각',csv_rows[1][7])
            self.assertEqual(csv_rows[1][5:7],['미측정',''])
            with self.assertRaises(HTTPError) as error:
                urlopen(base+'/api/jobs/'+job['id']+'/csv/%2e%2e%2fmodel.log',timeout=10)
            self.assertEqual(error.exception.code,400)
            stored=json.loads((BASE/'analysis_jobs'/job['id']/'camera.json').read_text(encoding='utf-8'))
            self.assertEqual(stored,before)
            self.assertEqual(calibration,before)
            code,stopped=post('/api/jobs/'+job['id']+'/stop',{})
            self.assertEqual(code,200)
            self.assertEqual(stopped['status'],'stopped')
            report={'result':'passed','scope':'One real-model HTTP integration test; NOT accuracy validation',
                    'job_id':job['id'],'state':state['status'],'frames_processed':state['summary']['frames_processed'],
                    'frames_replaced':state['summary']['frames_replaced'],
                    'actual_backend':state['summary']['actual_backend'],
                    'user_calibration_preserved':True,'wait_s':state['latest']['analysis']['snapshot']['expected_wait_s'],
                    'new_training':False,'accuracy_validated':False,
                    'active_stop_verified':True,'terminal_job_stop_idempotent':True}
            report['csv_download_verified']=True;report['csv_columns']=FIELDS;report['csv_file']=csv_name
            report['model_policy']=state['summary']['model_policy'];report['model_signature']=state['summary']['model_signature']
            (BASE/'outputs/analysis_service_result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
            print(json.dumps(report,ensure_ascii=False,indent=2))
        finally:
            service.close();server.shutdown();server.server_close();worker.join()


class PreviewWindowValidationTest(unittest.TestCase):
    """A line-setup preview may start mid-video, but never counts into a CSV or repeats."""
    def test_start_seconds_rules(self):
        import tempfile,analysis_service
        key='0'*64
        draft={'schema_version':2,'status':'calibration_draft','configured':False,'coordinate_space':'source_pixels',
               'video_sha256':key,'source_name':'preview.mp4','reference_size':[640,360],'lines':{},
               'distance_setting':{'mode':'measured','reference':'queue_start','origin_m':0,'units':'m','values':{'5':5,'10':10,'15':15},
                                   'interpolation':'none','auto_generated_lines':[],'auto_geometry_version':2,'scale_basis':'user_supplied'},
               'missing_lines':['boundary','entry_direction','queue_start','5','10','15'],'include_internal_wait':False,
               'initial_inside':None,'available_stalls':None,'average_stall_use_s':None,'csv_export':{'enabled':False}}
        with tempfile.TemporaryDirectory() as folder:
            service=AnalysisService(folder)
            previous=analysis_service.SOURCES.get(key)
            analysis_service.SOURCES[key]=Path(folder)/'missing.mp4'
            try:
                for kwargs in ({'start_seconds':-1},{'start_seconds':'3'},{'start_seconds':3,'loop':True},
                               {'start_seconds':3,'demonstration':False},{'start_seconds':3,'max_seconds':2}):
                    options={'demonstration':True,**kwargs}
                    with self.assertRaises(ValueError,msg=kwargs):
                        service.start(copy.deepcopy(draft),options.pop('max_seconds',None),options.pop('demonstration'),options.pop('loop',False),**options)
                with_csv=copy.deepcopy(draft);with_csv['csv_export']={'enabled':True,'restroom_id':'TOILET_A','video_id':'V','capture_start':'2026-09-15T12:58:00+09:00','capture_time_kind':'virtual'}
                with self.assertRaisesRegex(ValueError,'CSV'):service.start(with_csv,7,True,False,start_seconds=3)
                # A valid window passes validation and reaches the input check.
                with self.assertRaisesRegex(ValueError,'missing'):service.start(copy.deepcopy(draft),7,True,False,start_seconds=3)
            finally:
                if previous is None:analysis_service.SOURCES.pop(key,None)
                else:analysis_service.SOURCES[key]=previous
                service.close()


if __name__=='__main__':unittest.main()
