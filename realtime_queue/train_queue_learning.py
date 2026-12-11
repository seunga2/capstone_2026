"""Train a real labelled queue-membership MLP with group-disjoint evaluation.

This research candidate is separate from the website's default rule engine.
No test-set search, source-specific threshold or synthetic target is used.
"""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import random
import numpy as np
import torch
from torch import nn

from queue_learning import FEATURES,POSE_FEATURES,examples,QueueMembershipModel


def metrics(labels,probability,threshold):
    y=np.asarray(labels,dtype=bool);pred=np.asarray(probability)>=threshold
    tp=int(np.sum(y&pred));fp=int(np.sum(~y&pred));fn=int(np.sum(y&~pred));tn=int(np.sum(~y&~pred))
    precision=tp/max(tp+fp,1);recall=tp/max(tp+fn,1)
    return {'samples':len(y),'positives':int(y.sum()),'tp':tp,'fp':fp,'fn':fn,'tn':tn,
        'precision':precision,'recall':recall,'f1':2*precision*recall/max(precision+recall,1e-12),
        'balanced_accuracy':.5*(recall+tn/max(tn+fp,1)),
        'brier':float(np.mean((np.asarray(probability)-y)**2))}


def load_split(path):
    spec=json.loads(Path(path).read_text(encoding='utf-8'))
    splits={name:set(spec[name]) for name in ('train','validation','test')}
    if any(splits[a]&splits[b] for a,b in [('train','validation'),('train','test'),('validation','test')]):raise ValueError('Video leakage between splits')
    if set.union(*splits.values())!=set(range(1,45)):raise ValueError('All 44 videos need an explicit split')
    if len(spec['scene_groups'])!=len(set(spec['scene_groups'])):raise ValueError('Duplicate scene groups')
    seen=set()
    for group,videos in spec['scene_groups'].items():
        ids=set(videos)
        if not ids or ids&seen:raise ValueError('Empty or overlapping scene group')
        seen.update(ids)
        if sum(bool(ids&values) for values in splits.values())!=1:raise ValueError('Scene group leakage: '+group)
    if seen!=set(range(1,45)):raise ValueError('Every video needs a scene group')
    return spec,splits


