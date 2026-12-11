"""Compare official common detector candidates before tracking integration.

Sparse reviewed point associations are not full person-detection accuracy.
Timing is synchronized prediction timing, not sustained live-pipeline FPS.
"""
import hashlib
import argparse
import json
import time
from pathlib import Path
import av
import numpy as np
import torch
from ultralytics import YOLO
from evaluate_queue_learning import associate

BASE=Path(__file__).resolve().parent


def frame_at(path,t):
    with av.open(str(path)) as container:
        container.seek(round(t*av.time_base))
        for frame in container.decode(video=0):
            if frame.time is not None and frame.time+1e-6>=t:return frame.to_ndarray(format='bgr24')
    raise ValueError('Requested video frame unavailable')


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--mode',choices=('baseline','crowded_nms'),default='baseline');args=parser.parse_args()
    catalog=json.loads((BASE/'model_catalog.json').read_text())
    labels=json.loads((BASE/'development_review_labels.json').read_text(encoding='utf-8'))
    device='cuda:0' if torch.cuda.is_available() else 'cpu'
    images={sample['key']:[frame_at(BASE/'samples'/(sample['key']+'.mp4'),t)
        for t in (0,5,10,15,20,25,sample['time_s'])] for sample in labels['samples']}
    report={'scope':'Seen-camera sparse reference association and synchronized prediction timing only',
            'full_accuracy':None,'live_pipeline_validated':False,'device':device,'candidates':[]}
    cases=[('yolo11n',False,.85),('yolo11s',False,.85)] if args.mode=='crowded_nms' else [('yolo11n',False,.7),('yolo11n',True,.7),('yolo11s',False,.7),('yolo11s',True,.7)]
    for key,half,iou in cases:
        if half and device=='cpu':continue
        spec=catalog['models'][key];path=BASE/spec['path']
        if hashlib.sha256(path.read_bytes()).hexdigest()!=spec['sha256']:raise ValueError('Weight checksum mismatch')
        model=YOLO(str(path));options=dict(classes=[0],conf=.1,iou=iou,imgsz=1280,device=device,verbose=False)
        if half:options['half']=True
        for _ in range(3):model.predict(images['kakao'][0],**options)
        entry={'model':key,'sha256':spec['sha256'],'fp16':half,'iou':iou,'imgsz':1280,'cameras':[]}
        for sample in labels['samples']:
            elapsed=[]
            for image in images[sample['key']]:
                if device!='cpu':torch.cuda.synchronize()
                start=time.perf_counter();result=model.predict(image,**options)[0];boxes=result.boxes.cpu().numpy()
                if device!='cpu':torch.cuda.synchronize()
                elapsed.append((time.perf_counter()-start)*1000)
            persons=[{'id':i,'xyxy':box.tolist()} for i,box in enumerate(boxes.xyxy)]
            ids=set(range(len(persons)))
            entry['cameras'].append({'camera':sample['key'],'final_raw_boxes':len(persons),
                'reviewed_points':len(sample['reference_points']),
                'associated_reference_indices':associate(sample['reference_points'],persons,ids,heads='heads' in sample['reference_points_kind']),
                'prediction_ms_median':float(np.median(elapsed)),'prediction_ms_max':max(elapsed)})
        entry['actual_fp16']=bool(model.predictor.model.fp16)
        if entry['actual_fp16']!=half:raise ValueError('Requested precision was not used')
        report['candidates'].append(entry);print(json.dumps(entry,ensure_ascii=False),flush=True)
        del model
        if device!='cpu':torch.cuda.empty_cache()
    filename='detector_nms_results.json' if args.mode=='crowded_nms' else 'detector_candidate_results.json'
    (BASE/filename).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')


if __name__=='__main__':main()
