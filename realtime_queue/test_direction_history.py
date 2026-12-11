"""Source-frame evidence must be independent of browser polling cadence."""
import copy
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from analysis_service import AnalysisService,SourceDirectionHistory

BASE=Path(__file__).resolve().parent


class DirectionHistoryTest(unittest.TestCase):
    def test_canonical_history_and_two_camera_directions(self):
        def row(t,epoch=0,x=500):
            return {'time_s':t,'epoch':epoch,'reset_reasons':[],
                    'tracked_persons':[{'id':1,'xyxy':[x-10,100,x+10,200],'confidence':.9}]}
        history=SourceDirectionHistory()
        for i in range(2001):history.observe(row(i/100))
        self.assertLessEqual(len(history.tracks[1]),51)
        # A cut can fall between two HTTP polls. Reused IDs cannot retain dwell.
        history.observe(row(20.1,1,900))
        self.assertEqual(len(history.tracks[1]),1)
        history.observe(row(20.1,1,900))
        self.assertEqual(len(history.tracks[1]),1)
        with tempfile.TemporaryDirectory() as temporary:
            partial=Path(temporary)/'partial.jsonl'
            first=(json.dumps(row(0))+'\n').encode()
            second=(json.dumps(row(.1))+'\n').encode()
            partial.write_bytes(first+second[:20])
            reader=SourceDirectionHistory();payload=reader.read(partial)
            self.assertEqual(payload['time_s'],0)
            self.assertEqual(reader.offset,len(first))
            with partial.open('ab') as handle:handle.write(second[20:])
            payload=reader.read(partial);self.assertEqual(payload['time_s'],.1)
            before=copy.deepcopy(payload)
            payload['tracks'][0]['samples'][0]['p'][0]=-999
            self.assertEqual(reader.read(partial),before)

        clips=[]
        primary=os.environ.get('CCTV_DIRECTION_REPLAY')
        secondary=os.environ.get('CCTV_SECOND_DIRECTION_REPLAY')
        if primary:
            folder=Path(primary)
            clips.append(('recorded_view_a',folder/'model/frames.jsonl',folder/'camera.json',[-1,-1]))
        if secondary:
            clips.append(('recorded_view_b',Path(secondary)/'frames.jsonl',Path(os.environ['CCTV_SECOND_CAMERA']),[1,-1]))
        checks=[]
        with tempfile.TemporaryDirectory() as temporary:
            # Known synthetic source checks run even without local video fixtures.
            if not clips:
                folder=Path(temporary)/'synthetic';folder.mkdir()
                camera={'reference_size':[1000,1000],'lines':{'queue_start':[[400,200],[600,200]]}}
                (folder/'camera.json').write_text(json.dumps(camera),encoding='utf-8')
                rows=[]
                for i in range(201):
                    item=row(i/30);item['tracked_persons']=[
                        {'id':identity,'xyxy':[490,y-100,510,y],'confidence':.9}
                        for identity,y in ((1,250),(2,350))]
                    rows.append(item)
                (folder/'frames.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows),encoding='utf-8')
                clips=[('synthetic',folder/'frames.jsonl',folder/'camera.json',[0,1])]
            for name,frames,camera_path,expected in clips:
                rows=[json.loads(line) for line in frames.read_text(encoding='utf-8').splitlines()]
                camera=json.loads(camera_path.read_text(encoding='utf-8'))
                canonical=None
                for period in (.45,.6,.9):
                    folder=Path(temporary)/(name+'_'+str(period));(folder/'model').mkdir(parents=True)
                    service=AnalysisService(folder)
                    service.jobs['replay']={'id':'replay','status':'completed','folder':folder,
                        'summary':None,'error':None,'stop_requested':False,'source_name':name}
                    last=-float('inf')
                    with (folder/'model/frames.jsonl').open('w',encoding='utf-8') as output:
                        for i,item in enumerate(rows):
                            output.write(json.dumps(item)+'\n')
                            if item['time_s']-last>=period or i==len(rows)-1:
                                output.flush();snapshot=service.snapshot('replay');last=item['time_s']
                    payload=snapshot['direction_history']
                    self.assertEqual(payload['time_s'],rows[-1]['time_s'])
                    if canonical is None:canonical=payload
                    else:self.assertEqual(payload,canonical,name+' polling changed the source evidence')
                    checks.append({'name':name,'period':period,'history':payload,
                                   'start':camera['lines']['queue_start'],'expected':expected})
        node=shutil.which('node')
        if node is None:self.skipTest('Node.js is required to verify browser direction calculations')
        subprocess.run([node,'--check',str(BASE/'web/app.js')],check=True,capture_output=True,text=True)
        script=r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const context=vm.createContext({});vm.runInContext(fs.readFileSync(process.argv[1],'utf8').split('// End pure automatic-line geometry.')[0],context);
const checks=JSON.parse(fs.readFileSync(0,'utf8')),results=[],previous=new Map();
for(const check of checks){
 const state=context.createDirectionHistory();assert(context.applySourceDirectionHistory(state,check.history));
 const evidence=context.inferObservedQueueDirection(check.start,[...state.tracks.values()],state.time);
 for(let i=0;i<2;i++)if(check.expected[i])assert(evidence.direction[i]*check.expected[i]>0,JSON.stringify({name:check.name,period:check.period,evidence}));
 if(previous.has(check.name))assert.equal(JSON.stringify(evidence),previous.get(check.name));
 previous.set(check.name,JSON.stringify(evidence));results.push({name:check.name,period:check.period,...evidence});
}
const empty=context.createDirectionHistory();assert.equal(context.applySourceDirectionHistory(empty,null),false);
assert.equal(context.applySourceDirectionHistory(empty,{sampling:'source_time_10hz',time_s:1,epoch:0,tracks:[{id:1,samples:[{t:2,p:[0,0],h:100}]}]}),false);
process.stdout.write(JSON.stringify(results));
'''
        done=subprocess.run([node,'-e',script,str(BASE/'web/app.js')],input=json.dumps(checks),
                            capture_output=True,text=True)
        self.assertEqual(done.returncode,0,done.stderr)
        report={'scope':'Recorded source observations and real snapshot API; not new model inference or operational accuracy',
                'result':'passed','directions':json.loads(done.stdout)}
        (BASE/'outputs').mkdir(exist_ok=True)
        (BASE/'outputs/source_history_verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(report,ensure_ascii=False))


if __name__=='__main__':unittest.main()
