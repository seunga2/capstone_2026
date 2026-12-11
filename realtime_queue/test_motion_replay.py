"""One development replay check using fixed observations and partial labels.

Inputs are local analysis artifacts, deliberately excluded from Git. This is
not fresh detection, a held-out benchmark or complete queue truth.
"""
import hashlib
import json
import math
import os
import unittest
from pathlib import Path
from types import SimpleNamespace

from calibration_bridge import LineCrossingEngine

BASE=Path(__file__).resolve().parent


def matched_points(sample,persons,identities):
    """One-to-one geometric association to existing partial visual references.

    Head annotations must lie in a detected body box; foot annotations must
    be within 0.25 body height of its bottom centre. Matching is an audit proxy,
    not independently verified identity or a full-population recall metric.
    """
    people=[p for p in persons if p['id'] in identities]
    choices={}
    for i,point in enumerate(sample['reference_points']):
        choices[i]=[]
        for person in people:
            x1,y1,x2,y2=person['xyxy']
            inside=x1<=point[0]<=x2 and y1<=point[1]<=y2
            foot=math.dist(point,((x1+x2)/2,y2))<=.25*(y2-y1)
            if inside if 'heads' in sample['reference_points_kind'] else foot:
                choices[i].append(person['id'])
    assigned={}
    def visit(index,seen):
        for identity in choices[index]:
            if identity in seen:continue
            seen.add(identity)
            if identity not in assigned or visit(assigned[identity],seen):
                assigned[identity]=index;return True
        return False
    for index in choices:visit(index,set())
    return sorted(assigned.values())


