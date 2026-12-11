"""Guard exact detection-to-track mapping and source-specific profile isolation."""
import copy
import sys
import unittest
from pathlib import Path

from realtime_adapter import REPO,ROOT as MODEL_RUN
sys.path.insert(0,str(REPO/'cctv-analysis/src'))
from cctv.detector import observations_from_tracks


class DetectorAssociationTest(unittest.TestCase):
    def test_exact_association_and_profile_isolation(self):
        raw=[{'box':[10,20,30,80],'confidence':.8,'class_id':0},
             {'box':[90,30,120,100],'confidence':.9,'class_id':0}]
        tracks=[[91,31,119,99,11,.9,0,1],[11,21,29,79,22,.8,0,0]]
        before=copy.deepcopy((tracks,raw))
        old=observations_from_tracks(tracks,raw)
        current=observations_from_tracks(tracks,raw,'matched_detection')
        self.assertEqual([o.track_id for o in current],[11,22])
        self.assertEqual(current[0].box,tuple(raw[1]['box']))
        self.assertEqual(current[1].box,tuple(raw[0]['box']))
        self.assertEqual(old[0].box,tuple(tracks[0][:4]))
        self.assertEqual((tracks,raw),before)
        self.assertEqual(observations_from_tracks([],[],'matched_detection'),[])
        for index in (-1,2,.5):
            bad=copy.deepcopy(tracks);bad[0][7]=index
            with self.assertRaises(RuntimeError):observations_from_tracks(bad,raw,'matched_detection')
        bad=copy.deepcopy(tracks);bad[1][7]=1;bad[1][5]=.9
        with self.assertRaises(RuntimeError):observations_from_tracks(bad,raw,'matched_detection')
        bad=copy.deepcopy(raw);bad[1]['confidence']=.5
        with self.assertRaises(RuntimeError):observations_from_tracks(tracks,bad,'matched_detection')
        sys.path.insert(0,str(MODEL_RUN))
        import run_model
        key='a449e038d325d861d16e03227755fe4916cb02d721ac6e1af077d8afbd2d820d'
        selected,_=run_model.prepare_config(None,key,use_source_profile=True)
        shared,_=run_model.prepare_config(None,key)
        other,_=run_model.prepare_config(None,'another-source')
        original,_=run_model.prepare_config()
        self.assertEqual((selected['imgsz'],selected['observation_box_source']),(1536,'matched_detection'))
        self.assertEqual(other['imgsz'],1280)
        self.assertEqual(other.get('observation_box_source','kalman'),'kalman')
        self.assertEqual(original['imgsz'],1280)
        self.assertEqual(shared['imgsz'],other['imgsz'])
        self.assertEqual(shared['model_policy'],'shared')
        self.assertEqual(selected['model_policy'],'experimental_source_profile')
        self.assertEqual(selected['tracker'],other['tracker'])
        self.assertEqual(selected['confidence'],other['confidence'])


if __name__=='__main__':unittest.main()
