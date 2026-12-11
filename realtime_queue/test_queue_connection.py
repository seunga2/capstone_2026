"""Queue border evidence may reconnect waiters without moving calibration."""
import copy
import json
import os
import unittest
from pathlib import Path
from types import SimpleNamespace

from calibration_bridge import (CorridorQueueEstimator,LineCrossingEngine,
    normalize_web_calibration,observed_distance_occupancy,queue_congestion)

BASE=Path(__file__).resolve().parent


class QueueConnectionTest(unittest.TestCase):
    def test_box_jitter_without_foot_travel_does_not_force_post_walk_recheck(self):
        for scale,rotate in ((1,False),(.5,False),(2,True)):
            with self.subTest(scale=scale,rotate=rotate):
                size=int(1000*scale)
                def point(x,y):
                    if rotate:x,y=1000-y,x
                    return [x*scale,y*scale]
                config={'reference_size':[size]*2,'confidence':.1,
                    'rules':{'max_observation_gap_s':.25,'waiting_confirm_s':3.},
                    'web_calibration':{'lines':{key:[[p[0]/size,p[1]/size]
                        for p in (point(400,y),point(600,y))] for key,y in
                        [('queue_start',100),('5',300),('10',500),('15',700)]},
                        'distance_setting':{'mode':'user_defined','values':{'5':5,'10':10,'15':15}}}}
                estimator=CorridorQueueEstimator(config)
                def frame(i):
                    t=i/10;people=[]
                    # Waiter 3 stands still, but for 0.8 s its detected foot point
                    # alternates by 0.12 body height, as unstable boxes do. Walker
                    # 90 really travels, then stops behind the queue.
                    jitter=12 if 5<=i<13 and (i//2)%2 else 0
                    for identity,y in ((1,150),(2,280),(3,410)):
                        x,yy=point(500+(jitter if identity==3 else 0),y)
                        people.append(SimpleNamespace(track_id=identity,box=[x-20*scale,yy-100*scale,x+20*scale,yy],confidence=.9))
                    x,yy=point(min(300+200*t,500),540)
                    people.append(SimpleNamespace(track_id=90,box=[x-20*scale,yy-100*scale,x+20*scale,yy],confidence=.9))
                    return estimator.update(t,people,observed_distance_occupancy(config,people))
                for i in range(22):result=frame(i)
                self.assertFalse(estimator.tracks[3]['walked'])
                self.assertIn(3,result['candidate_track_ids'])
                self.assertNotIn(3,result['post_walk_pending_track_ids'])
                # The real walker who stopped still needs the full dwell recheck.
                self.assertTrue(estimator.tracks[90]['walked'])
                self.assertNotIn(90,result['candidate_track_ids'])
    def test_paused_walker_blocks_count_only_when_it_could_link_to_queue(self):
        for scale,rotate in ((1,False),(.5,False),(2,True)):
            for near in (False,True):
                with self.subTest(scale=scale,rotate=rotate,near=near):
                    size=int(1000*scale)
                    def point(x,y):
                        if rotate:x,y=1000-y,x
                        return [x*scale,y*scale]
                    config={'reference_size':[size]*2,'confidence':.1,
                        'rules':{'max_observation_gap_s':.25,'waiting_confirm_s':3.},
                        'web_calibration':{'lines':{key:[[p[0]/size,p[1]/size]
                            for p in (point(400,y),point(600,y))] for key,y in
                            [('queue_start',100),('5',300),('10',500),('15',700)]},
                            'distance_setting':{'mode':'user_defined','values':{'5':5,'10':10,'15':15}}}}
                    estimator=CorridorQueueEstimator(config)
                    # Walker crosses the corridor, then stops either just behind the
                    # queue tail or far down the corridor away from it.
                    stop_y=520 if near else 690
                    def frame(t):
                        positions=[(1,500,150),(2,500,280),(3,500,410)]
                        walker_x=300+120*min(t,2.)
                        positions.append((90,walker_x,stop_y))
                        people=[]
                        for identity,x,y in positions:
                            x,y=point(x,y)
                            people.append(SimpleNamespace(track_id=identity,box=[x-20*scale,y-100*scale,x+20*scale,y],confidence=.9))
                        return estimator.update(t,people,observed_distance_occupancy(config,people))
                    for i in range(41):result=frame(i/10)
                    self.assertEqual(result['candidate_track_ids'],[1,2,3])
                    self.assertNotIn(90,result['candidate_track_ids'])
                    if near:
                        self.assertEqual(result['post_walk_pending_track_ids'],[90])
                        self.assertIsNone(result['queue_people_estimate'])
                    else:
                        self.assertEqual(result['post_walk_unlinked_track_ids'],[90])
                        self.assertEqual(result['queue_people_estimate'],3)

    def test_edge_overshoot_or_bad_frame_does_not_erase_queue_history(self):
        """Detector/tracker artefacts elsewhere must not reset confirmed dwell."""
        for scale,rotate in ((1,False),(.5,False),(2,True)):
            with self.subTest(scale=scale,rotate=rotate):
                size=int(1000*scale)
                def point(x,y):
                    if rotate:x,y=1000-y,x
                    return [x*scale,y*scale]
                config={'reference_size':[size]*2,'confidence':.1,
                    'rules':{'max_observation_gap_s':.25,'waiting_confirm_s':3.},
                    'web_calibration':{'lines':{key:[[p[0]/size,p[1]/size]
                        for p in (point(400,y),point(600,y))] for key,y in
                        [('queue_start',100),('5',300),('10',500),('15',700)]},
                        'distance_setting':{'mode':'user_defined','values':{'5':5,'10':10,'15':15}}}}
                original=copy.deepcopy(config)
                estimator=CorridorQueueEstimator(config)
                def frame(t,edge=None,bad=False,member_off_frame=False):
                    people=[]
                    for identity,y in ((1,150),(2,280),(3,410)):
                        x,yy=point(500,y)
                        people.append(SimpleNamespace(track_id=identity,box=[x-20*scale,yy-100*scale,x+20*scale,yy],confidence=.9))
                    if member_off_frame:
                        # A tracked member's predicted box leaves the frame well past tolerance.
                        people[2]=SimpleNamespace(track_id=3,box=[size+30,10,size+70,110],confidence=.9)
                    if edge is not None:
                        # Pedestrian far from the queue; box predicted past the frame edge.
                        people.append(SimpleNamespace(track_id=50,box=[10,size-80,50,size+edge],confidence=.9))
                    if bad:people.append(SimpleNamespace(track_id=60,box=[5,5,5,5],confidence=.9))
                    occupancy=observed_distance_occupancy(config,people)
                    return occupancy,estimator.update(t,people,occupancy)
                for i in range(36):occupancy,result=frame(i/10)
                self.assertEqual(result['candidate_track_ids'],[1,2,3])
                self.assertEqual(result['queue_people_estimate'],3)
                # Sub-pixel overshoot is clamped; geometry and queue stay valid.
                occupancy,result=frame(3.6,edge=.1)
                self.assertEqual(occupancy['status'],'observed_only')
                self.assertEqual(result['confirmed_track_ids'],[1,2,3])
                # A clearly unlocated box is excluded and flagged, not counted.
                occupancy,result=frame(3.7,edge=40)
                self.assertEqual(occupancy['status'],'observed_only')
                self.assertEqual(occupancy['unlocated_track_ids'],[50])
                self.assertEqual(result['confirmed_track_ids'],[1,2,3])
                self.assertIsNone(result['queue_people_estimate'])
                self.assertEqual(result['unlocated_track_ids'],[50])
                # One invalid observation frame holds, but does not reuse, history.
                occupancy,result=frame(3.8,bad=True)
                self.assertTrue(occupancy['transient'])
                self.assertTrue(result['history_held'])
                self.assertIsNone(result['queue_people_estimate'])
                occupancy,result=frame(3.9)
                self.assertEqual(result['confirmed_track_ids'],[1,2,3])
                self.assertEqual(result['queue_people_estimate'],3)
                # A member whose foot leaves the frame is uncertain, never counted.
                occupancy,result=frame(4.0,member_off_frame=True)
                self.assertNotIn(3,result['candidate_track_ids'])
                self.assertIn(3,result['temporarily_missing_track_ids'])
                self.assertIsNone(result['queue_people_estimate'])
                # Long runs of invalid frames still expire per-track evidence.
                for i in range(10):frame(4.1+i/10,bad=True)
                occupancy,result=frame(5.1)
                self.assertEqual(result['confirmed_track_ids'],[])
                # Real source resets still clear held history.
                estimator.update(5.2,[],observed_distance_occupancy(config,[]),reset=True)
                self.assertEqual(estimator.tracks,{})
                self.assertEqual(config,original)

    def test_id_recheck_does_not_merge_visible_people_or_survive_source_reset(self):
        config={'reference_size':[1000,1000],'confidence':.1,
            'rules':{'max_observation_gap_s':.25,'waiting_confirm_s':3.},
            'web_calibration':{'lines':{'queue_start':[[.4,.1],[.6,.1]],'5':[[.4,.3],[.6,.3]],
                '10':[[.4,.5],[.6,.5]],'15':[[.4,.7],[.6,.7]]},
                'distance_setting':{'mode':'user_defined','values':{'5':5,'10':10,'15':15}}}}
        estimator=CorridorQueueEstimator(config)
        def update(t,replace=False,reset=False):
            positions=[(1,500,150),(2,500,280),(3,500,410),
                       (290 if replace else 90,450+60*min(t,2),540)]
            if t>=2.4:positions.append((190,540,530))
            people=[SimpleNamespace(track_id=j,box=[x-20,y-100,x+20,y],confidence=.9) for j,x,y in positions]
            return estimator.update(t,people,observed_distance_occupancy(config,people),reset)
        for i in range(31):result=update(i/10)
        self.assertIn(190,result['candidate_track_ids'])
        self.assertFalse(estimator.tracks[190]['walked']) # nearby old ID remains visible: no inherited walk
        self.assertEqual(result['id_change_recheck_track_ids'],[])
        result=update(3.1,replace=True)
        self.assertIn(290,result['id_change_recheck_track_ids'])
        self.assertNotIn(290,result['candidate_track_ids'])
        result=update(3.2,replace=True,reset=True)
        self.assertEqual(result['id_change_recheck_track_ids'],[])
        self.assertFalse(estimator.tracks[290]['walked'])
        self.assertEqual(result['candidate_track_ids'],[])

    def test_stopped_passers_need_new_dwell_without_bridging_the_queue(self):
        for fps,scale,rotate,change_ids in ((5,1,False,False),(10,.5,False,False),(30,2,True,False),
                                          (5,1,False,True),(10,.5,False,True),(30,2,True,True)):
            with self.subTest(fps=fps,scale=scale,rotate=rotate,change_ids=change_ids):
                def point(x,y):
                    if rotate:x,y=1000-y,x
                    return [x*scale,y*scale]
                config={'reference_size':[int(1000*scale)]*2,'confidence':.1,
                    'rules':{'max_observation_gap_s':.25,'waiting_confirm_s':3.},
                    'web_calibration':{'lines':{key:[[p[0]/(1000*scale),p[1]/(1000*scale)]
                        for p in (point(400,y),point(600,y))] for key,y in
                        [('queue_start',100),('5',300),('10',500),('15',700)]},
                        'distance_setting':{'mode':'user_defined','values':{'5':5,'10':10,'15':15}}}}
                estimator=CorridorQueueEstimator(config);original=copy.deepcopy(config)
                def update(i):
                    t=i/fps;advance=20*max(0,t-8)
                    positions=[(j,500,y-advance) for j,y in enumerate((150,280,410),1)]
                    # 90 pauses for two seconds then resumes; 91 actually stays.
                    positions.extend([(90,450+60*min(t,2)+60*max(t-4,0),540),
                        (91,550-60*min(t,2),475-advance),(99,600,650)])
                    people=[]
                    for identity,x,y in positions:
                        if identity==90 and 3.15<t<3.55:continue # short same-ID occlusion while stopped
                        if change_ids and t>=2.3 and identity in (90,91):identity+=100
                        x,y=point(x,y)
                        people.append(SimpleNamespace(track_id=identity,box=[x-20*scale,y-100*scale,x+20*scale,y],confidence=.9))
                    return estimator.update(t,people,observed_distance_occupancy(config,people))
                for i in range(4*fps+1):
                    result=update(i)
                    if i/fps>=3:
                        self.assertNotIn(190 if change_ids else 90,result['candidate_track_ids'])
                        self.assertNotIn(191 if change_ids else 91,result['candidate_track_ids'])
                        self.assertNotIn(99,result['candidate_track_ids']) # a held passer cannot bridge a disconnected person
                        self.assertNotIn(190 if change_ids else 90,result['distance_evidence_track_ids'])
                for i in range(4*fps+1,8*fps+1):result=update(i)
                self.assertEqual(set(result['candidate_track_ids']),{1,2,3,191 if change_ids else 91})
                for i in range(8*fps+1,9*fps+1):result=update(i)
                self.assertEqual(set(result['candidate_track_ids']),{1,2,3,191 if change_ids else 91})
                self.assertEqual(result['candidate_track_ids'],result['distance_evidence_track_ids'])
                self.assertEqual(config,original)

    def test_queue_motion_is_stable_across_sampling_scale_and_direction(self):
        for fps,scale,rotate in ((5,1,False),(10,1,False),(30,1,False),(60,1,False),(30,.5,False),(30,2,True)):
            with self.subTest(fps=fps,scale=scale,rotate=rotate):
                def point(x,y):
                    if rotate:x,y=1000-y,x
                    return [x*scale,y*scale]
                config={'reference_size':[int(1000*scale)]*2,'confidence':.1,
                    'rules':{'max_observation_gap_s':.25,'waiting_confirm_s':3.},
                    'web_calibration':{'lines':{key:[[p[0]/(1000*scale),p[1]/(1000*scale)]
                        for p in (point(400,y),point(600,y))] for key,y in
                        [('queue_start',100),('5',300),('10',500),('15',700)]},
                        'distance_setting':{'mode':'user_defined','values':{'5':5,'10':10,'15':15}}}}
                original=copy.deepcopy(config);estimator=CorridorQueueEstimator(config)
                def update(i,hide_head=False,reset=False):
                    t=i/fps;jitter=2 if i%2 else -2
                    positions=[(j,500,y) for j,y in enumerate((150,280,410,540,670),1)]
                    if hide_head:positions=positions[1:]
                    # Slow continuous walkers overlap the queue corridor.
                    positions.extend([(90,450+25*t,350),(91,550-25*t,475),(98,850,550)])
                    people=[]
                    for identity,x,y in positions:
                        x,y=point(x+jitter,y+jitter)
                        people.append(SimpleNamespace(track_id=identity,box=[x-20*scale,y-100*scale,x+20*scale,y],confidence=.9))
                    return estimator.update(t,people,observed_distance_occupancy(config,people),reset)
                for i in range(4*fps+1):result=update(i)
                self.assertEqual(set(result['candidate_track_ids']),{1,2,3,4,5})
                self.assertFalse({90,91,98}.intersection(result['candidate_track_ids']))
                self.assertEqual(result['candidate_track_ids'],result['distance_evidence_track_ids'])
                for i in range(4*fps+1,5*fps+1):result=update(i,hide_head=True)
                self.assertEqual(set(result['candidate_track_ids']),{2,3,4,5})
                self.assertTrue({2,3,4,5}.issubset(result['retained_anchor_track_ids']))
                result=update(5*fps+1,hide_head=True,reset=True)
                self.assertEqual(result['candidate_track_ids'],[])
                self.assertEqual(config,original)

    def test_mature_observed_tail_survives_head_occlusion_but_not_departure_or_cut(self):
        for scale,rotate in ((1,False),(2,False),(1,True)):
            def point(x,y):
                if rotate:x,y=1000-y,x
                return [x*scale,y*scale]
            config={'reference_size':[1000*scale]*2,'confidence':.1,
                'rules':{'max_observation_gap_s':.25,'waiting_confirm_s':3.},
                'web_calibration':{'lines':{key:[[x/1000,y/1000] for x,y in (
                    ((1000-y,x) if rotate else (x,y)) for x,y in ((400,value),(600,value)))]
                    for key,value in (('queue_start',100),('5',300),('10',500),('15',700))},
                    'distance_setting':{'mode':'user_defined','values':{'5':5,'10':10,'15':15}}}}
            untouched=copy.deepcopy(config);engine=CorridorQueueEstimator(config)
            def frame(t,hide_head=False,depart=False,reset=False):
                positions=[(1,500,150),(2,500,280),(3,500,410),(90,850,500),(91,590,900)]
                if hide_head:positions=[p for p in positions if p[0]!=1]
                if depart:positions=[(j,850 if j in (2,3) else x,y) for j,x,y in positions]
                positions.append((92,560,250+60*t)) # never-stopped passer inside corridor
                people=[]
                for identity,x,y in positions:
                    x,y=point(x,y)
                    people.append(SimpleNamespace(track_id=identity,box=[x-20*scale,y-100*scale,x+20*scale,y],confidence=.9))
                return engine.update(t,people,observed_distance_occupancy(config,people),reset)
            for i in range(36):result=frame(i/10)
            self.assertEqual(set(result['candidate_track_ids']),{1,2,3})
            for i in range(36,66):
                result=frame(i/10,hide_head=True)
                self.assertEqual(set(result['candidate_track_ids']),{2,3})
                self.assertNotIn(1,result['candidate_track_ids']) # hidden people never added
                self.assertTrue({2,3}.issubset(result['retained_anchor_track_ids']))
                self.assertFalse({90,91,92}.intersection(result['candidate_track_ids']))
            result=frame(6.6,hide_head=True,depart=True)
            self.assertEqual(result['candidate_track_ids'],[])
            result=frame(6.7,hide_head=True,reset=True)
            self.assertEqual(result['retained_anchor_track_ids'],[])
            self.assertEqual(result['candidate_track_ids'],[])
            # A newly observed isolated tail cannot inherit old queue membership.
            for i in range(68,105):result=frame(i/10,hide_head=True)
            self.assertEqual(result['candidate_track_ids'],[])
            self.assertEqual(config,untouched)

    def test_reviewed_queue_members_and_persistent_duplicate_boxes(self):
        import math
        # Synthetic duplicate alias versus a genuinely separate adjacent person.
        config={'reference_size':[1000,1000],'confidence':.1,
            'rules':{'max_observation_gap_s':.25,'waiting_confirm_s':3.},
            'web_calibration':{'lines':{'queue_start':[[.4,.1],[.6,.1]],'5':[[.4,.3],[.6,.3]],
                '10':[[.4,.5],[.6,.5]],'15':[[.4,.7],[.6,.7]]},
                'distance_setting':{'mode':'user_defined','values':{'5':5,'10':10,'15':15}}}}
        estimator=CorridorQueueEstimator(config)
        for i in range(20):
            positions=[(j,500,y) for j,y in enumerate((150,250,350,450,550,650),1)]
            positions.extend([(101,502,450),(201,525,450)])
            people=[SimpleNamespace(track_id=j,box=[x-20,y-100,x+20,y],confidence=.9) for j,x,y in positions]
            result=estimator.update(i/10,people,observed_distance_occupancy(config,people))
        self.assertEqual(result['candidate_people'],7)
        self.assertEqual(result['suppressed_duplicate_track_ids'],[101])
        self.assertIn(201,result['candidate_track_ids'])
        fixture=os.environ.get('CCTV_QUEUE_REVIEW')
        if not fixture:return
        folder=Path(fixture)
        review=json.loads((BASE/'queue_review_fixture.json').read_text(encoding='utf-8'))
        summary=json.loads((folder/'summary.json').read_text(encoding='utf-8'))
        self.assertEqual(summary['source_sha256'],review['source_sha256'])
        rows=[json.loads(x) for x in (folder/'frames.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertAlmostEqual(rows[-1]['time_s'],review['source_time_s'])
        config=json.loads((folder/'resolved_config.json').read_text(encoding='utf-8'))
        original=copy.deepcopy(config)
        results=[]
        for support in (False,True):
            chosen=copy.deepcopy(config)
            if not support:chosen['rules'].update(queue_support_body_heights=0,queue_edge_margin_box_widths=0)
            engine=LineCrossingEngine(chosen)
            for row in rows:
                result=engine.consume({'source_time_s':row['time_s'],'source_frame_index':row['frame'],
                    'counter_reset_required':bool(row['reset_reasons']),
                    'observations':[SimpleNamespace(track_id=o['id'],box=o['xyxy'],confidence=o['confidence'])
                                    for o in row['tracked_persons']]})
                q=result['queue_estimate']
                self.assertTrue(set(q.get('support_member_track_ids',[])).issubset(q.get('confirmed_track_ids',[])))
                self.assertEqual(q.get('candidate_track_ids',[]),q.get('distance_evidence_track_ids',[]))
            results.append(result)
        def matches(result,points):
            identities=set(result['queue_estimate']['candidate_track_ids'])
            people=[o for o in rows[-1]['tracked_persons'] if o['id'] in identities]
            hit=[]
            for point in points:
                near=[o for o in people if math.dist(point,((o['xyxy'][0]+o['xyxy'][2])/2,o['xyxy'][3]))
                      <=review['match_radius_body_heights']*(o['xyxy'][3]-o['xyxy'][1])]
                if near:
                    closest=min(near,key=lambda o:math.dist(point,((o['xyxy'][0]+o['xyxy'][2])/2,o['xyxy'][3])))
                    people.remove(closest)
                hit.append(int(bool(near)))
            return hit
        before,after=results
        before_hits=matches(before,review['queue_footpoints']);after_hits=matches(after,review['queue_footpoints'])
        self.assertTrue(all(count==1 for count in after_hits))
        self.assertGreater(sum(bool(n) for n in after_hits),sum(bool(n) for n in before_hits))
        self.assertEqual(matches(after,review['outside_footpoints']),[0]*len(review['outside_footpoints']))
        point=review['duplicate_footpoint']
        duplicate_matches=[o for o in rows[-1]['tracked_persons'] if o['id'] in after['queue_estimate']['candidate_track_ids']
            and math.dist(point,((o['xyxy'][0]+o['xyxy'][2])/2,o['xyxy'][3]))<=.15*(o['xyxy'][3]-o['xyxy'][1])]
        self.assertEqual(len(duplicate_matches),1)
        self.assertEqual(after['distance_occupancy']['bands'],before['distance_occupancy']['bands'])
        self.assertTrue(after['queue_estimate']['suppressed_duplicate_track_ids'])
        self.assertEqual(config,original)
        report={'scope':review['scope'],'reviewed_positive_cases':len(after_hits),
                'before_matched':sum(bool(n) for n in before_hits),'after_matched':sum(bool(n) for n in after_hits),
                'reviewed_outside_cases':len(review['outside_footpoints']),'outside_counted':0,
                'estimated_visible_queue':after['queue_estimate']['candidate_people'],
                'suppressed_duplicate_ids':after['queue_estimate']['suppressed_duplicate_track_ids']}
        (BASE/'outputs/queue_visual_review_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(report,ensure_ascii=True))

    def test_common_queue_evidence_excludes_slow_passers_and_keeps_short_occlusion(self):
        for scale,rotate in ((1,False),(2,False),(1,True)):
            def point(x,y):
                if rotate:x,y=1000-y,x
                return [x*scale,y*scale]
            draft={'schema_version':2,'coordinate_space':'source_pixels','reference_size':[1000*scale]*2,
                'lines':{key:[point(*a),point(*b)] for key,a,b in (
                    ('boundary',(950,100),(950,900)),('entry_direction',(900,500),(1000,500)),
                    ('queue_start',(400,100),(600,100)),('5',(400,300),(600,300)),
                    ('10',(400,500),(600,500)),('15',(400,700),(600,700)))},
                'distance_setting':{'mode':'user_defined','reference':'queue_start','origin_m':0,
                    'units':'m','values':{'5':5,'10':10,'15':15}}}
            config={**normalize_web_calibration(draft),'confidence':.1,
                    'rules':{'max_observation_gap_s':.25,'waiting_confirm_s':3.}}
            original=copy.deepcopy(config)
            engine=CorridorQueueEstimator(config)
            def update(t,hidden=(),depart=False):
                positions=[(j,500,y) for j,y in enumerate((150,250,350,450,550,650,750),1)]
                if depart:positions=[(j,650 if j==1 else x,y) for j,x,y in positions]
                positions.extend([(90,450+25*t,350),(91,550,200+80*t),
                                  (92,590,950),(93,500,80),(94,650,450),(95,850,450)])
                people=[]
                for identity,x,y in positions:
                    if identity in hidden:continue
                    x,y=point(x,y)
                    people.append(SimpleNamespace(track_id=identity,confidence=.9,
                        box=[x-20*scale,y-100*scale,x+20*scale,y]))
                distance=observed_distance_occupancy(config,people)
                return engine.update(t,people,distance),distance
            for i in range(26):result,distance=update(i/10)
            self.assertEqual(set(result['candidate_track_ids']),set(range(1,8)))
            self.assertEqual(result['queue_people_estimate'],7)
            self.assertEqual(result['candidate_track_ids'],result['distance_evidence_track_ids'])
            self.assertIn(90,result['moving_track_ids']) # slow continuous passer inside corridor
            self.assertIn(91,result['moving_track_ids'])
            self.assertIn(92,result['disconnected_track_ids'])
            # New estimate is already usable before the old 3-second gate.
            self.assertEqual(result['confirmed_people'],0)
            for i in (26,27,28):result,_=update(i/10,hidden=(4,))
            self.assertNotIn(4,result['candidate_track_ids'])
            self.assertIsNone(result['queue_people_estimate'])
            result,_=update(2.9)
            self.assertIn(4,result['candidate_track_ids']) # same-ID, nearby reappearance
            self.assertEqual(result['queue_people_estimate'],7)
            result,_=update(3.,depart=True)
            self.assertNotIn(1,result['candidate_track_ids']) # visible outside leaves immediately
            self.assertEqual(config,original)

    def test_border_connections_without_passers_or_line_changes(self):
        for scale,rotate in ((1,False),(2,False),(1,True)):
            def point(x,y):
                if rotate:x,y=1000-y,x
                return [x*scale,y*scale]
            draft={'schema_version':2,'coordinate_space':'source_pixels',
                'reference_size':[1000*scale,1000*scale],
                'lines':{key:[point(*a),point(*b)] for key,a,b in (
                    ('boundary',(950,100),(950,900)),('entry_direction',(900,500),(1000,500)),
                    ('queue_start',(400,100),(600,100)),('5',(400,300),(600,300)),
                    ('10',(400,500),(600,500)),('15',(400,700),(600,700)))},
                'distance_setting':{'mode':'user_defined','reference':'queue_start','origin_m':0,
                    'units':'m','values':{'5':5,'10':10,'15':15}}}
            config={**normalize_web_calibration(draft),'confidence':.1,
                    'rules':{'max_observation_gap_s':.25,'waiting_confirm_s':3.}}
            original=copy.deepcopy(config)
            def observations(i):
                positions=[(1,500,150),(2,550,270),(3,620,380),(4,550,490),
                           (5,500,610),(6,500,730),(8,640,800),(9,850,500),
                           (10,620,300+8*i),(11,500,80)]
                people=[]
                for identity,x,y in positions:
                    x,y=point(x,y)
                    people.append(SimpleNamespace(track_id=identity,confidence=.9,
                        box=[x-20*scale,y-120*scale,x+20*scale,y]))
                return people
            def run(margin):
                chosen=copy.deepcopy(config);chosen['rules']['queue_edge_margin_box_widths']=margin
                chosen['rules']['queue_support_body_heights']=.85 if margin else 0.
                queue=CorridorQueueEstimator(chosen)
                for i in range(34):
                    people=observations(i);distance=observed_distance_occupancy(chosen,people)
                    estimate=queue.update(i/10,people,distance)
                return chosen,distance,estimate,queue
            strict,strict_distance,strict_queue,_=run(0)
            tolerant,distance,estimate,engine=run(1)
            # Add a queue-specific border candidate, preserving strict distance bins.
            self.assertEqual(distance['bands'],strict_distance['bands'])
            self.assertEqual(distance['within'],strict_distance['within'])
            self.assertIn(3,distance['queue_border_candidate_track_ids'])
            self.assertEqual(set(estimate['candidate_track_ids']),{1,2,3,4,5,6})
            self.assertEqual(estimate['queue_people_estimate'],6)
            self.assertIn(3,estimate['support_member_track_ids'])
            self.assertNotIn(3,estimate['connection_only_track_ids'])
            self.assertNotIn(3,distance['queue_candidate_track_ids'])
            self.assertNotIn(3,distance['track_reached_m'])
            self.assertLess(strict_queue['candidate_people'],estimate['candidate_people'])
            self.assertFalse({8,9,10,11}.intersection(estimate['candidate_track_ids']))
            self.assertEqual(queue_congestion(tolerant,distance,estimate)['level'],'very_congested')
            self.assertNotEqual(queue_congestion(strict,strict_distance,strict_queue)['level'],'very_congested')
            self.assertEqual(config,original)
            # A visible member leaving the corridor is removed immediately.
            departed=observations(34)
            member=next(p for p in departed if p.track_id==1)
            x,y=point(620,150)
            member.box=[x-20*scale,y-120*scale,x+20*scale,y]
            left=engine.update(3.4,departed,observed_distance_occupancy(tolerant,departed))
            self.assertNotIn(1,left['candidate_track_ids']) # moved outside faster than a waiter
            # Missing waiters remain unknown; the border allowance never invents observations.
            empty=observed_distance_occupancy(tolerant,[])
            missing=engine.update(3.5,[],empty)
            self.assertIsNone(missing['queue_people_estimate'])
            self.assertEqual(queue_congestion(tolerant,empty,missing)['status'],'unknown')

        reports=[]
        fixtures=[]
        if os.environ.get('CCTV_QUEUE_PRIMARY'):
            fixtures.append(('recorded_view_a',Path(os.environ['CCTV_QUEUE_PRIMARY']),None))
        if os.environ.get('CCTV_QUEUE_SECONDARY'):
            fixtures.append(('recorded_view_b',Path(os.environ['CCTV_QUEUE_SECONDARY']),
                             Path(os.environ['CCTV_QUEUE_SECONDARY_CAMERA'])))
        for name,folder,camera_path in fixtures:
            config=json.loads((folder/'resolved_config.json').read_text(encoding='utf-8'))
            if camera_path:config.update(normalize_web_calibration(json.loads(camera_path.read_text(encoding='utf-8'))))
            untouched=copy.deepcopy(config)
            rows=[json.loads(line) for line in (folder/'frames.jsonl').read_text(encoding='utf-8').splitlines()]
            results=[]
            for margin in (0,1):
                chosen=copy.deepcopy(config);chosen['rules']['queue_edge_margin_box_widths']=margin
                chosen['rules']['queue_support_body_heights']=.85 if margin else 0.
                engine=LineCrossingEngine(chosen)
                for row in rows:
                    result=engine.consume({'source_time_s':row['time_s'],'source_frame_index':row['frame'],
                        'counter_reset_required':bool(row['reset_reasons']),
                        'observations':[SimpleNamespace(track_id=p['id'],box=p['xyxy'],confidence=p['confidence'])
                                        for p in row['tracked_persons']]})
                    self.assertTrue(set(result['queue_estimate'].get('candidate_track_ids',[])).issubset(
                        set(result['distance_occupancy'].get('queue_candidate_track_ids',[])) |
                        set(result['queue_estimate'].get('support_member_track_ids',[]))))
                    for event in result['entry_exit_events']:
                        self.assertEqual(event['time_s'],row['time_s'])
                results.append(result)
            before,after=results
            for result in results:
                self.assertTrue(set(result['queue_estimate'].get('support_member_track_ids',[])).issubset(
                                result['distance_occupancy'].get('queue_border_candidate_track_ids',[])))
            self.assertEqual(after['distance_occupancy']['bands'],before['distance_occupancy']['bands'])
            self.assertEqual(config,untouched)
            self.assertGreaterEqual(after['queue_estimate']['candidate_people'],before['queue_estimate']['candidate_people'])
            self.assertGreater(after['queue_estimate']['candidate_people'],0)
            reports.append({'video':name,'frames':len(rows),
                'before_candidates':before['queue_estimate']['candidate_people'],
                'after_candidates':after['queue_estimate']['candidate_people'],
                'queue_total':after['snapshot']['queue_people_estimate'],
                'congestion':after['queue_congestion']['label'],'calibration_unchanged':True})
        if reports:
            report={'scope':'Recorded-observation replay, not independent queue accuracy',
                    'result':'passed','videos':reports}
            (BASE/'outputs').mkdir(exist_ok=True)
            (BASE/'outputs/queue_connection_verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
            print(json.dumps(report,ensure_ascii=False))


if __name__=='__main__':unittest.main()
