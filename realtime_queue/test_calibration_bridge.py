"""One combined bridge/counter check; synthetic truth plus real-track replay."""
import copy
import json
import sys
import subprocess
import shutil
import os
import csv
import tempfile
from realtime_adapter import REPO
import unittest
from pathlib import Path
from types import SimpleNamespace

from calibration_bridge import CorridorQueueEstimator, LineCrossingEngine, normalize_web_calibration, observed_distance_occupancy, service_start_estimates

BASE=Path(__file__).resolve().parent



class CalibrationBridgeTest(unittest.TestCase):
    def test_distance_reach_does_not_wait_for_population_confirmation(self):
        config={'reference_size':[1000,1000],'boundary':[[.95,.1],[.95,.9]],
                'entry_direction':[[.9,.5],[1.,.5]],'confidence':.1,
                'rules':{'max_observation_gap_s':.25,'forget_track_s':60,'waiting_confirm_s':3.},
                'web_calibration':{'lines':{'queue_start':[[.3,.1],[.7,.1]],
                    '5':[[.3,.3],[.7,.3]],'10':[[.3,.5],[.7,.5]],'15':[[.3,.7],[.7,.7]]},
                    'distance_setting':{'mode':'user_defined','values':{'5':5,'10':10,'15':15}}}}
        engine=LineCrossingEngine(config)
        original=copy.deepcopy(config)
        def packet(i,remove_tail=False):
            positions=[(j,500,y) for j,y in enumerate((150,280,410,540,670,780),1)]
            if remove_tail:positions=[p for p in positions if p[2]<500]
            # Side outsider and fast walker never contribute distance evidence.
            positions.extend([(90,900,850),(91,520,790+10*i)])
            return {'source_time_s':i/10,'source_frame_index':i+1,'counter_reset_required':False,
                    'observations':[SimpleNamespace(track_id=j,box=[x-15,y-100,x+15,y],confidence=.9)
                                    for j,x,y in positions]}
        first=engine.consume(packet(0))
        self.assertEqual(first['snapshot']['expected_wait_label'],'미산정')
        for i in range(1,5):result=engine.consume(packet(i))
        self.assertEqual(result['queue_estimate']['confirmed_people'],0)
        self.assertEqual(result['queue_estimate']['candidate_people'],6)
        self.assertEqual(result['snapshot']['queue_people_estimate'],6)
        self.assertEqual(result['snapshot']['expected_wait_label'],'15분 이상')
        self.assertEqual(result['queue_congestion']['level'],'very_congested')
        self.assertFalse({90,91}.intersection(result['queue_estimate']['distance_evidence_track_ids']))
        # Removing the tail removes its distance evidence immediately; no held 15m.
        shorter=engine.consume(packet(5,True))
        self.assertEqual(shorter['snapshot']['expected_wait_label'],'5분 이상')
        self.assertEqual(config,original)
        fixture=os.environ.get('CCTV_DISTANCE_WAIT_REPLAY')
        if fixture:
            folder=Path(fixture)
            engine=LineCrossingEngine(json.loads((folder/'resolved_config.json').read_text(encoding='utf-8')))
            for line in (folder/'frames.jsonl').read_text(encoding='utf-8').splitlines():
                row=json.loads(line)
                result=engine.consume({'source_time_s':row['time_s'],'source_frame_index':row['frame'],
                    'counter_reset_required':bool(row['reset_reasons']),
                    'observations':[SimpleNamespace(track_id=p['id'],box=p['xyxy'],confidence=p['confidence'])
                                    for p in row['tracked_persons']]})
                evidence=set(result['queue_estimate'].get('distance_evidence_track_ids',[]))
                self.assertTrue(evidence.issubset(set(result['distance_occupancy'].get('queue_candidate_track_ids',[])) |
                                                set(result['queue_estimate'].get('support_member_track_ids',[]))))
                self.assertFalse(evidence.intersection(result['queue_estimate'].get('moving_track_ids',[])))
            self.assertEqual(result['snapshot']['expected_wait_label'],'15분 이상')
            self.assertEqual(result['queue_congestion']['level'],'very_congested')

    def test_distance_wait_and_optional_internal_mode(self):
        from calibration_bridge import distance_wait_estimate
        draft={'schema_version':2,'coordinate_space':'source_pixels','reference_size':[1000,1000],
               'lines':{'boundary':[[950,100],[950,900]],'entry_direction':[[900,500],[1000,500]],
                        'queue_start':[[300,100],[700,100]],'5':[[300,300],[700,300]],
                        '10':[[300,500],[700,500]],'15':[[300,700],[700,700]]},
               'distance_setting':{'mode':'user_defined','reference':'queue_start','origin_m':0,
                                   'units':'m','values':{'5':5,'10':10,'15':15}}}
        original=copy.deepcopy(draft)
        config={**normalize_web_calibration(draft),'confidence':.1,'rules':{
            'max_observation_gap_s':.25,'forget_track_s':60}}
        self.assertFalse(config['include_internal_wait'])
        def run(chosen,positions):
            engine=LineCrossingEngine(chosen)
            for i in range(34):
                people=[SimpleNamespace(track_id=j,box=[x-15,y-100,x+15,y],confidence=.9)
                        for j,x,y in positions]
                result=engine.consume({'source_time_s':i/10,'source_frame_index':i+1,
                    'counter_reset_required':False,'observations':people})
            return result
        chain=[(j,500,y) for j,y in enumerate((150,280,300,410,500,610,700,800),1)]
        for count,label in ((2,'5분 미만'),(3,'5분 이상'),(5,'10분 이상'),(7,'15분 이상'),(8,'15분 이상')):
            result=run(config,chain[:count]+[(99,900,800)])
            self.assertEqual(result['snapshot']['expected_wait_label'],label)
            self.assertEqual(result['snapshot']['wait_mode'],'distance')
            self.assertIsNone(result['snapshot']['inside_estimate'])
            self.assertIsNone(result['snapshot']['expected_wait_s']) # a range, not an exact duration
            self.assertEqual(result['wait_estimate']['missing'],[])
            self.assertNotIn(99,result['queue_estimate']['candidate_track_ids'])
        # A known positive distance threshold remains a lower bound while other
        # people are pending. An unconfirmed queue inside 5 m is still shown, as a
        # provisional band without an upper bound (the queue must always be visible).
        distance={'status':'observed_only','track_reached_m':{1:10}}
        partial={'candidate_track_ids':[1],'queue_people_estimate':None}
        self.assertEqual(distance_wait_estimate(config,distance,partial)['display'],'10분 이상')
        distance['track_reached_m']={1:0}
        shown=distance_wait_estimate(config,distance,partial)
        self.assertEqual((shown['status'],shown['display'],shown['upper_bound_s'],shown['provisional']),('provisional_distance_band','5분 미만',None,True))
        self.assertEqual(distance_wait_estimate(config,distance,{'candidate_track_ids':[],'queue_people_estimate':None})['status'],'unknown')
        self.assertEqual(distance_wait_estimate(config,{'status':'unknown'},partial)['status'],'unknown')
        enabled=copy.deepcopy(draft);enabled['include_internal_wait']=True
        internal={**config,**normalize_web_calibration(enabled)}
        missing=run(internal,chain[:3])
        self.assertEqual(missing['snapshot']['expected_wait_label'],'미산정')
        self.assertIn('known_inside_count',missing['wait_estimate']['missing'])
        internal.update(initial_inside=2,available_stalls=2,average_stall_use_s=120)
        complete=run(internal,chain[:3])
        self.assertEqual(complete['snapshot']['expected_wait_s'],240)
        self.assertEqual(complete['snapshot']['expected_wait_label'],'4.0분')
        internal['include_internal_wait']=False
        self.assertEqual(run(internal,chain[:3])['snapshot']['expected_wait_label'],'5분 이상')
        self.assertEqual(draft,original)
        invalid=copy.deepcopy(draft);invalid['include_internal_wait']='false'
        with self.assertRaises(ValueError):normalize_web_calibration(invalid)

    def test_blank_source_frame_holds_queue_instead_of_emptying_it(self):
        # Signal dropout (black frames) shows nobody; the last queue result is held
        # briefly with a flag, and an observation that does not return ends the hold.
        draft={'schema_version':2,'coordinate_space':'source_pixels','reference_size':[1000,1000],
               'lines':{'boundary':[[950,100],[950,900]],'entry_direction':[[900,500],[1000,500]],
                        'queue_start':[[300,100],[700,100]],'5':[[300,300],[700,300]],
                        '10':[[300,500],[700,500]],'15':[[300,700],[700,700]]},
               'distance_setting':{'mode':'user_defined','reference':'queue_start','origin_m':0,
                                   'units':'m','values':{'5':5,'10':10,'15':15}}}
        config={**normalize_web_calibration(draft),'confidence':.1,'rules':{
            'max_observation_gap_s':.25,'forget_track_s':60,'source_blank_hold_s':1.}}
        engine=LineCrossingEngine(config)
        people=[SimpleNamespace(track_id=j,box=[485,y-100,515,y],confidence=.9) for j,y in enumerate((150,280,300,410),1)]
        def step(i,observed,blank=False):
            return engine.consume({'source_time_s':i/10,'source_frame_index':i+1,'counter_reset_required':False,
                                   'observations':people if observed else [],'source_blank':blank})
        for i in range(40):seen=step(i,True)
        members=seen['queue_estimate']['candidate_track_ids']
        self.assertTrue(members)
        held=step(40,False,True)
        self.assertTrue(held['source_blank']);self.assertEqual(held['queue_estimate']['candidate_track_ids'],members)
        self.assertEqual(held['snapshot']['source_time_s'],4.)
        for i in range(41,50):held=step(i,False,True)
        self.assertEqual(held['queue_estimate']['candidate_track_ids'],members)
        back=step(50,True)
        self.assertNotIn('source_blank',back);self.assertEqual(back['queue_estimate']['candidate_track_ids'],members)
        for i in range(51,63):late=step(i,False,True)
        self.assertNotIn('source_blank',late) # beyond source_blank_hold_s
        # Right after a blackout the tracker may re-number standing people: new IDs at
        # the same spots keep the queue; elsewhere (or later) IDs are never merged.
        engine=LineCrossingEngine(config)
        for i in range(40):step(i,True)
        for i in range(40,45):step(i,False,True)
        people[:]=[SimpleNamespace(track_id=o.track_id+100,box=o.box,confidence=.9) for o in people]
        renumbered=step(45,True)
        self.assertEqual(renumbered['queue_estimate']['candidate_track_ids'],[101,102,103,104])
        self.assertEqual(renumbered['queue_estimate']['blackout_handover_track_ids'],[101,102,103,104])
        engine=LineCrossingEngine(config)
        people[:]=[SimpleNamespace(track_id=o.track_id-100,box=o.box,confidence=.9) for o in people]
        for i in range(40):step(i,True)
        people[:]=[SimpleNamespace(track_id=o.track_id+100,box=o.box,confidence=.9) for o in people]
        self.assertEqual(step(40,True)['queue_estimate']['candidate_track_ids'],[]) # no blackout: no takeover

    def test_fixed_limit_overflow_and_csv(self):
        from minute_history_csv import MinuteHistoryCsv,FIELDS
        draft={'schema_version':2,'coordinate_space':'source_pixels','reference_size':[1000,1000],
               'lines':{'boundary':[[950,100],[950,900]],'entry_direction':[[900,500],[1000,500]],
                        'queue_start':[[300,100],[700,100]],'5':[[300,300],[700,300]],
                        '10':[[300,500],[700,500]],'15':[[300,700],[700,700]]},
               'distance_setting':{'mode':'measured','reference':'queue_start','origin_m':0,
                                   'units':'m','values':{'5':5,'10':10,'15':15}},
               'initial_inside':0,'available_stalls':2,'average_stall_use_s':120}
        config={**normalize_web_calibration(draft),'confidence':.1,'rules':{
                'side_confirm_s':.2,'boundary_margin':.005,'max_observation_gap_s':.25,'forget_track_s':60}}
        original=copy.deepcopy(config)
        def person(identity,x,y):
            return SimpleNamespace(track_id=identity,box=[x-15,y-100,x+15,y],confidence=.9)
        def run(positions,setting=config):
            engine=LineCrossingEngine(setting)
            for i in range(34):
                people=[person(identity,x,y) for identity,x,y in positions]
                # A pedestrian beyond the last line remains excluded from queue intent.
                people.append(person(99,470+5*i,800))
                result=engine.consume({'source_time_s':i/10,'source_frame_index':i+1,
                    'counter_reset_required':False,'observations':people})
            return engine,result,people
        connected=[(i,500,y) for i,y in enumerate((150,280,410,540,670,780,700),1)]
        _,result,people=run(connected+[(88,680,900),(89,900,800)])
        self.assertEqual(result['queue_congestion']['label'],'매우 혼잡')
        self.assertEqual(result['queue_congestion']['reached_m'],15)
        self.assertEqual(result['snapshot']['queue_people_estimate'],7)
        self.assertTrue({6,7}.issubset(result['queue_congestion']['overflow_candidate_track_ids']))
        self.assertFalse({88,89,99}.intersection(result['queue_estimate']['candidate_track_ids']))
        self.assertIn(6,result['distance_occupancy']['beyond_max_track_ids'])
        self.assertNotIn(89,result['distance_occupancy']['queue_candidate_track_ids'])
        # Exactly on the fixed last line is saturated even without a waiter beyond it.
        _,at_limit,_=run(connected[:5]+[(7,500,700)])
        self.assertEqual(at_limit['queue_congestion']['level'],'very_congested')
        # A disconnected stationary person and moving passers cannot set congestion.
        _,within,_=run(connected[:5]+[(88,680,900)])
        self.assertEqual(within['queue_congestion']['level'],'congested')
        self.assertFalse(within['queue_congestion']['at_or_beyond_max'])
        # Empty/unconfigured observations differ from a confirmed zero queue.
        fresh=LineCrossingEngine(config).consume({'source_time_s':0,'source_frame_index':1,
              'counter_reset_required':False,'observations':[person(1,500,150)]})
        self.assertEqual(fresh['queue_congestion']['status'],'unknown')
        self.assertIsNone(fresh['queue_congestion']['at_or_beyond_max'])
        self.assertEqual(config,original)
        # Preserve the exact 10-column schema and report >=15 rather than blank.
        with tempfile.TemporaryDirectory() as temporary:
            writer=MinuteHistoryCsv(temporary,{'enabled':True,'restroom_id':'A','video_id':'test',
                 'capture_start':'2026-12-07T00:00:00+09:00','capture_time_kind':'virtual'},config)
            writer.observe({'time_s':0,'analysis':result,'tracked_persons':[
                 {'id':p.track_id,'xyxy':p.box,'confidence':p.confidence} for p in people]})
            writer.finish(.1)
            with writer.paths[0].open(encoding='utf-8-sig',newline='') as handle:rows=list(csv.reader(handle))
            self.assertEqual(rows[0],FIELDS)
            self.assertEqual(len(rows[1]),9)
            self.assertEqual(rows[1][-1],'15m 이상')
            self.assertIn('매우혼잡',rows[1][-2])
        arbitrary=copy.deepcopy(config)
        arbitrary['web_calibration']['distance_setting']['mode']='user_defined'
        _,estimate,_=run(connected,arbitrary)
        self.assertEqual(estimate['queue_congestion']['distance_mode'],'user_defined')
        invalid=copy.deepcopy(draft);invalid['distance_setting']['values']['15']=20
        with self.assertRaises(ValueError):normalize_web_calibration(invalid)
        # Includes JS checks that existing calibration cannot be overwritten even
        # after a different observed queue extent, and checks real-record replay when configured.
        self.test_automatic_arbitrary_distance_lines()

    def test_automatic_arbitrary_distance_lines(self):
        node=shutil.which('node')
        if node is None:self.skipTest('Node.js is required for the automatic-line geometry check')
        source=BASE/'web/app.js'
        subprocess.run([node,'--check',str(source)],check=True,capture_output=True,text=True)
        script=r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const source=fs.readFileSync(process.argv[1],'utf8');