class MotionReplayTest(unittest.TestCase):
    def test_fixed_observations_keep_reviewed_people_and_crossing_history(self):
        labels=json.loads((BASE/'development_review_labels.json').read_text(encoding='utf-8'))
        inputs={sample['key']:BASE/'outputs'/('crossing_fix_fresh_'+sample['key']) for sample in labels['samples']}
        if any(not (folder/'frames.jsonl').exists() for folder in inputs.values()):
            self.skipTest('Requires the existing two local crossing_fix_fresh observation runs')
        report={'scope':'Seen-camera development replay of fixed observations; partial assistant visual labels only',
            'fresh_detector_inference':bool(os.environ.get('CCTV_FRESH_QUEUE_ROOT')),'held_out':False,'full_queue_accuracy':None,
            'actual_wait_accuracy':None,'current_engine_sha256':hashlib.sha256((BASE/'calibration_bridge.py').read_bytes()).hexdigest(),
            'association_limit':'One-to-one box/head or foot proximity is an audit proxy, not verified identity',
            'cameras':[]}
        for sample in labels['samples']:
            folder=inputs[sample['key']]
            config=json.loads((folder/'resolved_config.json').read_text(encoding='utf-8'))
            self.assertEqual(config['source_key'],sample['source_sha256'])
            self.assertEqual(config['model_policy'],'shared')
            self.assertIsNone(config.get('applied_model_profile_source'))
            engine=LineCrossingEngine(config);count=0;changed=0;id_recheck_frames=0
            with (folder/'frames.jsonl').open(encoding='utf-8') as handle:
                for line in handle:
                    row=json.loads(line);old=row['analysis']
                    result=engine.consume({'source_time_s':row['time_s'],'source_frame_index':row['frame'],
                        'counter_reset_required':bool(row['reset_reasons']),
                        'observations':[SimpleNamespace(track_id=p['id'],box=p['xyxy'],confidence=p['confidence']) for p in row['tracked_persons']]})
                    for field in ('entries','exits'):self.assertEqual(result['snapshot'][field],old['snapshot'][field])
                    self.assertEqual(result['entry_exit_events'],old['entry_exit_events'])
                    self.assertEqual(result['calibration'],old['calibration'])
                    if result['queue_estimate'].get('candidate_track_ids')!=old['queue_estimate'].get('candidate_track_ids'):changed+=1
                    if result['queue_estimate'].get('id_change_recheck_track_ids'):id_recheck_frames+=1
                    count+=1
            self.assertAlmostEqual(row['time_s'],sample['time_s'])
            before=set(old['queue_estimate']['candidate_track_ids']);after=set(result['queue_estimate']['candidate_track_ids'])
            old_hits=matched_points(sample,row['tracked_persons'],before)
            new_hits=matched_points(sample,row['tracked_persons'],after)
            self.assertTrue(set(old_hits).issubset(new_hits),'Previously associated reviewed queue reference was lost')
            report['cameras'].append({'camera':sample['key'],'frames_replayed':count,
                'source_sha256':sample['source_sha256'],'observations_sha256':hashlib.sha256((folder/'frames.jsonl').read_bytes()).hexdigest(),
                'actual_detector_imgsz':config['imgsz'],'final_time_s':row['time_s'],
                'before_visible_candidates':len(before),'after_visible_candidates':len(after),
                'reviewed_reference_points':len(sample['reference_points']),
                'before_associated_reference_indices':old_hits,'after_associated_reference_indices':new_hits,
                'added_candidate_ids':sorted(after-before),'removed_candidate_ids':sorted(before-after),
                'changed_queue_frames':changed,'crossing_history_unchanged':True,
                'id_change_recheck_frames':id_recheck_frames,
                'final_entries':result['snapshot']['entries'],'final_exits':result['snapshot']['exits'],
                'before_queue_status':old['queue_estimate']['status'],'after_queue_status':result['queue_estimate']['status'],
                'full_queue_total_known':False})
            fresh_root=os.environ.get('CCTV_FRESH_QUEUE_ROOT')
            if fresh_root:
                fresh=Path(fresh_root)/sample['key']
                summary=json.loads((fresh/'summary.json').read_text(encoding='utf-8'))
                self.assertEqual(summary['source_sha256'],sample['source_sha256'])
                self.assertEqual(summary['model_policy'],'shared')
                self.assertIsNone(summary['applied_model_profile_source'])
                self.assertEqual(summary['imgsz'],config['imgsz'])
                self.assertEqual(summary['frames_replaced'],0,'Fresh inference dropped observations; do not certify an equal-input comparison')
                self.assertEqual(summary['frames_produced'],summary['frames_processed'])
                fresh_rows=[json.loads(line) for line in (fresh/'frames.jsonl').read_text(encoding='utf-8').splitlines()]
                last=fresh_rows[-1];self.assertAlmostEqual(last['time_s'],sample['time_s'])
                ids=set(last['analysis']['queue_estimate']['candidate_track_ids'])
                hits=matched_points(sample,last['tracked_persons'],ids)
                self.assertTrue(set(new_hits).issubset(hits),'Fresh inference lost a reference associated in the fixed-observation replay')
                for field in ('entries','exits'):self.assertEqual(last['analysis']['snapshot'][field],result['snapshot'][field])
                report['cameras'][-1]['fresh_inference_review']={
                    'source_sha256':summary['source_sha256'],'model_sha256':summary['model_sha256'],
                    'model_signature':summary['model_signature'],'frames_processed':summary['frames_processed'],
                    'frames_replaced':summary['frames_replaced'],'device':summary['device'],
                    'actual_backend':summary['actual_backend'],'max_lag_ms':summary['max_lag_ms'],
                    'visible_candidates':len(ids),'associated_reference_indices':hits,
                    'id_change_recheck_frames':sum(bool(r['analysis']['queue_estimate'].get('id_change_recheck_track_ids')) for r in fresh_rows),
                    'scope':'Fresh inference on the same two development cameras; full queue truth and held-out accuracy remain unknown'}
        if os.environ.get('CCTV_FRESH_QUEUE_ROOT'):
            self.assertEqual(len({camera['fresh_inference_review']['model_signature'] for camera in report['cameras']}),1,
                             'Both cameras must use the same shared detector and analysis signature')
        report['decision']='No regression in existing partial-reference associations or observed crossing history; retain the shared motion and ID-recheck updates provisionally'
        report['unresolved']='Changed candidates without independently reviewed labels remain uncertain; unchanged partial associations do not establish general accuracy or rule out new false positives.'
        (BASE/'motion_replay_results.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(report['cameras'],ensure_ascii=False),flush=True)


if __name__=='__main__':unittest.main()