def train(data,split_path,output,epochs=300,use_pose=False,balance='video_weighted',evaluate_test=False,stable_features=False,selection='validation_loss'):
    random.seed(19);np.random.seed(19);torch.manual_seed(19);torch.set_num_threads(2)
    torch.use_deterministic_algorithms(True)
    split,splits=load_split(split_path)
    x,y,videos,clips=examples(data,use_pose)
    names=FEATURES+POSE_FEATURES if use_pose else FEATURES
    masks={name:np.isin(videos,list(ids)) for name,ids in splits.items()}
    for name,mask in masks.items():
        if len(np.unique(y[mask]))!=2:raise ValueError('Both real classes required in '+name)
    keep=x[masks['train']].std(axis=0)>=.02 if stable_features else np.ones(len(names),dtype=bool)
    selected_names=[name for name,selected in zip(names,keep) if selected]
    mean=x[masks['train']][:,keep].mean(axis=0);std=np.maximum(x[masks['train']][:,keep].std(axis=0),1e-3)
    standardized=(x[:,keep]-mean)/std
    if stable_features:standardized=np.clip(standardized,-5,5)
    model=nn.Sequential(nn.Linear(len(selected_names),64),nn.ReLU(),nn.Dropout(.15),
                        nn.Linear(64,32),nn.ReLU(),nn.Linear(32,1))
    optimizer=torch.optim.AdamW(model.parameters(),lr=.003,weight_decay=.01)
    train_mask=masks['train'];positive=float(y[train_mask].sum());negative=float(train_mask.sum()-positive)
    # Equal influence per training video; long clips cannot dominate the loss.
    training_videos=videos[train_mask];weights=np.array([1/np.sum(training_videos==v) for v in training_videos],dtype=np.float32)
    weights/=weights.mean()
    # Balance AFTER video weighting, rather than accidentally down-weighting
    # queue scenes twice because their labelled populations are larger.
    positive_weight=float(weights[y[train_mask]==0].sum()/weights[y[train_mask]==1].sum())
    if balance=='sample_count':positive_weight=negative/positive
    loss_function=nn.BCEWithLogitsLoss(pos_weight=torch.tensor(positive_weight),reduction='none')
    tx=torch.tensor(standardized[train_mask]);ty=torch.tensor(y[train_mask],dtype=torch.float32)
    vx=torch.tensor(standardized[masks['validation']]);vy=torch.tensor(y[masks['validation']],dtype=torch.float32)
    best=None;best_loss=float('inf');best_score=-1.;best_epoch=0;thresholds=np.linspace(.05,.95,91)
    for epoch in range(epochs):
        model.train();optimizer.zero_grad()
        loss=(loss_function(model(tx).reshape(-1),ty)*torch.tensor(weights)).mean();loss.backward();optimizer.step()
        model.eval()
        with torch.no_grad():
            validation_logits=model(vx).reshape(-1);validation_loss=float(loss_function(validation_logits,vy).mean())
            validation_probability=torch.sigmoid(validation_logits).numpy()
        decisions=validation_probability[:,None]>=thresholds[None,:];truth=y[masks['validation']].astype(bool)[:,None]
        tp=np.sum(decisions&truth,axis=0);fp=np.sum(decisions&~truth,axis=0);fn=np.sum(~decisions&truth,axis=0)
        score=float(np.max(2*tp/np.maximum(2*tp+fp+fn,1)))
        better=(validation_loss<best_loss-1e-5) if selection=='validation_loss' else (score>best_score+1e-5 or (abs(score-best_score)<=1e-5 and validation_loss<best_loss-1e-5))
        if better:
            best_loss=validation_loss;best_score=score;best=copy.deepcopy(model.state_dict());best_epoch=epoch+1
        elif epoch+1-best_epoch>=35:break
    model.load_state_dict(best);model.eval()
    with torch.no_grad():probability=torch.sigmoid(model(torch.tensor(standardized))).numpy().reshape(-1)
    # Threshold selection touches validation only. The test split is scored once.
    thresholds=np.linspace(.05,.95,91)
    threshold=max(thresholds,key=lambda t:(metrics(y[masks['validation']],probability[masks['validation']],t)['f1'],t))
    layers=[{'weight':layer.weight.detach().numpy().tolist(),'bias':layer.bias.detach().numpy().tolist()}
            for layer in model if isinstance(layer,nn.Linear)]
    provenance=json.loads((Path(data)/'provenance.json').read_text(encoding='utf-8'))
    artifact={'schema_version':1,'status':'experimental_not_default','target':'queue membership, not occupancy or remaining wait time',
        'features':selected_names,'full_features':list(names),'mean':mean.tolist(),'std':std.tolist(),'layers':layers,'threshold':float(threshold),
        'standardized_clip':5 if stable_features else None,
        'requires_predicted_pose':use_pose,'causal_window_s':3,
        'class_balance_mode':balance,
        'checkpoint_selection':selection,
        'seed':19,'best_epoch':best_epoch,'source':'Collective Activity research mirror',
        'dataset_member_hashes':{k:v['sha256'] for k,v in provenance['members'].items()},
        'split_sha256':hashlib.sha256(Path(split_path).read_bytes()).hexdigest(),
        'feature_code_sha256':hashlib.sha256(Path(__file__).with_name('queue_learning.py').read_bytes()).hexdigest()}
    output=Path(output);output.mkdir(parents=True,exist_ok=False)
    path=output/'queue_membership.experimental.json';path.write_text(json.dumps(artifact,indent=2),encoding='utf-8')
    exported=QueueMembershipModel(path).predict(x)
    if not np.allclose(exported,probability,atol=1e-5):raise ValueError('Exported model differs from trained network')
    report={'model_status':'experimental_not_default','neural_training_completed':True,'samples':len(x),
        'feature_count':len(selected_names),'selected_features':selected_names,'excluded_features':[name for name,selected in zip(names,keep) if not selected],
        'stable_feature_selection_from_train_only':stable_features,
        'requires_predicted_pose':use_pose,'split':split,'seed':19,'best_epoch':best_epoch,'threshold':float(threshold),
        'model_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'dataset':provenance,
        'timing_assumption':'30 FPS nominal; annotation-only mirror does not provide per-video FPS',
        'limitations':['Only CAD queue-membership labels; not CCTV entry/exit or actual waiting-time truth',
            'Research mirror tracked boxes differ from our YOLO observations; detector/domain shift unmeasured',
            'Manual visual scene grouping cannot prove camera/session independence',
            'Not connected to the default web counter; no general CCTV accuracy claim'],
        'training_positive_weight':positive_weight,'training_video_balancing':True,
        'class_balance_mode':balance,
        'checkpoint_selection':selection,
        'metrics':{},'per_video':{}}
    if use_pose:
        report['predicted_pose_provenance_sha256']=hashlib.sha256((Path(data)/'joints_provenance.json').read_bytes()).hexdigest()
    for name,mask in masks.items():
        if name=='test' and not evaluate_test:
            report['metrics'][name]={'status':'not_scored','reason':'Use --evaluate-test only after validation selection'}
            continue
        report['metrics'][name]=metrics(y[mask],probability[mask],threshold)
        report['per_video'][name]={str(v):metrics(y[videos==v],probability[videos==v],threshold) for v in sorted(splits[name])}
    report['decision']='Keep this learned research candidate separate pending domain-transfer and independent CCTV evaluation'
    (output/'queue_learning_results.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'output':str(output),'best_epoch':best_epoch,'metrics':report['metrics']},ensure_ascii=False),flush=True)
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data',type=Path,default=Path('datasets/collective_activity'))
    parser.add_argument('--split',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--epochs',type=int,default=300)
    parser.add_argument('--pose',action='store_true',help='Include current-frame predicted keypoints; not action/orientation ground truth')
    parser.add_argument('--balance',choices=('video_weighted','sample_count'),default='video_weighted')
    parser.add_argument('--evaluate-test',action='store_true',help='Explicit final scoring; leave off during model selection')
    parser.add_argument('--stable-features',action='store_true',help='Exclude near-constant training features and clip standardized outliers')
    parser.add_argument('--selection',choices=('validation_loss','validation_f1'),default='validation_loss')
    args=parser.parse_args();train(args.data,args.split,args.output,args.epochs,args.pose,args.balance,args.evaluate_test,args.stable_features,args.selection)