const pure=source.split('// End pure automatic-line geometry.')[0];
const context=vm.createContext({});vm.runInContext(pure,context);
const generate=context.suggestAutomaticDistanceLines;
const suggest=(size,existing,values,reverse=false,evidence={direction:[0,1],extent:150})=>generate(size,existing,values,reverse,evidence);
const infer=context.inferObservedQueueDirection;
const base={boundary:[[400,100],[600,100]],entry_direction:[[500,200],[500,0]],queue_start:[[400,200],[600,200]]};
const values={'5':5,'10':10,'15':15},before=JSON.stringify(base);
const generated=suggest([1000,1000],base,values);
assert.throws(()=>generate([1000,1000],base,values));
assert.equal(JSON.stringify(base),before);
assert(generated['5'][0][1]>200 && generated['15'][0][1]>generated['10'][0][1]);
for(const pair of Object.values(generated))for(const p of pair)assert(p.every(v=>v>=0&&v<=1000));
assert.throws(()=>suggest([1000,1000],base,values,true));
assert.equal(generated['15'][0][1],350); // End at observed queue tail, not screen edge.
assert.throws(()=>suggest([1000,1000],{...base,...generated},values));
assert.throws(()=>suggest([1000,1000],{...base,...generated},values,false,{direction:[0,1],extent:900}));
assert.equal(generated['15'][0][1],350);
assert.throws(()=>suggest([1000,1000],base,{'5':5,'10':10,'15':20}));
assert.throws(()=>suggest([1000,1000],{...base,queue_start:[[400,1000],[600,1000]]},values));
assert.throws(()=>suggest([1000,1000],base,{'5':15,'10':10,'15':5}));
assert.throws(()=>suggest([1000,1000],{boundary:base.boundary},values));
for(const scale of [1,2]) {
  const rotated=Object.fromEntries(Object.entries(base).map(([k,pair])=>[k,pair.map(([x,y])=>[(1000-y)*scale,x*scale])]));
  const result=suggest([1000*scale,1000*scale],rotated,values,false,{direction:[-1,0],extent:150*scale});
  for(const k of ['5','10','15'])for(let i=0;i<2;i++) {
    assert(Math.abs(result[k][i][0]-(1000-generated[k][i][1])*scale)<1e-6);
    assert(Math.abs(result[k][i][1]-generated[k][i][0]*scale)<1e-6);
  }
}
const history=(x,y,vx=0,vy=0)=>Array.from({length:8},(_,i)=>({t:i*.5,p:[x+vx*i*.5,y+vy*i*.5],h:100}));
let direction=infer(base.queue_start,[history(500,250),history(500,350),history(850,650),history(450,300,100,0)],3.5);
assert(Math.abs(direction.direction[0])<1e-9&&direction.direction[1]>.99);
assert.equal(direction.extent,150);
// Observed queue can point toward the door; doorway heuristics must not override it.
direction=infer(base.queue_start,[history(500,150),history(500,50)],3.5);
assert(direction.direction[1]<-.99);
assert(suggest([1000,1000],base,values,false,direction)['15'][0][1]<200);
// Diagonal queues follow the observed chain rather than the start-line normal.
direction=infer(base.queue_start,[history(550,260),history(620,350)],3.5);
assert(direction.direction[0]>.5&&direction.direction[1]>.6);
const diagonal=suggest([1000,1000],base,values,false,direction);
assert(diagonal['5'][0][0]>base.queue_start[0][0]);
assert.throws(()=>infer(base.queue_start,[history(500,250),history(500,350),history(500,150),history(500,50)],3.5));
assert.throws(()=>infer(base.queue_start,[history(500,600),history(500,700)],3.5));
assert.throws(()=>infer(base.queue_start,[history(500,250,100,0),history(500,350,100,0)],3.5));
assert.throws(()=>infer(base.queue_start,[history(500,250).slice(-3),history(500,350).slice(-3)],3.5));
assert.throws(()=>infer(base.queue_start,[history(500,250),history(500,350)],6));
const broken=history(500,250).filter((_,i)=>i!==3&&i!==4);
assert.throws(()=>infer(base.queue_start,[broken,history(500,350)],3.5));
// A waiter almost on the start line can connect a more distant stable chain.
const anchored=infer(base.queue_start,[history(500,205),history(500,350),history(500,450)],3.5);
assert(anchored.direction[1]>.99);
assert.throws(()=>infer(base.queue_start,[history(500,205)],3.5));
assert.throws(()=>infer(base.queue_start,[history(500,380),history(500,480)],3.5));
const shortHead=history(500,260).slice(-2);
const bridged=infer(base.queue_start,[shortHead,history(500,380),history(500,480)],3.5);
assert.equal(bridged.people,2); // Fresh head only connects; it is not a mature vote.
assert.throws(()=>infer(base.queue_start,[shortHead],3.5));
// Polling skips the reset frame: the changed epoch still isolates reused IDs.
const state=context.createDirectionHistory();
const packet=(t,epoch,x)=>({time_s:t,epoch,reset_reasons:[],tracked_persons:[{id:1,xyxy:[x-10,100,x+10,200],confidence:.9}]});
for(let i=0;i<7;i++)context.recordDirectionHistory(state,packet(i*.5,0,100));
context.recordDirectionHistory(state,packet(3.5,1,700));
assert.equal(state.tracks.get(1).length,1);
assert.equal(state.epoch,1);
context.recordDirectionHistory(state,packet(3.5,1,700));
assert.equal(state.tracks.get(1).length,1);
context.recordDirectionHistory(state,packet(5,1,700));
assert.equal(state.tracks.get(1).length,1);
// Regression from the supplied screen layout. Repeated positions simulate dwell;
// these are not independently measured video trajectories or accuracy labels.
const scene={boundary:[[1105,428],[1185,483]],entry_direction:[[1133,471],[1176,397]],queue_start:[[1177,514],[1123,542]]};
const screenPeople=[[1065,510,52],[1031,497,56],[984,501,67],[944,471,75],
 [910,446,73],[877,436,96],[818,406,63],[797,376,71],[757,355,80],
 [729,328,64],[708,345,82],[604,288,60],[579,280,51],[560,263,59],[536,256,52],
 [1137,553,72],[1232,533,70]];
