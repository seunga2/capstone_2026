import copy
import json
import unittest
import subprocess
import sys
import tempfile
from pathlib import Path

from operational_benchmark import evaluate_manifest

SIGNATURE='f'*64


def example():
    def row(t,events=None,q=None,wait=None):
        return {'time_s':t,'model_policy':'shared','model_signature':SIGNATURE,
                'analysis':{'entry_exit_events':events or [],'snapshot':{'queue_people_estimate':q,'expected_wait_s':wait}}}
    predictions=[row(1.1,[{'type':'entry','time_s':1.1}]),row(1.2,[{'type':'entry','time_s':1.2}]),
                 row(5.2,[{'type':'exit','time_s':5.2}]),row(8,[{'type':'exit','time_s':8}]),
                 row(10,q=1,wait=8),row(20,q=3),row(30)]
    sequence={'sequence_id':'synthetic_holdout','camera_id':'unseen','source_sha256':'a'*64,
              'split':'test','labels_reviewed':True,'synthetic':True,'queue_scope':'external_waiting',
              'model':{'policy':'shared','signature':SIGNATURE,'fit_camera_ids':['train']},
              'intervals':[{'start_s':0,'end_s':60}], 'predictions_inline':predictions,
              'truth':{'entry_exit_complete':True,
                       'entry_exit_events':[{'type':'entry','time_s':1},{'type':'exit','time_s':5}],
                       'queue_samples':[{'time_s':10,'people':2},{'time_s':20,'people':5},{'time_s':30,'people':4}],
                       'wait_samples':[{'person_id':'p','arrival_s':10,'service_start_s':20},
                                       {'person_id':'q','arrival_s':20,'service_start_s':40},
                                       {'person_id':'r','arrival_s':30,'service_start_s':None}]}}
    return {'schema_version':1,'camera_splits':{'fit':['train'],'validation':['dev'],'test':['unseen']},'sequences':[sequence]}


class OperationalBenchmarkTest(unittest.TestCase):
    def test_common_resolution_override_rejects_invalid_size_before_inference(self):
        with tempfile.TemporaryDirectory() as directory:
            source=Path(directory)/'unread_video.mp4';source.write_bytes(b'input identity only')
            result=subprocess.run([sys.executable,'-B',str(Path(__file__).resolve().parent/'run_model.py'),
                '--source',str(source),'--imgsz','33'],capture_output=True,text=True)
        self.assertEqual(result.returncode,2)
        self.assertIn('--imgsz must be a positive multiple of 32',result.stderr)

    def test_seen_camera_review_minima_do_not_become_exact_accuracy(self):
        manifest=example();sequence=manifest['sequences'][0]
        sequence['camera_id']='train';sequence['split']='fit'
        sequence['truth']={'entry_exit_complete':False,'queue_samples':[],
            'queue_minimum_samples':[{'time_s':10,'minimum_people':4},{'time_s':20,'minimum_people':2},
                                     {'time_s':30,'minimum_people':5}]}
        for row,candidates in zip(sequence['predictions_inline'][-3:],(2,3,None)):
            row['analysis']['queue_estimate']={'status':'collecting_evidence','candidate_people':candidates}
        report=evaluate_manifest(manifest,split='development')
        self.assertEqual(report['evaluation_context'],'seen-camera development audit; not held-out accuracy')
        scored=report['sequences'][0]
        self.assertEqual(scored['queue_people']['ground_truth_samples'],0)
        self.assertIsNone(scored['queue_people']['mae'])
        self.assertIsNone(scored['entry_exit'])
        minimum=scored['visible_queue_minimum_review']
        self.assertEqual(minimum['reviewed_samples'],3)
        self.assertEqual(minimum['scored_samples'],2)
        self.assertEqual(minimum['minimum_unrepresented_people'],2)
        self.assertIsNone(minimum['samples'][-1]['observed_queue_candidates'])
        self.assertFalse(report['generalization_established'])
        self.assertEqual(evaluate_manifest(manifest)['status'],'needs_reviewed_operational_ground_truth')
        invalid=copy.deepcopy(manifest)
        invalid['sequences'][0]['truth']['queue_minimum_samples'][0]['minimum_people']=-1
        with self.assertRaises(ValueError):evaluate_manifest(invalid,split='development')
        invalid=copy.deepcopy(manifest);invalid['sequences'][0]['labels_reviewed']=False
        with self.assertRaises(ValueError):evaluate_manifest(invalid,split='development')

    def test_operational_errors_causality_and_camera_split_guards(self):
        (Path(__file__).resolve().parent/'outputs').mkdir(exist_ok=True)
        manifest=example();original=copy.deepcopy(manifest);report=evaluate_manifest(manifest)
        self.assertEqual(manifest,original)
        scored=report['sequences'][0];events=scored['entry_exit']
        self.assertEqual((events['true_positive'],events['duplicate_or_extra_events'],events['missed_events']),(2,2,0))
        self.assertEqual(events['precision'],.5);self.assertEqual(events['recall'],1)
        self.assertAlmostEqual(events['f1'],2/3)
        self.assertEqual(events['minute_entry_mae'],1);self.assertEqual(events['minute_exit_mae'],1)
        self.assertEqual(scored['queue_people']['mae'],1.5)
        self.assertAlmostEqual(scored['queue_people']['coverage'],2/3)
        self.assertEqual(scored['wait_time']['mae'],2)
        self.assertEqual(scored['wait_time']['coverage'],.5)
        self.assertEqual(scored['wait_time']['censored_samples'],1)
        self.assertFalse(report['generalization_established'])
        # A future, correct value must not be used as a prediction at an earlier time.
        causal=example();sequence=causal['sequences'][0]
        sequence['truth']['queue_samples']=[{'time_s':9.9,'people':1}]
        sequence['truth']['wait_samples']=[{'person_id':'p','arrival_s':9.9,'service_start_s':17.9}]
        causal_report=evaluate_manifest(causal)['sequences'][0]
        self.assertIsNone(causal_report['queue_people']['mae'])
        self.assertEqual(causal_report['queue_people']['coverage'],0)
        self.assertIsNone(causal_report['wait_time']['mae'])
        # No reviewed labels is unavailable, never a perfect zero-error result.
        missing=example();missing['sequences'][0]['truth']={}
        missing_report=evaluate_manifest(missing)['sequences'][0]
        self.assertIsNone(missing_report['entry_exit'])
        self.assertIsNone(missing_report['queue_people']['mae'])
        for scenario in ('camera_leak','experimental_profile','fit_on_test','unreviewed','wrong_signature','duplicate_interval'):
            bad=example();sequence=bad['sequences'][0]
            if scenario=='camera_leak':bad['camera_splits']['fit'].append('unseen')
            if scenario=='experimental_profile':sequence['model']['policy']='experimental_source_profile'
            if scenario=='fit_on_test':sequence['model']['fit_camera_ids'].append('unseen')
            if scenario=='unreviewed':sequence['labels_reviewed']=False
            if scenario=='wrong_signature':sequence['predictions_inline'][0]['model_signature']='e'*64
            if scenario=='duplicate_interval':bad['sequences'].append(copy.deepcopy(sequence))
            with self.assertRaises(ValueError,msg=scenario):evaluate_manifest(bad)
        report['test_only']='Synthetic known-answer fixture, not real model accuracy'
        (Path(__file__).resolve().parent/'outputs/operational_benchmark_test_result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')


if __name__=='__main__':unittest.main()
