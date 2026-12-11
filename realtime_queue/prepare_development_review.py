"""Replay recorded observations with current rules and score reviewed development samples.

This does not rerun YOLO or turn cameras used for tuning into held-out cameras.
"""
import argparse
import copy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import uuid

from operational_benchmark import evaluate_manifest
from run_model import MODEL_HASH,prepare_config,digest

ROOT=Path(__file__).resolve().parent


def prepare(inputs,output):
    labels=json.loads((ROOT/'development_review_labels.json').read_text(encoding='utf-8'))
    output.mkdir(parents=True,exist_ok=False)
    cameras=[sample['camera_id'] for sample in labels['samples']]
    manifest={'schema_version':1,'event_tolerance_s':.5,'prediction_max_age_s':.25,
              'camera_splits':{'fit':cameras,'validation':[],'test':[]},'sequences':[],
              'provenance':labels['scope'],'prediction_mode':'current-rule replay of recorded observations, not fresh detector inference'}
    for sample in labels['samples']:
        key=sample['key'];source=Path(inputs[key]).resolve()
        summary=json.loads((source.parent/'summary.json').read_text(encoding='utf-8'))
        if (summary.get('source_sha256')!=sample['source_sha256'] or summary.get('model_sha256')!=MODEL_HASH
                or summary.get('model_policy')!='shared' or summary.get('applied_model_profile_source') is not None
                or type(summary.get('imgsz')) is not int or summary['imgsz']<32 or summary['imgsz']%32
                or summary.get('observation_box_source')!='kalman'):
            raise ValueError('Input provenance does not match the reviewed shared detector: '+key)
        config,engine=prepare_config(ROOT/'samples'/(key+'.camera.json'),sample['source_sha256'])
        config['imgsz']=summary['imgsz'] # Preserve the actual detector configuration; never relabel 1280 observations as 1536.
        spec={field:config.get(field,'kalman' if field=='observation_box_source' else None)
              for field in ('imgsz','confidence','iou','tracker','rules','observation_box_source')}
        spec.update(model_sha256=MODEL_HASH,operational_engine_sha256=digest(ROOT/'calibration_bridge.py'),
                    analysis_engine=type(engine).__name__)
        signature=hashlib.sha256(json.dumps(spec,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        predictions=output/(key+'_predictions.jsonl')
        with source.open(encoding='utf-8') as reader,predictions.open('w',encoding='utf-8') as writer:
            for line in reader:
                row=json.loads(line)
                row['analysis']=engine.consume({'source_time_s':row['time_s'],'source_frame_index':row['frame'],
                    'counter_reset_required':bool(row['reset_reasons']),
                    'observations':[SimpleNamespace(track_id=person['id'],box=person['xyxy'],confidence=person['confidence'])
                                    for person in row['tracked_persons']]})
                row['model_policy']='shared';row['model_signature']=signature
                row['evaluation_provenance']='recorded-observation replay with current analysis rules'
                writer.write(json.dumps(row,ensure_ascii=False,separators=(',',':'))+'\n')
        base={'camera_id':sample['camera_id'],'source_sha256':sample['source_sha256'],'split':'fit',
              'labels_reviewed':True,'synthetic':False,'queue_scope':'external_waiting',
              'model':{'policy':'shared','signature':signature,'fit_camera_ids':cameras},
              'predictions_jsonl':predictions.name}
        sequence={**copy.deepcopy(base),'sequence_id':key+'_visible_minimum',
            'intervals':[{'start_s':29.9,'end_s':30}],
            'truth':{'entry_exit_complete':False,'queue_samples':[],
                     'queue_minimum_samples':[{'time_s':sample['time_s'],'minimum_people':sample['minimum_people']}],
                     'wait_samples':[]}}
        manifest['sequences'].append(sequence)
        for review in labels['event_reviews']:
            if review['key']!=key:continue
            manifest['sequences'].append({**copy.deepcopy(base),'sequence_id':key+'_reviewed_passage',
                'intervals':[review['interval']], 'truth':{'entry_exit_complete':review['entry_exit_complete'],
                'entry_exit_events':review['entry_exit_events'],'queue_samples':[],'wait_samples':[]}})
    (output/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    report=evaluate_manifest(manifest,output,split='development')
    report['reviewer']=labels['reviewer'];report['editing_notes']=labels['editing_notes']
    report['prediction_mode']=manifest['prediction_mode']
    (output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kakao-observations',type=Path,required=True)
    parser.add_argument('--ire-observations',type=Path,required=True)
    parser.add_argument('--output-dir',type=Path,default=ROOT/'outputs'/('development_review_'+uuid.uuid4().hex[:8]))
    args=parser.parse_args()
    report=prepare({'kakao':args.kakao_observations,'ire':args.ire_observations},args.output_dir)
    print(json.dumps({'output':str(args.output_dir),'context':report['evaluation_context'],
        'sequences':[{'sequence':s['sequence_id'],'events':s['entry_exit'],
                      'visible_minimum_review':s['visible_queue_minimum_review'],
                      'full_queue_samples':s['queue_people']['ground_truth_samples']}
                     for s in report['sequences']]},ensure_ascii=False))


if __name__=='__main__':main()
