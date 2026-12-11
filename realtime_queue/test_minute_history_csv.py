"""Fast timeline simulation: no hour-long inference or fabricated real results."""
import codecs
import copy
import csv
import io
import json
import tempfile
import unittest
from pathlib import Path

from minute_history_csv import FIELDS,MinuteHistoryCsv,validate_csv_options

BASE=Path(__file__).resolve().parent


def options():
    return {'enabled':True,'restroom_id':'TOILET_A','video_id':'SIM_20260915_TOILET_A',
            'capture_start':'2026-09-15T12:58:00+09:00','capture_time_kind':'virtual',
            'measurement_status_label':'테스트합성데이터'}


def config():
    return {'reference_size':[1000,1000],'confidence':.1,'rules':{'max_observation_gap_s':.25,'entry_exit_counting_enabled':True,'exit_counting_enabled':True},
            'web_calibration':{'lines':{'queue_start':[[.2,.1],[.8,.1]],'5':[[.2,.3],[.8,.3]],
                                        '10':[[.2,.5],[.8,.5]],'15':[[.2,.7],[.8,.7]]},
                               'distance_setting':{'mode':'user_defined','reference':'queue_start','origin_m':0,
                                                   'units':'m','values':{'5':5,'10':10,'15':15}}}}


def frame(t,entries=0,exits=0):
    c=config()
    return {'time_s':t,'reset_reasons':[],
            'tracked_persons':[{'id':i,'xyxy':[380,y-100,420,y],'confidence':.9} for i,y in enumerate((200,400,450),1)],
            'analysis':{'snapshot':{'entries':entries,'exits':exits,'inside_estimate':27,'current_waiting_estimate':3,
                                    'counts_complete':True,'measurement_status':'테스트합성데이터'},
                        'calibration':c['web_calibration'],
                        'queue_estimate':{'status':'provisional_estimate','candidate_track_ids':[1,2,3]}}}


def read(path):
    return list(csv.reader(io.StringIO(path.read_text(encoding='utf-8-sig'),newline='')))


