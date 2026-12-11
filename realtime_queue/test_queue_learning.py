"""Leakage and feature-contract checks for the learned queue research branch."""
import copy
import json
import os
import pickle
import tempfile
import unittest
from pathlib import Path
import numpy as np

from queue_learning import causal_features,body_pose_features,read_data,QueueMembershipModel
from train_queue_learning import load_split
from evaluate_queue_learning import observation_window

BASE=Path(__file__).resolve().parent


class QueueLearningTest(unittest.TestCase):
    def test_cctv_transfer_window_discards_future_and_pre_cut_tracks(self):
        def row(t,x,epoch=0,reset=False):
            return {'time_s':t,'epoch':epoch,'reset_reasons':['cut'] if reset else [],
                'tracked_persons':[{'id':1,'xyxy':[x,100,x+40,200],'confidence':.9}]}
        rows=[row(0,0),row(.1,10),row(.2,100,1,True),row(.3,101,1),row(.4,10000,1)]
        latest,identities,features,valid=observation_window(rows,.3)
        self.assertEqual(latest['time_s'],.3);self.assertEqual(identities,[1]);self.assertTrue(valid[0])
        self.assertAlmostEqual(float(features[0,-1]),.1)
        _,_,without_future,_=observation_window(rows[:-1],.3)
        np.testing.assert_allclose(features,without_future)
        changed=copy.deepcopy(rows);changed[0]['tracked_persons'][0]['xyxy']=[-10000,-10000,10000,10000]
        _,_,without_old_scene,_=observation_window(changed,.3)
        np.testing.assert_allclose(features,without_old_scene)
        with self.assertRaisesRegex(ValueError,'Current observation unavailable'):observation_window(rows,1)

    def test_learning_inputs_are_causal_scale_independent_and_group_disjoint(self):
        times=np.array([-.3,-.2,-.1,0.])
        boxes=np.array([[[100+10*t,100,140+10*t,200],
                          [190+10*t,120,226+10*t,210],
                          [270+10*t,90,314+10*t,200]] for t in times])
        features,valid=causal_features(boxes,times)
        self.assertTrue(valid.all());self.assertTrue(np.isfinite(features).all())
        changed,_=causal_features(boxes*2+np.array([1000,500,1000,500]),times)
        np.testing.assert_allclose(changed,features,atol=1e-5)
        future=np.concatenate([boxes,np.full((1,3,4),1000000)])
        future_features,_=causal_features(future,np.r_[times,.1])
        np.testing.assert_allclose(future_features,features,atol=1e-6)
        permutation=[2,0,1]
        shuffled,_=causal_features(boxes[:,permutation],times)
        np.testing.assert_allclose(shuffled,features[permutation],atol=1e-5)
        joints=np.zeros((3,17,3))
        for i,box in enumerate(boxes[-1]):
            joints[i,:,0]=np.linspace(box[0]+2,box[2]-2,17)
            joints[i,:,1]=np.linspace(box[1]+2,box[3]-2,17)
            joints[i,:,2]=np.arange(17)
        poses=body_pose_features(joints,boxes[-1])
        changed_joints=joints.copy();changed_joints[:,:,:2]=changed_joints[:,:,:2]*2+[1000,500]
        changed_joints[:,:,2]=99999 # joint type IDs are never action inputs
        np.testing.assert_allclose(body_pose_features(changed_joints,boxes[-1]*2+[1000,500,1000,500]),poses,atol=1e-5)
        np.testing.assert_allclose(body_pose_features(joints[permutation],boxes[-1,permutation]),poses[permutation],atol=1e-5)
        missing=boxes.copy();missing[-2,0]=0
        missing_features,_=causal_features(missing,times)
        self.assertEqual(missing_features[0,-1],0) # no invented motion across an absent person
        split,_=load_split(BASE/'queue_learning_split.json')
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/'split.json'
            bad=copy.deepcopy(split);bad['validation'].append(split['train'][0])
            path.write_text(json.dumps(bad),encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'Video leakage'):load_split(path)
            bad=copy.deepcopy(split);bad['train'].remove(25);bad['validation'].append(25)
            path.write_text(json.dumps(bad),encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'Scene group leakage'):load_split(path)
            untrusted=Path(temporary)/'constructor.pkl';untrusted.write_bytes(pickle.dumps(eval))
            with self.assertRaisesRegex(ValueError,'Unsupported data constructor'):read_data(untrusted)
        value=os.environ.get('CCTV_LEARNED_QUEUE_MODEL')
        if value:
            model=QueueMembershipModel(value)
            model_features=np.concatenate((features,poses),axis=1) if model.spec.get('requires_predicted_pose') else features
            scores=model.predict(model_features)
            self.assertEqual(scores.shape,(3,));self.assertTrue(np.isfinite(scores).all())
            self.assertTrue(((scores>=0)&(scores<=1)).all())
            self.assertEqual(model.spec['status'],'experimental_not_default')


if __name__=='__main__':unittest.main()
