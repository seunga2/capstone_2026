import json
import os
import unittest
from pathlib import Path
from types import SimpleNamespace

from calibration_bridge import LineCrossingEngine

BASE=Path(__file__).resolve().parent


class CountingDiagnosticsTest(unittest.TestCase):
    def test_discontinuous_same_id_is_not_a_person_crossing(self):
        for scale,fps in ((.5,5),(1,30),(2,60)):
            config={'reference_size':[int(1000*scale)]*2,'boundary':[[.5,.2],[.5,.8]],
                'entry_direction':[[.3,.5],[.7,.5]],'confidence':.1,
                'rules':{'max_observation_gap_s':.25,'forget_track_s':60}}
            def row(frame,x):
                return {'source_time_s':frame/fps,'source_frame_index':frame+1,
                    'counter_reset_required':False,'observations':[SimpleNamespace(
                        track_id=1,box=[(x-10)*scale,400*scale,(x+10)*scale,500*scale],confidence=.9)]}
            jump=LineCrossingEngine(config);jump.consume(row(0,350))
            result=jump.consume(row(1,650))
            self.assertEqual(result['entry_exit_events'],[])
            self.assertFalse(result['snapshot']['counts_complete'])
            self.assertEqual(result['crossing_diagnostics']['suppressed_track_jump'],1)
            for frame,x in enumerate((620,580,540,499),2):result=jump.consume(row(frame,x))
            self.assertEqual(result['snapshot']['entries'],0)
            self.assertEqual(result['snapshot']['exits'],1) # later continuous crossing still counts
            genuine=LineCrossingEngine(config);genuine.consume(row(0,480))
            self.assertEqual(genuine.consume(row(1,520))['snapshot']['entries'],1)
            touching=LineCrossingEngine(config);touching.consume(row(0,200))
            touching.consume(row(1,500))
            self.assertEqual(touching.consume(row(2,501))['snapshot']['entries'],0)

    def test_box_extent_changes_do_not_invent_crossings(self):
        for scale in (.5,1,2):
            config={'reference_size':[int(1000*scale)]*2,'boundary':[[.2,.5],[.8,.5]],
                'entry_direction':[[.5,.3],[.5,.7]],'confidence':.1,
                'rules':{'max_observation_gap_s':.25,'forget_track_s':60}}
            def row(t,top,bottom):
                return {'source_time_s':t,'source_frame_index':round(t*100)+1,'counter_reset_required':False,
                    'observations':[SimpleNamespace(track_id=1,box=[480*scale,top*scale,520*scale,bottom*scale],confidence=.9)]}
            grow=LineCrossingEngine(config);grow.consume(row(0,350,460))
            result=grow.consume(row(.1,350,530)) # box reveals legs, head stays still
            self.assertEqual(result['entry_exit_events'],[])
            self.assertFalse(result['snapshot']['counts_complete'])
            shrink=LineCrossingEngine(config);shrink.consume(row(0,350,540))
            self.assertEqual(shrink.consume(row(.1,350,460))['entry_exit_events'],[])
            genuine=LineCrossingEngine(config);genuine.consume(row(0,360,460))
            self.assertEqual(genuine.consume(row(.1,430,530))['entry_exit_events'][0]['type'],'entry')
            approach=LineCrossingEngine(config)
            for i,(top,bottom) in enumerate(((300,460),(302,475),(305,490),(308,505),(312,530))):
                result=approach.consume(row(i/10,top,bottom))
            self.assertEqual(result['snapshot']['entries'],1)

    def test_recorded_repeated_crossings_and_reviewed_entry(self):
        root=os.environ.get('CCTV_CROSSING_REPLAY_ROOT')
        if not root:self.skipTest('Recorded observations are optional')
        for name in ('kakao','ire'):
            folder=Path(root)/('anchor_fix_fresh_'+name)
            config=json.loads((folder/'resolved_config.json').read_text(encoding='utf-8'))
            engine=LineCrossingEngine(config);before=[];after=[]
            for line in (folder/'frames.jsonl').read_text(encoding='utf-8').splitlines():
                row=json.loads(line);before.extend(row['analysis']['entry_exit_events'])
                result=engine.consume({'source_time_s':row['time_s'],'source_frame_index':row['frame'],
                    'counter_reset_required':bool(row['reset_reasons']),
                    'observations':[SimpleNamespace(track_id=p['id'],box=p['xyxy'],confidence=p['confidence'])
                                    for p in row['tracked_persons']]})
                after.extend(result['entry_exit_events'])
                for event in result['entry_exit_events']:self.assertEqual(event['time_s'],row['time_s'])
                # This historical fixture predates the queue ID-recheck update.
                # Queue preservation is checked against the current observation
                # baseline in test_motion_replay, independently of this count audit.
            if name=='kakao':
                self.assertLess(len(after),len(before)) # suppression, not an assertion that all removed events were false
                self.assertGreater(result['crossing_diagnostics']['suppressed_boundary_jitter'],0)
            else:
                self.assertEqual([(e['type'],e['time_s']) for e in after],[(e['type'],e['time_s']) for e in before])
                reviewed=[e for e in after if 8<=e['time_s']<13.5]
                self.assertEqual(len(reviewed),1);self.assertEqual(reviewed[0]['type'],'entry')

    def test_immediate_crossing_spatial_rearm_and_small_jitter(self):
        for scale,rotate in ((1,False),(2,False),(1,True)):
            def point(x,y):return [1000-y,x] if rotate else [x,y]
            config={'reference_size':[1000*scale]*2,
                    'boundary':[[v/1000 for v in point(x,y)] for x,y in ((500,200),(500,800))],
                    'entry_direction':[[v/1000 for v in point(x,y)] for x,y in ((300,500),(700,500))],
                    'confidence':.1,'rules':{'max_observation_gap_s':.25,'forget_track_s':60}}
            def row(t,x,reset=False):
                x,y=point(x,500);x*=scale;y*=scale
                return {'source_time_s':t,'source_frame_index':round(t*100)+1,'counter_reset_required':reset,
                        'observations':[SimpleNamespace(track_id=1,box=[x-10*scale,y-100*scale,x+10*scale,y],confidence=.9)]}
            engine=LineCrossingEngine(config);engine.consume(row(0,460))
            entry=engine.consume(row(.1,501))
            self.assertEqual(entry['entry_exit_events'][0]['time_s'],.1)
            for i,x in enumerate((499,501,498,502,499),2):last=engine.consume(row(i/10,x))
            self.assertEqual(last['snapshot']['entries'],1)
            self.assertEqual(last['snapshot']['exits'],0)
            self.assertGreater(last['crossing_diagnostics']['suppressed_boundary_jitter'],0)
            engine.consume(row(.7,530))
            exit_row=engine.consume(row(.8,490))
            self.assertEqual(exit_row['entry_exit_events'][0]['type'],'exit')
            self.assertEqual(exit_row['entry_exit_events'][0]['time_s'],.8)
            self.assertEqual(engine.consume(row(.9,530,True))['entry_exit_events'],[])
            near=LineCrossingEngine(config)
            for i,x in enumerate((499,501,498,502,499,501)):last=near.consume(row(i/10,x))
            self.assertEqual((last['snapshot']['entries'],last['snapshot']['exits']),(0,0))

    def test_short_same_id_occlusion_requires_unique_plausible_near_line_motion(self):
        config={'reference_size':[1000,1000],'boundary':[[.5,.2],[.5,.8]],
                'entry_direction':[[.3,.5],[.7,.5]],'confidence':.1,
                'rules':{'max_observation_gap_s':.25,'forget_track_s':60}}
        def row(t,x=None,identity=1,crowded=False,reset=False):
            people=[] if x is None else [SimpleNamespace(track_id=identity,box=[x-10,400,x+10,500],confidence=.9)]
            if crowded:people.append(SimpleNamespace(track_id=9,box=[x-9,400,x+11,500],confidence=.9))
            return {'source_time_s':t,'source_frame_index':round(t*100)+1,'counter_reset_required':reset,'observations':people}
        def prepared():
            engine=LineCrossingEngine(config)
            for t,x in ((0,460),(.1,480),(.2,None),(.3,None),(.4,None)):engine.consume(row(t,x))
            return engine
        engine=prepared();result=engine.consume(row(.5,520))
        self.assertEqual(result['snapshot']['entries'],1)
        self.assertEqual(result['entry_exit_events'][0]['continuity'],'short_same_id_gap')
        self.assertEqual(result['crossing_diagnostics']['short_gap_crossings'],1)
        self.assertFalse(result['snapshot']['counts_complete'])
        self.assertEqual(prepared().consume(row(.5,520,identity=2))['entry_exit_events'],[])
        self.assertEqual(prepared().consume(row(.5,520,crowded=True))['entry_exit_events'],[])
        self.assertEqual(prepared().consume(row(.5,720))['entry_exit_events'],[])
        self.assertEqual(prepared().consume(row(.5,520,reset=True))['entry_exit_events'],[])
        long=prepared()
        for t in (.5,.6,.7,.8,.9):long.consume(row(t))
        self.assertEqual(long.consume(row(1.,520))['entry_exit_events'],[])
        # A temporarily cropped box must not shrink the rearm zone into jitter.
        crop=LineCrossingEngine(config)
        crop.consume(row(0,460));crop.consume(row(.1,501))
        tiny=row(.2,504);tiny['observations'][0].box[1]=480
        crop.consume(tiny)
        reverse=row(.3,499);reverse['observations'][0].box[1]=480
        self.assertEqual(crop.consume(reverse)['snapshot']['exits'],0)
        # Each person has independent rearm state: simultaneous entries both count.
        parallel=LineCrossingEngine(config)
        for t,x in ((0,460),(.1,501)):
            packet=row(t,x)
            packet['observations'].append(SimpleNamespace(track_id=2,box=[x-10,500,x+10,600],confidence=.9))
            result=parallel.consume(packet)
        self.assertEqual(result['snapshot']['entries'],2)

    def test_confirmed_and_unconfirmed_crossings_plus_current_recording(self):
        config={'reference_size':[1000,1000],'boundary':[[.5,.2],[.5,.8]],
                'entry_direction':[[.3,.5],[.7,.5]],'initial_inside':0,'confidence':.1,
                'rules':{'side_confirm_s':.2,'boundary_margin':.005,'max_observation_gap_s':.25,'forget_track_s':60}}
        def row(t,x=None):
            obs=[] if x is None else [SimpleNamespace(track_id=1,box=[x*1000-10,400,x*1000+10,500],confidence=.9)]
            return {'source_time_s':t,'source_frame_index':round(t*100)+1,'observations':obs,'counter_reset_required':False}
        normal=LineCrossingEngine(config)
        for t,x in [(0,.4),(.1,.4),(.21,.4),(.3,.6),(.4,.6),(.51,.6)]:result=normal.consume(row(t,x))
        self.assertEqual(result['snapshot']['entries'],1)
        self.assertEqual(result['crossing_diagnostics']['confirmed'],1)
        missing_after=LineCrossingEngine(config)
        for t,x in [(0,.4),(.1,.4),(.21,.4),(.3,.502),(.4,None),(.5,None),(.6,None)]:result=missing_after.consume(row(t,x))
        self.assertEqual(result['snapshot']['entries'],1)
        self.assertEqual(result['crossing_diagnostics']['confirmed'],1)
        self.assertEqual(result['snapshot']['inside_estimate'],1)
        missing_before=LineCrossingEngine(config)
        missing_before.consume(row(0,.498));result=missing_before.consume(row(.1,.502))
        self.assertEqual(result['snapshot']['entries'],0)
        self.assertEqual(result['crossing_diagnostics']['unconfirmed_origin'],1)
        self.assertEqual(result['crossing_diagnostics']['side_confirm_s'],0)
        # Touching the line counts only on reaching the opposite side.
        touch=LineCrossingEngine(config)
        touch.consume(row(0,.4))
        self.assertEqual(touch.consume(row(.04,.5))['entry_exit_events'],[])
        self.assertEqual(touch.consume(row(.08,.501))['snapshot']['entries'],1)
        self.assertEqual(touch.consume(row(.12,.501))['entry_exit_events'],[])
        self.assertEqual(touch.consume(row(.16,.499))['snapshot']['exits'],0)
        touch.consume(row(.2,.52))
        self.assertEqual(touch.consume(row(.24,.49))['snapshot']['exits'],1)
        # A new ID or missing source interval cannot invent a crossing.
        gap=LineCrossingEngine(config)
        gap.consume(row(0,.4))
        self.assertEqual(gap.consume(row(.4,.6))['entry_exit_events'],[])



if __name__=='__main__':unittest.main()
