"""Camera-separated operational evaluation. No detector-box accuracy proxy."""
import argparse
import bisect
import json
import math
from pathlib import Path


def number(value):
    return type(value) in (int,float) and math.isfinite(value)


def errors(values,total):
    return {'ground_truth_samples':total,'scored_samples':len(values),
            'coverage':len(values)/total if total else None,
            'mae':sum(abs(v) for v in values)/len(values) if values else None,
            'bias':sum(values)/len(values) if values else None,
            'max_absolute_error':max(map(abs,values)) if values else None}


def match_events(truth,predicted,tolerance):
    """One-to-one temporal matching, maximize matches then minimize timing error."""
    truth=sorted(truth);predicted=sorted(predicted)
    previous=[(0,0.)]*(len(predicted)+1)
    for actual in truth:
        current=[(0,0.)]
        for j,estimate in enumerate(predicted,1):
            choices=[previous[j],current[j-1]]
            if abs(actual-estimate)<=tolerance:
                count,cost=previous[j-1];choices.append((count+1,cost+abs(actual-estimate)))
            current.append(max(choices,key=lambda pair:(pair[0],-pair[1])))
        previous=current
    return previous[-1]


def evaluate_sequence(sequence,rows,event_tolerance=.5,max_age=.25):
    if not number(event_tolerance) or event_tolerance<0 or not number(max_age) or max_age<0:
        raise ValueError('Evaluation time tolerances must be finite and nonnegative')
    intervals=sequence['intervals']
    if not intervals:raise ValueError('Explicit annotated intervals required')
    last_end=-1
    for interval in intervals:
        a,b=interval['start_s'],interval['end_s']
        if not number(a) or not number(b) or a<0 or b<=a or a<last_end:raise ValueError('Invalid/overlapping annotation intervals')
        last_end=b
    def included(t):return any(i['start_s']<=t<i['end_s'] for i in intervals)
    times=[];signature=sequence['model']['signature']
    for row in rows:
        t=row['time_s']
        if not number(t) or t<0 or (times and t<=times[-1]):raise ValueError('Prediction timestamps must increase')
        if row.get('model_policy')!='shared' or row.get('model_signature')!=signature:
            raise ValueError('Prediction provenance must match one shared model signature')
        times.append(t)
    def past(t):
        index=bisect.bisect_right(times,t+1e-9)-1
        return rows[index] if index>=0 and 0<=t-times[index]<=max_age+1e-9 else None
    def snapshot(row):
        analysis=row.get('analysis') or {}
        return analysis.get('snapshot',analysis)
    truth=sequence.get('truth',{});entry_exit=None
    if truth.get('entry_exit_complete') is True:
        actual=truth.get('entry_exit_events')
        if not isinstance(actual,list):raise ValueError('Complete event truth must be a list; [] means verified zero events')
        predicted=[];event_rows=0
        for row in rows:
            if not included(row['time_s']):continue
            events=(row.get('analysis') or {}).get('entry_exit_events')
            if events is None:continue
            if not isinstance(events,list):raise ValueError('Predicted entry_exit_events must be a list')
            event_rows+=1
            for event in events:
                kind=event.get('type',event.get('direction'));t=event.get('time_s',event.get('video_time_s'))
                if kind not in ('entry','exit') or not number(t):raise ValueError('Unsupported predicted passage event')
                if t>row['time_s']+1e-9:raise ValueError('A passage event cannot occur after its prediction frame')
                if included(t):predicted.append({'type':kind,'time_s':t})
        for event in actual:
            if event.get('type') not in ('entry','exit') or not number(event.get('time_s')) or not included(event['time_s']):
                raise ValueError('Ground-truth passage outside annotated interval or invalid direction')
        tp=0;cost=0.
        for kind in ('entry','exit'):
            count,delta=match_events([e['time_s'] for e in actual if e['type']==kind],
                                    [e['time_s'] for e in predicted if e['type']==kind],event_tolerance)
            tp+=count;cost+=delta
        fp=len(predicted)-tp;fn=len(actual)-tp
        precision=tp/len(predicted) if predicted else None
        recall=tp/len(actual) if actual else None
        f1=2*tp/(2*tp+fp+fn) if 2*tp+fp+fn else None
        windows=[]
        for interval in intervals:
            start=interval['start_s']
            while start<interval['end_s']:
                end=min(start+60,interval['end_s']);window={'start_s':start,'end_s':end}
                for kind in ('entry','exit'):
                    expected=sum(e['type']==kind and start<=e['time_s']<end for e in actual)
                    observed=sum(e['type']==kind and start<=e['time_s']<end for e in predicted)
                    window[kind]={'truth':expected,'observed_prediction':observed,'error':observed-expected}
                windows.append(window);start=end
        entry_exit={'true_positive':tp,'duplicate_or_extra_events':fp,'missed_events':fn,
                    'precision':precision,'recall':recall,'f1':f1,'matched_event_time_mae_s':cost/tp if tp else None,
                    'event_output_frames':event_rows,'prediction_frames':sum(included(t) for t in times),
                    'minute_entry_mae':sum(abs(w['entry']['error']) for w in windows)/len(windows) if event_rows else None,
                    'minute_exit_mae':sum(abs(w['exit']['error']) for w in windows)/len(windows) if event_rows else None,
                    'windows':windows,'status':'scored' if event_rows else 'no_event_predictions'}
    queue_truth=truth.get('queue_samples') or []
    queue_scope=sequence.get('queue_scope')
    if queue_truth and queue_scope not in ('external_waiting','total_waiting'):
        raise ValueError('Specify external_waiting or total_waiting, never all tracked people')
    field='queue_people_estimate' if queue_scope=='external_waiting' else 'current_waiting_estimate'
    queue_errors=[]
    for sample in queue_truth:
        t=sample['time_s'];people=sample['people']
        if not number(t) or not included(t) or type(people) is not int or people<0:raise ValueError('Invalid queue ground truth')
        row=past(t);value=snapshot(row).get(field) if row is not None else None
        if type(value) is int and value>=0:queue_errors.append(value-people)
    queue=errors(queue_errors,len(queue_truth));queue['scope']=queue_scope;queue['units']='people'
    # Reviewed visible minima are not exact totals. They can demonstrate a
    # shortfall, but meeting them cannot establish correct total population.
    minimum_review=[]
    for sample in truth.get('queue_minimum_samples') or []:
        t=sample['time_s'];minimum=sample['minimum_people']
        if queue_scope!='external_waiting' or not number(t) or not included(t) or type(minimum) is not int or minimum<0:
            raise ValueError('Invalid visible-queue minimum review')
        row=past(t);estimate=(row.get('analysis') or {}).get('queue_estimate',{}) if row else {}
        value=estimate.get('candidate_people')
        valid=estimate.get('status') in ('collecting_evidence','provisional_estimate') and type(value) is int and value>=0
        minimum_review.append({'time_s':t,'reviewed_visible_minimum':minimum,
            'observed_queue_candidates':value if valid else None,
            'minimum_unrepresented_people':max(minimum-value,0) if valid else None})
    shortfalls=[sample['minimum_unrepresented_people'] for sample in minimum_review if sample['minimum_unrepresented_people'] is not None]
    visible_review={'reviewed_samples':len(minimum_review),'scored_samples':len(shortfalls),
        'minimum_unrepresented_people':sum(shortfalls) if shortfalls else None,
        'samples':minimum_review,
        'scope':'Visible minimum count audit; zero shortfall does not prove total-count accuracy or absence of false positives'}
    wait_errors=[];completed=0;censored=0
    for person in truth.get('wait_samples') or []:
        arrival=person['arrival_s'];service=person.get('service_start_s');at=person.get('prediction_at_s',arrival)
        if not number(arrival) or arrival<0 or not number(at) or at<arrival:raise ValueError('Invalid waiting timestamps')
        if not isinstance(person.get('person_id'),str) or not person['person_id'] or not included(arrival):
            raise ValueError('Wait samples require a reviewed person ID and arrival inside an annotated interval')
        if service is None:censored+=1;continue
        if not number(service) or service<at:raise ValueError('Service starts before wait prediction')
        if not any(i['start_s']<=arrival<=at<=service<i['end_s'] for i in intervals):
            raise ValueError('A completed wait must be observed within one continuous annotated interval')
        if any(arrival<r['time_s']<=service and 'declared_source_discontinuity' in r.get('reset_reasons',[]) for r in rows):
            raise ValueError('Wait truth crosses a declared source discontinuity')
        completed+=1;row=past(at);value=snapshot(row).get('expected_wait_s') if row is not None else None
        if number(value) and value>=0:wait_errors.append(value-(service-at))
    wait=errors(wait_errors,completed);wait.update(units='seconds',censored_samples=censored,
                   target='Remaining time until service START at the prediction timestamp; own service duration excluded')
    return {'sequence_id':sequence['sequence_id'],'camera_id':sequence['camera_id'],
            'split':sequence['split'],'entry_exit':entry_exit,'queue_people':queue,'visible_queue_minimum_review':visible_review,'wait_time':wait,
            'synthetic':sequence.get('synthetic',False)}


