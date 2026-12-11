"""Learned shadow scores must stay causal and cannot alter operational data."""
import copy
from pathlib import Path
import unittest
import threading
import time
import numpy as np
from learned_queue_adapter import LearnedQueueShadow,ProcessLearnedQueueShadow
from queue_learning import QueueMembershipModel,FEATURES

BASE=Path(__file__).resolve().parent


def delayed_worker(incoming,outgoing,path,refresh_s,max_gap_s):
    first=incoming.get();time.sleep(.15)
    outgoing.put((first[0],{'scores':{'1':1.},'applied_to_counts':False}))
    second=incoming.get()
    outgoing.put((second[0],{'scores':{'2':1.},'applied_to_counts':False}))
    while incoming.get() is not None:pass


class LearnedQueueAdapterTest(unittest.TestCase):
    def test_process_isolation_discards_previous_scene_without_blocking(self):
        scorer=ProcessLearnedQueueShadow(BASE/'models/queue_membership.robust.experimental.json',worker_target=delayed_worker)
        try:
            start=time.monotonic()
            scorer.consume({'time_s':0,'epoch':0,'reset_reasons':[],'tracked_persons':[]})
            value=scorer.consume({'time_s':.1,'epoch':1,'reset_reasons':['cut'],'tracked_persons':[]})
            self.assertLess(time.monotonic()-start,.1)
            self.assertEqual(value['scores'],{})
            deadline=time.monotonic()+10
            while time.monotonic()<deadline:
                value=scorer.snapshot();self.assertNotIn('1',value['scores'])
                if '2' in value['scores']:break
                time.sleep(.01)
            self.assertEqual(value['scores'],{'2':1.});self.assertFalse(value['applied_to_counts'])
        finally:scorer.close()
        self.assertIsNone(scorer.summary()['error'])

    def test_async_old_scene_result_is_discarded_without_blocking_counter(self):
        scorer=LearnedQueueShadow(BASE/'models/queue_membership.robust.experimental.json',asynchronous=True)
        entered=threading.Event();release=threading.Event();original_score=scorer._score
        def slow(history):
            if history[-1]['epoch']==0:entered.set();release.wait(2)
            return original_score(history)
        scorer._score=slow
        def row(t,identity,epoch=0):
            return {'time_s':t,'epoch':epoch,'reset_reasons':[],
                'tracked_persons':[{'id':identity,'xyxy':[100,100,140,200],'confidence':.9}]}
        try:
            scorer.consume(row(0,1));self.assertTrue(entered.wait(2))
            result=scorer.consume(row(.1,2,1))
            self.assertEqual(result['selected_track_ids'],[]);self.assertIsNone(result['scored_at_source_s'])
            release.set();deadline=time.monotonic()+2
            while scorer.cached is None and time.monotonic()<deadline:time.sleep(.01)
            self.assertIsNotNone(scorer.cached);self.assertEqual(set(scorer.cached['scores']),{'2'})
            self.assertFalse(scorer.cached['applied_to_counts'])
        finally:release.set();scorer.close()

    def test_shadow_scores_reset_and_leave_counts_untouched(self):
        path=BASE/'models/queue_membership.robust.experimental.json'
        scorer=LearnedQueueShadow(path)
        def row(t,identity,epoch=0,reset=False):
            return {'time_s':t,'epoch':epoch,'reset_reasons':['cut'] if reset else [],
                'tracked_persons':[{'id':identity,'xyxy':[100,100,140,200],'confidence':.9}],
                'analysis':{'snapshot':{'entries':8,'exits':3,'queue_people_estimate':1}}}
        first=row(0,1);original=copy.deepcopy(first);result=scorer.consume(first)
        self.assertEqual(first,original);self.assertFalse(result['applied_to_counts'])
        self.assertEqual(result['scored_at_source_s'],0)
        result=scorer.consume(row(.1,2))
        self.assertEqual(result['scored_at_source_s'],0) # explicitly timestamped cached score
        result=scorer.consume(row(.15,3,1,True))
        self.assertEqual(result['scored_at_source_s'],.15);self.assertEqual(set(result['scores']),{'3'})
        self.assertEqual(result['history_resets'],1)
        result=scorer.consume(row(1.,4,1))
        self.assertEqual(set(result['scores']),{'4'});self.assertEqual(result['history_resets'],2)
        self.assertEqual(len(scorer.history),1)
        with self.assertRaises(ValueError):scorer.consume(row(.5,4,1))
        model=QueueMembershipModel(path)
        self.assertNotIn('aspect',model.spec['features'])
        features=np.zeros((2,len(FEATURES)));scores=model.predict(features)
        features[:,0]=1000000 # irrelevant source-preprocessing constant is excluded
        np.testing.assert_allclose(model.predict(features),scores)


if __name__=='__main__':unittest.main()