const sceneHistories=screenPeople.map(([x,y,h])=>history(x,y).map(s=>({...s,h})));
const sceneEvidence=infer(scene.queue_start,sceneHistories,3.5);
assert(sceneEvidence.direction[0]<0 && sceneEvidence.direction[1]<0);
const sceneLines=suggest([1280,720],scene,values,false,sceneEvidence);
for(const key of ['5','10','15']) {
  const midpoint=sceneLines[key][0].map((v,i)=>(v+sceneLines[key][1][i])/2);
  assert(midpoint[0]<1150 && midpoint[1]<528);
  assert(Math.hypot(midpoint[0]-1150,midpoint[1]-528)<=sceneEvidence.extent+1e-6);
}
// Initial proposal right after the base lines (no 3 s dwell): direction follows the
// chain of slow people from the start line; metres integrate 1.7 m body heights.
const initialFor=(existing,hist,now,size=[1000,1000])=>context.initialQueueDirection(existing,hist,now,[5,10,15],1.7,size);
const sized=(list,h)=>list.map(x=>x.map(s=>({...s,h})));
const column=sized([history(500,220),history(500,240),history(500,260)],17);
const initial=initialFor(base,column,3.5);
assert(initial.provisional&&initial.direction[1]>.99&&initial.people===3);
const initialLines=suggest([1000,1000],base,values,false,initial);
for(const [k,y] of [['5',250],['10',300],['15',350]])assert(Math.abs(initialLines[k][0][1]-y)<=1,JSON.stringify(initialLines));
// Smaller apparent bodies farther away bring the far lines closer together.
const shrinking=[[220,33],[240,32],[260,31]].map(([y,h])=>history(500,y).map(s=>({...s,h})));
const persp=initialFor(base,shrinking,3.5);
assert(persp.offsets[2]-persp.offsets[1]<persp.offsets[1]-persp.offsets[0],JSON.stringify(persp));
// Diagonal chains are followed instead of the start-line normal.
const diag=initialFor(base,sized([history(512,212),history(526,226),history(540,240)],17),3.5);
assert(diag.direction[0]>.5&&diag.direction[1]>.5);
// People standing toward the door side still decide the direction.
assert(initialFor(base,sized([history(500,180),history(500,160)],17),3.5).direction[1]<-.99);
assert.throws(()=>initialFor(base,sized([history(500,220)],17),3.5)); // one person
assert.throws(()=>initialFor(base,[],3.5));
assert.throws(()=>initialFor(base,sized([history(500,600),history(500,620)],17),3.5)); // not connected to the start line
assert.throws(()=>initialFor(base,column,9)); // stale tracks
assert.throws(()=>initialFor(base,sized([history(500,220,40,0),history(500,240,40,0)],17),3.5)); // walking
assert.throws(()=>initialFor(base,sized([history(500,220),history(500,240),history(500,180),history(500,160)],17),3.5)); // ambiguous sides
assert.throws(()=>initialFor(base,column,3.5,[1000,300])); // 15 m beyond the frame
assert.equal(JSON.stringify(base),before);
// Supplied screen layout: the queue runs up-left, toward the door side.
const sceneInitial=initialFor(scene,sceneHistories,3.5,[1280,720]);
assert(sceneInitial.direction[1]<0&&sceneInitial.direction[0]<-.5,JSON.stringify(sceneInitial));
const sceneProposal=suggest([1280,720],scene,values,false,sceneInitial);
for(const pair of Object.values(sceneProposal))for(const p of pair)assert(p[0]>=0&&p[0]<=1280&&p[1]>=0&&p[1]<=720);
const html=fs.readFileSync(process.argv[2],'utf8');
assert(html.includes('id="auto-distance"')&&html.includes('id="auto-distance-reverse"'));
let replaySummary=null;
if(process.argv[3]) {
  const path=require('path'),folder=process.argv[3];
  const rows=fs.readFileSync(path.join(folder,'model','frames.jsonl'),'utf8').trim().split(/\r?\n/).map(JSON.parse);
  const camera=JSON.parse(fs.readFileSync(path.join(folder,'camera.json'),'utf8'));
  const directions=[];
  for(const period of [.45,.6,.9]) {
    const state=context.createDirectionHistory();let last=-Infinity;
    for(let i=0;i<rows.length;i++) {
      const row=rows[i];if(row.time_s-last<period&&i!==rows.length-1)continue;
      context.recordDirectionHistory(state,row);last=row.time_s;
    }
    const evidence=infer(camera.lines.queue_start,[...state.tracks.values()],state.time);
    assert(evidence.direction[0]<0&&evidence.direction[1]<0,JSON.stringify({period,...evidence}));
    const result=generate(camera.reference_size,camera.lines,camera.distance_setting.values,false,evidence);
    for(const pair of Object.values(result))for(const p of pair)assert(p[0]>=0&&p[0]<=camera.reference_size[0]&&p[1]>=0&&p[1]<=camera.reference_size[1]);
    directions.push({poll_period_s:period,...evidence,lines:result});
  }
  replaySummary={frames:rows.length,scope:'Recorded observations replay; not new inference or operational accuracy',directions};
}
process.stdout.write(JSON.stringify({lines:{...base,...generated},replay:replaySummary}));
'''
        command=[node,'-e',script,str(source),str(BASE/'web/index.html')]
        if os.environ.get('CCTV_DIRECTION_REPLAY'):command.append(os.environ['CCTV_DIRECTION_REPLAY'])
        completed=subprocess.run(command,
                                 capture_output=True,text=True)
        self.assertEqual(completed.returncode,0,completed.stderr)
        result=json.loads(completed.stdout)
        if result['replay']:print(json.dumps(result['replay'],ensure_ascii=False))
        draft={'schema_version':2,'coordinate_space':'source_pixels','reference_size':[1000,1000],
               'lines':result['lines'],'distance_setting':{
                   'mode':'user_defined','reference':'queue_start','origin_m':0,'units':'m',
                   'values':{'5':5,'10':10,'15':15},'auto_generated_lines':['5','10','15'],
                   'scale_basis':'image_extent_arbitrary'}}
        original=copy.deepcopy(draft)
        normalized=normalize_web_calibration(draft)
        occupancy=observed_distance_occupancy({**normalized,'confidence':.1},[])
        self.assertEqual(occupancy['status'],'observed_only')
        self.assertEqual(draft,original)
        self.assertEqual(normalized['web_calibration']['distance_setting']['auto_generated_lines'],['5','10','15'])
        draft['distance_setting']['mode']='measured'
        with self.assertRaises(ValueError):normalize_web_calibration(draft)

    def test_start_connected_queue_excludes_stopped_passers(self):
        # Known synthetic behaviours; no per-video IDs or coordinates in the rule.
        for scale,rotate in ((1,False),(2,False),(1,True)):
            def point(x,y):
                if rotate:x,y=1000-y,x
                return x*scale,y*scale
            lines={key:[list(point(300,y)),list(point(700,y))]
                   for key,y in (('queue_start',100),('5',350),('10',650),('15',900))}
            config={'reference_size':[1000*scale,1000*scale],'confidence':.1,
                    'rules':{'max_observation_gap_s':.25,'waiting_confirm_s':3.},
                    'web_calibration':{'lines':{k:[[x/(1000*scale),y/(1000*scale)] for x,y in v]
                                               for k,v in lines.items()},
                        'distance_setting':{'mode':'user_defined','values':{'5':5,'10':10,'15':15}}}}
            original=copy.deepcopy(config)
            def observe(identity,x,y):
                x,y=point(x,y)
                return SimpleNamespace(track_id=identity,box=[x-20*scale,y-100*scale,x+20*scale,y],confidence=.9)
            def update(estimator,t,tail=260,head_x=500,reset=False,include_tail=True):
                people=[observe(1,head_x,150),observe(3,500,700),
                        observe(4,680,260),observe(5,950,150),
                        observe(6,600,500+t*60)]
                if include_tail:people.append(observe(2,500,tail))
                occupancy=observed_distance_occupancy(config,people)
                return estimator.update(t,people,occupancy,reset)
            estimator=CorridorQueueEstimator(config)
            for i in range(36):result=update(estimator,i/10)
            self.assertEqual(set(result['candidate_track_ids']),{1,2})
            self.assertEqual(result['queue_people_estimate'],2)
            self.assertTrue({3,4}.issubset(result['disconnected_track_ids']))
            self.assertNotIn(5,estimator.tracks)  # Outside the user's corridor.
            self.assertIn(6,result['moving_track_ids'])
            # A confirmed waiter stepping toward service retains membership.
            for i in range(1,11):result=update(estimator,3.5+i/10,260-i*6)
            self.assertIn(2,result['advancing_track_ids'])
            self.assertEqual(result['queue_people_estimate'],2)
            # Disappearance of the queue head must not invent an anchored queue.
            people=[observe(2,500,400),observe(3,500,700)]
            result=estimator.update(4.6,people,observed_distance_occupancy(config,people))
            self.assertNotIn(2,result['candidate_track_ids'])
            self.assertIsNone(result['queue_people_estimate'])
            # A new isolated stationary person never becomes a queue on duration alone.
            isolated=CorridorQueueEstimator(config)
            for i in range(51):
                people=[observe(9,500,700)]
                result=isolated.update(i/10,people,observed_distance_occupancy(config,people))
            self.assertIsNone(result['queue_people_estimate'])
            self.assertEqual(result['candidate_people'],0)
            self.assertEqual(result['disconnected_track_ids'],[9])
            # Sideways departure loses membership; no forward-step grace applies.
            sideways=CorridorQueueEstimator(config)
            for i in range(36):update(sideways,i/10,include_tail=False)
            for i in range(1,7):result=update(sideways,3.5+i/10,head_x=500+12*i,include_tail=False)
            self.assertNotIn(1,result['candidate_track_ids'])
            self.assertIn(1,result['moving_track_ids'])
            # Source cuts discard all prior dwell evidence.
            result=update(estimator,4.7,reset=True)
            self.assertIsNone(result['queue_people_estimate'])
            self.assertEqual(result['candidate_track_ids'],[])
            self.assertEqual(config,original)

    def test_bridge_crossings_and_real_track_replay(self):
        draft={'schema_version':2,'coordinate_space':'source_pixels',
               'reference_size':[1000,1000],'video_sha256':'synthetic',
               'lines':{'boundary':[[500,200],[500,800]],
                        'entry_direction':[[300,500],[700,500]],
                        'queue_start':[[200,100],[800,100]]},
               'distance_setting':{'mode':'user_defined','reference':'queue_start',
                                   'origin_m':0,'units':'m','values':{'5':3,'10':7.5,'15':12}},
               'initial_inside':2}
        original=copy.deepcopy(draft)
        converted=normalize_web_calibration(draft)
        self.assertEqual(draft,original)
        self.assertEqual(converted['boundary'],[[.5,.2],[.5,.8]])
        self.assertEqual(converted['web_calibration']['distance_setting']['values']['10'],7.5)
        self.assertEqual(converted['web_calibration']['distance_setting']['mode'],'user_defined')
        self.assertEqual(converted['web_calibration']['missing_distance_lines'],['5','10','15'])
        config={**converted,'confidence':.1,'rules':{'side_confirm_s':.2,
                'boundary_margin':.005,'max_observation_gap_s':.25,'forget_track_s':60}}
        def packet(t,x,y=.5,identity=1,reset=False):
            observation=SimpleNamespace(track_id=identity,box=[x*1000-10,y*1000-80,x*1000+10,y*1000],confidence=.9)
            return {'source_time_s':t,'source_frame_index':round(t*100)+1,
                    'observations':[observation],'counter_reset_required':reset}
        engine=LineCrossingEngine(config)
        events=[]
        for t,x in [(0,.4),(.1,.4),(.21,.4),(.3,.6),(.4,.6),(.51,.6),(.6,.6),(.7,.4),(.8,.4),(.91,.4)]:
            result=engine.consume(packet(t,x));events.extend(result['entry_exit_events'])
        self.assertEqual([e['type'] for e in events],['entry','exit'])
        self.assertEqual(result['snapshot']['entries'],1)
        self.assertEqual(result['snapshot']['exits'],1)
        self.assertEqual(result['snapshot']['inside_estimate'],2)
        # Counted internally, but not reported until rules.entry_exit_counting_enabled is set.
        self.assertEqual(result['snapshot']['entry_exit_display'],'not_implemented')
        self.assertIsNone(result['snapshot']['expected_wait_s'])
        self.assertIsNone(result['snapshot']['queue_people'])
        self.assertIsNone(result['distance_current']['reached_m'])
        result=engine.consume(packet(2,.6,reset=True))
        self.assertFalse(result['snapshot']['counts_complete'])
        self.assertIsNone(result['snapshot']['inside_estimate'])
        self.assertEqual(result['entry_exit_events'],[])
        # Crossing the extension outside the endpoints must never count.
        outside=LineCrossingEngine(config)
        for t,x in [(0,.4),(.1,.4),(.21,.4),(.3,.6),(.4,.6),(.51,.6)]:
            result=outside.consume(packet(t,x,y=.95))
        self.assertEqual(result['snapshot']['entries'],0)
        # Every observed re-crossing counts immediately; a new ID adds no event.
        jitter=LineCrossingEngine(config)
        for t,x in [(0,.4),(.1,.4),(.21,.4),(.3,.6),(.4,.4),(.5,.6),(.6,.4)]:
            result=jitter.consume(packet(t,x))
        self.assertEqual(result['snapshot']['entries'],2)
        for t in (.7,.8,.91):result=jitter.consume(packet(t,.6,identity=2))
        self.assertEqual(result['snapshot']['entries'],2)
        broken=copy.deepcopy(draft)
        broken['lines']['entry_direction']=[[300,900],[700,900]]
        with self.assertRaises(ValueError):normalize_web_calibration(broken)
        # Synthetic distance lines only; the user's saved lines remain untouched.
        distance_draft=copy.deepcopy(draft)
        distance_draft['lines'].update({'5':[[200,300],[800,300]],
                                       '10':[[800,500],[200,500]],
                                       '15':[[200,700],[800,700]]})
        distance_config={**config,**normalize_web_calibration(distance_draft)}
        people=[packet(0,.4,y,identity=i)['observations'][0]
                for i,y in enumerate((.2,.3,.4,.6,.7,.9,.05),1)]
        before=copy.deepcopy(distance_config)
        distance_result=observed_distance_occupancy(distance_config,people)
        self.assertEqual(distance_config,before)
        self.assertEqual(distance_result['status'],'observed_only')
        self.assertEqual(distance_result['distance_mode'],'user_defined')
        self.assertEqual([b['observed_people'] for b in distance_result['bands']],[2,1,2])
        self.assertEqual(distance_result['within'],{'3':2,'7.5':3,'12':5})
        self.assertEqual(distance_result['observed_people'],5)
        self.assertEqual(distance_result['excluded_outside_corridor'],1)
        self.assertEqual(distance_result['beyond_max_track_ids'],[6])
        self.assertEqual(distance_result['reached_m'],12)
        self.assertIsNone(distance_result['queue_people'])
        self.assertIsNone(distance_result['expected_wait_s'])
        self.assertEqual(observed_distance_occupancy(distance_config,[])['observed_people'],0)
        self.assertEqual(observed_distance_occupancy(config,people)['status'],'unknown')
        self.assertEqual(observed_distance_occupancy(distance_config,[people[0],people[0]])['status'],'unknown')
        crossing=copy.deepcopy(distance_config)
        crossing['web_calibration']['lines']['10']=[[.2,.2],[.8,.4]]
        self.assertEqual(observed_distance_occupancy(crossing,people)['status'],'unknown')
        integrated=LineCrossingEngine(distance_config).consume({'source_time_s':0,'source_frame_index':1,
                              'observations':people,'counter_reset_required':False})
        self.assertEqual(integrated['snapshot']['observed_corridor_people'],5)
        self.assertIsNone(integrated['snapshot']['queue_people'])
        self.assertEqual(integrated['distance_current']['reached_m'],12)
        # Provisional slow-dwell queue and the unchanged legacy wait formula.
        sys.path.insert(0,str(REPO/'cctv-analysis/src'))
        capacity={'available_stalls':4,'average_stall_use_s':120}
        self.assertEqual(service_start_estimates(capacity,0,0)['expected_wait_s'],30)
        self.assertEqual(service_start_estimates(capacity,1,1)['expected_wait_s'],60)
        self.assertEqual(service_start_estimates(capacity,3,1)['expected_wait_s'],60)
        self.assertEqual(service_start_estimates(capacity,4,1)['expected_wait_s'],60)
        self.assertIsNone(service_start_estimates(capacity,None,0)['expected_wait_s'])
        self.assertIsNone(service_start_estimates(capacity,0,None)['expected_wait_s'])
        self.assertIsNone(service_start_estimates({'available_stalls':0,'average_stall_use_s':120},0,0)['expected_wait_s'])
        queue_config=copy.deepcopy(distance_config)
        queue_config.update(available_stalls=2,average_stall_use_s=120,include_internal_wait=True)
        queue_config['rules'].update(waiting_confirm_s=3.,motion_window_s=1.,
                                    motion_min_span_s=.3,slow_speed_body_heights_s=.35,
                                    occlusion_grace_s=1.5)
        def queue_frame(engine,i):
            t=round(i/10,2)
            stationary=packet(t,.3,.2,identity=100)['observations'][0]
            walking=packet(t,.25+.01*(i%15),.6,identity=200)['observations'][0]
            return engine.consume({'source_time_s':t,'source_frame_index':i+1,
                                   'observations':[stationary,walking],'counter_reset_required':False})
        queue_engine=LineCrossingEngine(queue_config)
        first=queue_frame(queue_engine,0)
        self.assertIsNone(first['snapshot']['queue_people_estimate'])
        self.assertIsNone(first['snapshot']['expected_wait_s'])
        for i in range(1,33):queue_result=queue_frame(queue_engine,i)
        self.assertEqual(queue_result['queue_estimate']['candidate_track_ids'],[100])
        self.assertEqual(queue_result['queue_estimate']['moving_track_ids'],[200])
        self.assertEqual(queue_result['snapshot']['queue_people_estimate'],1)
        self.assertIsNone(queue_result['snapshot']['queue_people'])
        self.assertEqual(queue_result['snapshot']['expected_wait_s'],120)
        self.assertEqual(queue_result['wait_estimate']['status'],'assumption_based_estimate')
        synthetic_wait_seconds=queue_result['snapshot']['expected_wait_s']
        missing=queue_engine.consume({'source_time_s':3.3,'source_frame_index':34,
                                      'observations':[],'counter_reset_required':False})
        self.assertEqual(missing['queue_estimate']['temporarily_missing_track_ids'],[100])
        self.assertIsNone(missing['snapshot']['expected_wait_s'])
        reset=queue_engine.consume(packet(4,.3,.2,identity=100,reset=True))
        self.assertIsNone(reset['snapshot']['queue_people_estimate'])
        self.assertIsNone(reset['snapshot']['expected_wait_s'])
        for field in ('initial_inside','available_stalls','average_stall_use_s'):
            incomplete=copy.deepcopy(queue_config);incomplete[field]=None
            incomplete_engine=LineCrossingEngine(incomplete)
            for i in range(33):incomplete_result=queue_frame(incomplete_engine,i)
            self.assertEqual(incomplete_result['snapshot']['queue_people_estimate'],1)
            self.assertIsNone(incomplete_result['snapshot']['expected_wait_s'])
        broken=copy.deepcopy(draft)
        broken['distance_setting']['values']['10']=2
        with self.assertRaises(ValueError):normalize_web_calibration(broken)



if __name__=='__main__':unittest.main()
