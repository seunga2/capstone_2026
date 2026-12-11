"""Offline CCTV transfer audit of learned queue scores, never a web override.

Uses partial assistant-reviewed points. It cannot establish total-population
precision/recall, full queue counts, entry/exit accuracy or actual wait times.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import numpy as np

from queue_learning import QueueMembershipModel,causal_features

BASE=Path(__file__).resolve().parent


def observation_window(rows,prediction_time):
    history=[];last_time=None;epoch=None
    for row in rows:
        t=row['time_s']
        if t>prediction_time:break
        if last_time is not None and t<=last_time:raise ValueError('Out-of-order observations')
        if row.get('reset_reasons') or (epoch is not None and row['epoch']!=epoch):history=[]
        history.append(row);history=[r for r in history if t-r['time_s']<=3+1e-9]
        last_time=t;epoch=row['epoch']
    if not history or prediction_time-history[-1]['time_s']>.25:raise ValueError('Current observation unavailable')
    latest=history[-1];identities=sorted(p['id'] for p in latest['tracked_persons'])
    if len(identities)!=len(set(identities)):raise ValueError('Duplicate current IDs')
    slots={identity:i for i,identity in enumerate(identities)}
    boxes=np.zeros((len(history),len(identities),4))
    for index,row in enumerate(history):
        for person in row['tracked_persons']:
            if person['id'] in slots:boxes[index,slots[person['id']]]=person['xyxy']
    features,valid=causal_features(boxes,[row['time_s']-latest['time_s'] for row in history])
    return latest,identities,features,valid


def associate(points,persons,identities,heads=False,radius=.25):
    choices={}
    for i,point in enumerate(points):
        choices[i]=[]
        for person in persons:
            if person['id'] not in identities:continue
            x1,y1,x2,y2=person['xyxy']
            match=(x1<=point[0]<=x2 and y1<=point[1]<=y2) if heads else math.dist(point,((x1+x2)/2,y2))<=radius*(y2-y1)
            if match:choices[i].append(person['id'])
    assigned={}
    def visit(i,seen):
        for identity in choices[i]:
            if identity in seen:continue
            seen.add(identity)
            if identity not in assigned or visit(assigned[identity],seen):assigned[identity]=i;return True
        return False
    for index in choices:visit(index,set())
    return sorted(assigned.values())


def evaluate(root,model_path):
    root=Path(root);model_path=Path(model_path);model=QueueMembershipModel(model_path)
    if model.spec.get('requires_predicted_pose'):raise ValueError('This audit has boxes only; predicted-pose inputs are required for this candidate')
    labels=json.loads((BASE/'development_review_labels.json').read_text(encoding='utf-8'))
    outside=json.loads((BASE/'queue_review_fixture.json').read_text(encoding='utf-8'))
    report={'scope':'Offline learned-model CCTV transfer; sparse assistant-reviewed geometric associations only',
        'model_sha256':hashlib.sha256(model_path.read_bytes()).hexdigest(),'threshold':model.spec['threshold'],
        'model_enabled_in_web':False,'full_queue_accuracy':None,'overall_precision_recall':None,
        'limitation':'These cameras were used for rule development, but not CAD neural fitting. Association to a box is not verified identity or complete event truth.',
        'cameras':[]}
    for sample in labels['samples']:
        folder=root/sample['key'];summary=json.loads((folder/'summary.json').read_text(encoding='utf-8'))
        if summary['source_sha256']!=sample['source_sha256']:raise ValueError('Wrong evaluation source')
        rows=[json.loads(line) for line in (folder/'frames.jsonl').read_text(encoding='utf-8').splitlines()]
        latest,identities,features,valid=observation_window(rows,sample['time_s'])
        scores=model.predict(features)
        learned={identity for i,identity in enumerate(identities) if valid[i] and scores[i]>=model.spec['threshold']}
        raw={identity for i,identity in enumerate(identities) if valid[i]}
        rule=set(latest['analysis']['queue_estimate']['candidate_track_ids'])
        persons=latest['tracked_persons'];points=sample['reference_points'];heads='heads' in sample['reference_points_kind']
        result={'camera':sample['key'],'time_s':latest['time_s'],'source_sha256':sample['source_sha256'],
            'visible_detector_tracks':len(raw),'learned_selected_tracks':len(learned),'rule_selected_tracks':len(rule),
            'reviewed_positive_points':len(points),'raw_positive_association_indices':associate(points,persons,raw,heads),
            'learned_positive_association_indices':associate(points,persons,learned,heads),
            'rule_positive_association_indices':associate(points,persons,rule,heads),
            'learned_selected_track_ids':sorted(learned),'learned_scores':{str(identity):float(scores[i]) for i,identity in enumerate(identities) if valid[i]}}
        if sample['source_sha256']==outside['source_sha256']:
            result['reviewed_outside_points']=len(outside['outside_footpoints'])
            for name,ids in [('raw',raw),('learned',learned),('rule',rule)]:
                result[name+'_outside_association_indices']=associate(outside['outside_footpoints'],persons,ids,radius=outside['match_radius_body_heights'])
        report['cameras'].append(result)
    report['adoption_decision']='reject_default_integration_pending_representative_CCTV_supervision'
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=BASE/'outputs/id_guard_fresh_20261207')
    parser.add_argument('--model',type=Path,default=BASE/'models/queue_membership.experimental.json')
    parser.add_argument('--output',type=Path,default=BASE/'queue_transfer_results.json')
    args=parser.parse_args();report=evaluate(args.root,args.model)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps([{k:v for k,v in camera.items() if k!='learned_scores'} for camera in report['cameras']],ensure_ascii=False))