class MinuteHistoryCsvTest(unittest.TestCase):
    def test_schema_minute_deltas_hour_rotation_unknowns_and_partial(self):
        (Path(__file__).resolve().parent/'outputs').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);writer=MinuteHistoryCsv(root/'hour',options(),config())
            for tick in range(36601):
                minute,phase=divmod(tick,600)
                writer.observe(frame(tick/10,2*minute+int(phase>=200)+int(phase>=400),minute+int(phase>=500)))
            writer.finish(3660.)
            self.assertEqual(writer.rows_written,61)
            self.assertEqual(len(writer.paths),2)
            first,second=map(read,writer.paths)
            self.assertEqual(first[0],FIELDS)
            self.assertEqual(len(first),61)
            self.assertEqual(len(second),2)
            self.assertTrue(all(len(row)==9 for row in first+second))
            self.assertTrue(all(row[4:7]==['2','27','3'] for row in first[1:]+second[1:]))
            self.assertEqual(first[1][:4],['2026-09-15 12:58:00','2026-09-15 12:59:00','TOILET_A','SIM_20260915_TOILET_A'])
            self.assertEqual(first[-1][1],'2026-09-15 13:58:00')
            self.assertEqual(second[1][0],'2026-09-15 13:58:00')
            self.assertEqual(first[1][-1],'5m 이상~10m 미만')
            self.assertIn('모의시각',first[1][-2]);self.assertIn('테스트합성데이터',first[1][-2])
            self.assertEqual(writer.paths[0].read_bytes().count(codecs.BOM_UTF8),1)
            # Events exactly on a minute boundary must not leak backward.
            boundary=MinuteHistoryCsv(root/'boundary',options(),config())
            for tick in range(601):boundary.observe(frame(tick/10,int(tick>=600),0))
            boundary.finish(60.1)
            rows=read(boundary.paths[0])
            self.assertEqual(rows[1][4],'0');self.assertEqual(rows[2][4],'1')
            self.assertIn('부분구간',rows[2][7])
            # A source gap must not turn unavailable counts into zero.
            gap=MinuteHistoryCsv(root/'gap',options(),config())
            gap.observe(frame(0));bad=frame(60,4,2);bad['reset_reasons']=['source_time_gap'];gap.observe(bad);gap.finish(60.1)
            gap_row=read(gap.paths[0])[1]
            self.assertEqual(gap_row[4:7],['','',''])
            self.assertIn('원본관측누락',gap_row[7])
            unknown=MinuteHistoryCsv(root/'unknown',options(),config());missing=frame(0)
            missing['analysis']['snapshot']={'entries':None,'exits':None,'inside_estimate':None,'current_waiting_estimate':None}
            missing['analysis']['queue_estimate']={'status':'unknown'}
            unknown.observe(missing);unknown.finish(.1)
            self.assertEqual(read(unknown.paths[0])[1][4:7],['','',''])
            # Zero is an observed value and must remain zero.
            zero=MinuteHistoryCsv(root/'zero',options(),config());empty=frame(0)
            empty['analysis']['snapshot'].update(inside_estimate=0,current_waiting_estimate=0)
            empty['analysis']['queue_estimate']['candidate_track_ids']=[];empty['tracked_persons']=[]
            zero.observe(empty);zero.finish(.1)
            self.assertEqual(read(zero.paths[0])[1][4:7],['0','0','0'])
            self.assertEqual(read(zero.paths[0])[1][-1],'')
            # Custom metres must be used rather than silently reverting to 5/10/15.
            custom=copy.deepcopy(config());custom['web_calibration']['distance_setting']['values']={'5':3,'10':7.5,'15':12}
            custom_writer=MinuteHistoryCsv(root/'custom',options(),custom);custom_row=frame(0)
            custom_row['analysis']['calibration']=custom['web_calibration'];custom_writer.observe(custom_row);custom_writer.finish(.1)
            self.assertEqual(read(custom_writer.paths[0])[1][-1],'3m 이상~7.5m 미만')
            # Default: entry counting off; entry and inside say 미측정, waiting stays.
            default=copy.deepcopy(config());del default['rules']['entry_exit_counting_enabled']
            off=MinuteHistoryCsv(root/'off',options(),default);off.observe(frame(0,3,1));off.observe(frame(.1,5,2));off.finish(.2)
            off_row=read(off.paths[0])[1]
            self.assertEqual(off_row[4:7],['미측정','미측정','3'])
            self.assertIn('입장미측정',off_row[7]);self.assertNotIn('내부잔류미산정',off_row[7])
            # Lines applied mid-minute and a brief source reset: the counted part is
            # written as a tagged minimum instead of blanking the whole minute.
            late=MinuteHistoryCsv(root/'late',options(),config())
            unset=frame(0);unset['analysis']['snapshot'].update(entries=None,exits=None);late.observe(unset)
            for tick in range(1,300):
                row=frame(tick/10,int(tick>=200),0)
                if tick==150:row['reset_reasons']=['declared_source_discontinuity']
                late.observe(row)
            late.finish(30)
            late_row=read(late.paths[0])[1]
            self.assertEqual(late_row[4],'1')
            self.assertIn('원본관측누락_구간입퇴장최소값',late_row[7])
            # Entries only: the inside column says 미측정 and the tags say why.
            entry_only=copy.deepcopy(config());del entry_only['rules']['exit_counting_enabled']
            half=MinuteHistoryCsv(root/'half',options(),entry_only);half.observe(frame(0,3,1));half.observe(frame(.1,5,2));half.finish(.2)
            half_row=read(half.paths[0])[1]
            self.assertEqual(half_row[4:6],['2','미측정'])
            self.assertIn('퇴장미검증',half_row[7]);self.assertIn('입장_시험값',half_row[7])
            # Distance mode: the connected queue fills the waiting column; unconfirmed gives a minimum.
            for name,queue,expected in (('est',{'status':'provisional_estimate','candidate_track_ids':[1,2,3]},'4'),('min',{'status':'collecting_evidence','candidate_people':2},'2')):
                w=MinuteHistoryCsv(root/name,options(),config());row=frame(0)
                del row['analysis']['snapshot']['current_waiting_estimate']
                if name=='est':row['analysis']['snapshot']['queue_people_estimate']=4
                row['analysis']['queue_estimate']=queue;w.observe(row);w.finish(.1)
                got=read(w.paths[0])[1];self.assertEqual(got[6],expected)
                self.assertEqual('현재대기_최소값' in got[7],name=='min')
            # The file (header only, UTF-8 BOM) exists as soon as analysis starts.
            early=MinuteHistoryCsv(root/'early',options(),config())
            self.assertEqual(len(early.paths),1);self.assertEqual(read(early.paths[0]),[FIELDS])
            self.assertTrue(early.paths[0].read_bytes().startswith(codecs.BOM_UTF8))
            malformed=options();malformed['capture_start']='2026-09-15T12:58:00'
            with self.assertRaises(ValueError):validate_csv_options(malformed)
            # Persist an explicitly synthetic example for inspecting the exact schema.
            (BASE/'outputs/csv_history_example_1hour.csv').write_bytes(writer.paths[0].read_bytes())
            report={'result':'passed','schema':FIELDS,'simulated_duration_seconds':3660,'file_rows':[60,1],
                    'interval_deltas_verified':True,'boundary_event_verified':True,'unknown_vs_zero_verified':True,
                    'partial_interval_verified':True,'custom_metres_verified':True,'real_model_accuracy_test':False}
            (BASE/'outputs/minute_csv_test_result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')


if __name__=='__main__':unittest.main()