def evaluate_manifest(manifest,base_dir=Path('.'),split='test'):
    if manifest.get('schema_version')!=1:raise ValueError('Unsupported operational benchmark schema')
    if split not in ('validation','test','development'):raise ValueError('Unsupported evaluation split')
    selected_role='fit' if split=='development' else split
    splits=manifest.get('camera_splits',{})
    camera_sets={key:set(splits.get(key,[])) for key in ('fit','validation','test')}
    if any(camera_sets[a]&camera_sets[b] for a,b in (('fit','validation'),('fit','test'),('validation','test'))):
        raise ValueError('Camera leakage: fit, validation and test cameras must be disjoint')
    sequences=manifest.get('sequences',[]);seen_sources={};signatures=set();reports=[];seen_intervals={}
    for sequence in sequences:
        role=sequence['split'];camera=sequence['camera_id'];digest=sequence['source_sha256']
        if not isinstance(digest,str) or len(digest)!=64 or any(c not in '0123456789abcdef' for c in digest):
            raise ValueError('A source SHA-256 is required')
        if role not in camera_sets or camera not in camera_sets[role]:raise ValueError('Sequence camera is not assigned to its declared split')
        if digest in seen_sources and seen_sources[digest]!=(camera,role):raise ValueError('Source video duplicated across cameras or splits')
        seen_sources[digest]=(camera,role)
        if role!=selected_role:continue
        for interval in sequence['intervals']:
            a,b=interval['start_s'],interval['end_s']
            if not number(a) or not number(b):raise ValueError('Invalid annotation interval')
            if any(max(a,c)<min(b,d) for c,d in seen_intervals.get(digest,[])):
                raise ValueError('Overlapping source intervals would double-count evaluation truth')
            seen_intervals.setdefault(digest,[]).append((a,b))
        if sequence.get('labels_reviewed') is not True:raise ValueError('Reviewed operational truth is required; provisional person boxes do not qualify')
        model=sequence['model']
        if model.get('policy')!='shared':raise ValueError('Camera-specific model profiles cannot certify a shared model')
        if split!='development' and camera in set(model.get('fit_camera_ids',[])):raise ValueError('Evaluated camera was used to fit/tune the model')
        signature=model.get('signature')
        if not isinstance(signature,str) or len(signature)!=64 or any(c not in '0123456789abcdef' for c in signature):
            raise ValueError('A recorded shared-model signature is required')
        signatures.add(signature)
        if 'predictions_inline' in sequence:rows=sequence['predictions_inline']
        else:
            path=Path(sequence['predictions_jsonl'])
            if not path.is_absolute():path=Path(base_dir)/path
            with path.open(encoding='utf-8') as handle:rows=[json.loads(line) for line in handle if line.strip()]
        reports.append(evaluate_sequence(sequence,rows,manifest.get('event_tolerance_s',.5),manifest.get('prediction_max_age_s',.25)))
    if len(signatures)>1:raise ValueError('One common model/config signature is required across evaluated cameras')
    cameras=sorted({report['camera_id'] for report in reports})
    per_camera={}
    for camera in cameras:
        parts=[r for r in reports if r['camera_id']==camera]
        def pooled(section):
            total=sum(r[section]['ground_truth_samples'] for r in parts)
            scored=sum(r[section]['scored_samples'] for r in parts)
            absolute=sum((r[section]['mae'] or 0)*r[section]['scored_samples'] for r in parts)
            return absolute/scored if scored else None,scored/total if total else None
        queue_mae,queue_coverage=pooled('queue_people');wait_mae,wait_coverage=pooled('wait_time')
        events=[r['entry_exit'] for r in parts if r['entry_exit'] is not None]
        tp=sum(e['true_positive'] for e in events);fp=sum(e['duplicate_or_extra_events'] for e in events);fn=sum(e['missed_events'] for e in events)
        per_camera[camera]={'event_f1':2*tp/(2*tp+fp+fn) if 2*tp+fp+fn else None,'queue_mae_people':queue_mae,
                            'queue_coverage':queue_coverage,'wait_mae_s':wait_mae,'wait_coverage':wait_coverage}
    return {'status':'evaluated' if reports else 'needs_reviewed_operational_ground_truth',
            'evaluated_split':split,'camera_count':len(cameras),'per_camera':per_camera,'sequences':reports,
            'evaluation_context':'seen-camera development audit; not held-out accuracy' if split=='development' else 'held-out camera evaluation',
            'common_model_signature':next(iter(signatures),None),'generalization_established':False,
            'scope':'Operational events, queue counts and service-start wait; no person-box accuracy substituted',
            'limitations':['Camera identities and label review are declared provenance, not independently verified by code',
                           'Missing predictions remain missing; MAE must be read with coverage',
                           'This evaluator alone does not establish acceptable real-world accuracy']}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--benchmark',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--split',choices=('validation','test','development'),default='test');args=parser.parse_args()
    manifest=json.loads(args.benchmark.read_text(encoding='utf-8-sig'))
    report=evaluate_manifest(manifest,args.benchmark.parent,args.split)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'status':report['status'],'camera_count':report['camera_count'],'generalization_established':False}))


if __name__=='__main__':main()
