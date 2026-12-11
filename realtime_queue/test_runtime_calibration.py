"""One acceptance check: live calibration, continuity, repeat demo and minute CSV.

Set CCTV_TEST_DEMO=1 to include the bounded 65-second real-model HTTP run.
No person/count accuracy claim is derived from this lifecycle test.
"""
import copy
import csv
import hashlib
import io
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request,urlopen

import analysis_service
from analysis_service import AnalysisService,BASE
from calibration_bridge import normalize_web_calibration
from minute_history_csv import FIELDS
from realtime_adapter import FramePacket,RealtimeDetector
from runtime_calibration import RuntimeCalibration
from web_app import Handler,ThreadingHTTPServer


class RuntimeAcceptanceTest(unittest.TestCase):
    def test_running_calibration_and_prerecorded_realtime_flow(self):
        draft={'schema_version':2,'coordinate_space':'source_pixels','video_sha256':'a'*64,
            'reference_size':[1000,1000],'lines':{},'initial_inside':None,
            'include_internal_wait':False,'distance_setting':{'mode':'user_defined',
            'reference':'queue_start','origin_m':0,'units':'m','values':{'5':5,'10':10,'15':15}}}
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);control=root/'control.json'
            config={**normalize_web_calibration(draft,True),'confidence':.1,
                'rules':{'max_observation_gap_s':.25,'forget_track_s':60,'waiting_confirm_s':3.}}
            runtime=RuntimeCalibration(config,None,'a'*64,control)
            def consume(t,x=480,reset=False):
                return runtime.consume({'source_time_s':t,'source_frame_index':round(t*10)+1,
                    'counter_reset_required':reset,'observations':[SimpleNamespace(
                        track_id=1,box=[x-15,400,x+15,500],confidence=.9)]})
            def update(revision,value):
                stage=root/'stage.json';stage.write_text(json.dumps({'revision':revision,'calibration':value}),encoding='utf-8')
                stage.replace(control)
            self.assertIsNone(consume(0)['snapshot']['entries'])
            draft['lines']={'boundary':[[500,100],[500,900]],'entry_direction':[[400,500],[600,500]],
                            'queue_start':[[300,100],[700,100]]}
            update(1,draft);consume(.1);crossed=consume(.2,520)
            self.assertEqual(crossed['snapshot']['entries'],1)
            self.assertFalse(crossed['snapshot']['counts_complete'])
            tracks=copy.deepcopy(runtime.engine.tracks)
            draft['lines'].update({'5':[[300,300],[700,300]],'10':[[300,500],[700,500]],'15':[[300,700],[700,700]]})
            update(2,draft);runtime.refresh(.3)
            self.assertEqual(runtime.engine.entries,1);self.assertEqual(runtime.engine.tracks,tracks)
            self.assertEqual(runtime.engine.last_time,.2)
            frozen=copy.deepcopy(runtime.config['web_calibration'])
            consume(.3,520);self.assertEqual(runtime.config['web_calibration'],frozen)
            draft['lines']['boundary']=[[600,100],[600,900]]
            draft['lines']['entry_direction']=[[500,500],[700,500]]
            update(3,draft);self.assertEqual(consume(.4,650)['snapshot']['entries'],1)
            partial=copy.deepcopy(draft);partial['lines'].pop('boundary')
            update(4,partial);consume(.5,650,True)
            update(5,draft);self.assertEqual(consume(.6,650)['snapshot']['entries'],1)
            self.assertFalse(runtime.engine.complete)
            bad=copy.deepcopy(draft);bad['reference_size']=[1001,1000]
            update(6,bad);consume(.7,650)
            self.assertEqual(runtime.revision,5);self.assertIsNotNone(runtime.error)
            bad=copy.deepcopy(draft);bad['video_sha256']='b'*64
            update(7,bad);consume(.8,650);self.assertEqual(runtime.revision,5)
            update(8,draft);consume(.9,650);self.assertIsNone(runtime.error)
            self.assertEqual(runtime.applied_at,.9)
            # Upload uses a hash filename; failed/truncated uploads leave no partial file.
            with patch.object(analysis_service,'BASE',root),patch.object(analysis_service,'REGISTRY',root/'registry.json'),patch.dict(analysis_service.SOURCES,{},clear=True):
                service=AnalysisService(root/'jobs');data=b'upload-fixture';key=hashlib.sha256(data).hexdigest()
                service.upload_source(io.BytesIO(data),len(data),key,'../../camera.mp4')
                self.assertTrue(service.source_registered(key))
                self.assertEqual(analysis_service.SOURCES[key],root/'uploads'/(key+'.mp4'))
                with self.assertRaises(ValueError):service.upload_source(io.BytesIO(data),len(data),'0'*64,'x.mp4')
                with self.assertRaises(ValueError):service.upload_source(io.BytesIO(data),len(data)+1,key,'x.mp4')
                self.assertFalse(list((root/'uploads').glob('*.partial')))
        tracker=SimpleNamespace(resets=0)
        def reset():tracker.resets+=1
        tracker.reset=reset
        detector=SimpleNamespace(tracker=tracker,raw_detections=[],observe=lambda image:[])
        adapter=RealtimeDetector({'reference_size':[10,10],'rules':{'max_observation_gap_s':.25},
                                  'discontinuity_frames':[2]},10,lambda config,fps:detector)
        image=SimpleNamespace(shape=(10,10,3))
        for i,cycle,local in [(1,0,1),(2,0,2),(3,1,1),(4,1,2)]:
            result=adapter.process(FramePacket(i,(i-1)/10,image,0,0,(local-1)/10,cycle,local))
            if i==3:self.assertIn('demonstration_loop_restart',result['reset_reasons'])
        self.assertEqual(tracker.resets,3)
        if os.environ.get('CCTV_TEST_DEMO')=='1':self.real_model_flow()

    def real_model_flow(self):
        camera=json.loads((BASE/'test_fixtures/kakao_31s.camera.json').read_text(encoding='utf-8-sig'))
        camera['csv_export']={'enabled':True,'restroom_id':'TOILET_A','video_id':'SIM_RUNTIME_DEMO',
            'capture_start':'2026-09-15T12:58:00+09:00','capture_time_kind':'virtual'}
        initial=copy.deepcopy(camera);initial['lines']={};initial['distance_setting']['auto_generated_lines']=[]
        base3=copy.deepcopy(camera)
        for key in ('5','10','15'):base3['lines'].pop(key)
        base3['distance_setting']['auto_generated_lines']=[]
        service=AnalysisService();server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        server.analysis_service=service
        server.RequestHandlerClass=type('QuietHandler',(Handler,),{'log_message':lambda *args:None})
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        base=f'http://127.0.0.1:{server.server_port}';job=None
        def request(path,body=None):
            req=Request(base+path,data=json.dumps(body).encode() if body is not None else None,
                headers={'Content-Type':'application/json','Origin':base})
            with urlopen(req,timeout=10) as response:return json.load(response)
        def wait_for(predicate,limit=35):
            deadline=time.monotonic()+limit
            while time.monotonic()<deadline:
                state=request('/api/jobs/'+job['id'])
                if state['status']=='failed':self.fail(state['error'])
                if predicate(state):return state
                time.sleep(.2)
            self.fail('Timed out waiting for running demonstration')
        try:
            self.assertTrue(request('/api/sources/'+camera['video_sha256'])['registered'])
            wrong=copy.deepcopy(initial);wrong['csv_export']['capture_time_kind']='real'
            with self.assertRaises(HTTPError) as error:
                request('/api/jobs',{'calibration':wrong,'demonstration':True,'loop':True,'max_seconds':65})
            self.assertEqual(error.exception.code,400)
            job=request('/api/jobs',{'calibration':initial,'demonstration':True,'loop':True,'max_seconds':65})
            state=wait_for(lambda s:s['latest'] is not None)
            self.assertIsNone(state['latest']['analysis']['snapshot']['entries'])
            process=service.jobs[job['id']]['process'];pid=process.pid
            first_time=state['latest']['time_s']
            request('/api/jobs/'+job['id']+'/calibration',{'calibration':base3,'expected_revision':0})
            state=wait_for(lambda s:s['latest'] and s['latest']['calibration_revision']==1)
            self.assertGreater(state['latest']['time_s'],first_time)
            before=state['latest'];past_path=service.jobs[job['id']]['folder']/'model/frames.jsonl'
            past=past_path.read_bytes()
            request('/api/jobs/'+job['id']+'/calibration',{'calibration':camera,'expected_revision':1})
            state=wait_for(lambda s:s['latest'] and s['latest']['calibration_revision']==2)
            self.assertGreater(state['latest']['time_s'],before['time_s'])
            self.assertEqual(service.jobs[job['id']]['process'].pid,pid)
            self.assertTrue(past_path.read_bytes().startswith(past))
            self.assertEqual(state['latest']['analysis']['calibration']['lines'],normalize_web_calibration(camera)['web_calibration']['lines'])
            with self.assertRaises(HTTPError) as error:
                request('/api/jobs/'+job['id']+'/calibration',{'calibration':camera,'expected_revision':1})
            self.assertEqual(error.exception.code,409)
            wrong=copy.deepcopy(camera);wrong['csv_export']['video_id']='OTHER'
            with self.assertRaises(HTTPError) as error:
                request('/api/jobs/'+job['id']+'/calibration',{'calibration':wrong,'expected_revision':2})
            self.assertEqual(error.exception.code,400)
            print('Runtime calibration applied; same model PID and source timeline retained.',flush=True)
            state=wait_for(lambda s:s['latest'] and s['latest']['time_s']>=60.1,limit=70)
            self.assertEqual(state['status'],'running');self.assertEqual(len(state['csv_files']),1)
            csv_path=service.csv_file(job['id'],state['csv_files'][0]['name'])
            records=list(csv.reader(io.StringIO(csv_path.read_text(encoding='utf-8-sig'))))
            self.assertEqual(records[0],FIELDS);self.assertEqual(len(records),2)
            self.assertIn('모의시각',records[1][7]);self.assertIn('기준선변경구간',records[1][7])
            print('Minute CSV appended before completion; repeat demonstration continued.',flush=True)
            state=wait_for(lambda s:s['status']=='completed',limit=15)
            rows=[json.loads(line) for line in past_path.read_text(encoding='utf-8').splitlines()]
            self.assertGreaterEqual(max(row['loop_index'] for row in rows),2)
            self.assertTrue(all(a['time_s']<b['time_s'] for a,b in zip(rows,rows[1:])))
            loop_resets=[row for row in rows if 'demonstration_loop_restart' in row['reset_reasons']]
            self.assertEqual(len(loop_resets),2)
            revs=[row['calibration_revision'] for row in rows]
            self.assertEqual(revs,sorted(revs));self.assertEqual(set(revs),{0,1,2})
            fixed=normalize_web_calibration(camera)['web_calibration']['lines']
            self.assertTrue(all(row['analysis']['calibration']['lines']==fixed for row in rows if row['calibration_revision']==2))
            self.assertIsNone(state['summary']['calibration_error'])
            report={'scope':'Lifecycle and continuity, not model accuracy','job_id':job['id'],
                'status':state['status'],'model_pid_unchanged':True,'source_time_monotonic':True,
                'calibration_revisions':sorted(set(revs)),'loop_resets':len(loop_resets),
                'minute_csv_written_while_running':True,'csv_columns':FIELDS,
                'applied_lines_fixed':True,'summary':state['summary']}
            (BASE/'runtime_demo_results.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        finally:
            if job:
                state=service.snapshot(job['id'])
                if state['status'] in ('starting','running','stopping'):service.stop(job['id'])
            service.close();server.shutdown();server.server_close();thread.join(3)


if __name__=='__main__':unittest.main()
