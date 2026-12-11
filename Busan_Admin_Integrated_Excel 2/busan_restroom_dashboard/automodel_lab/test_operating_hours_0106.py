"""Run from busan_restroom_dashboard: python -m unittest automodel_lab.test_operating_hours_0106 -v."""
import unittest
import numpy as np
import pandas as pd
from pandas.testing import assert_frame_equal
from .excluded_forecast import (DEFAULT_EXCLUDED_HOURS, outside_hours,
    suggest_exclusion, future_times, forecast_excluded, run_saved_excluded)
from .forecast import normalize


def history(days=30, interval=1, groups=('TOILET_A',)):
    times=pd.date_range('2026-09-15',periods=days*1440//interval,freq=f'{interval}min')
    times=times[outside_hours(pd.Series(times),DEFAULT_EXCLUDED_HOURS).to_numpy()]
    return pd.concat([pd.DataFrame({'time':times,'value':2+times.hour/10,'room':name})
                      for name in groups],ignore_index=True)


class OperatingHoursTest(unittest.TestCase):
    def test_29_daily_gaps_keep_original_timestamps_and_values(self):
        frame=history()
        frame=frame.loc[frame.time.ge(pd.Timestamp('2026-09-15 06:00'))].reset_index(drop=True)
        before=frame.copy(deep=True)
        self.assertEqual(int((frame.time.diff()>pd.Timedelta(minutes=1)).sum()),29)
        data=normalize(frame,'time','value','room',1,excluded_hours=DEFAULT_EXCLUDED_HOURS)
        actual=data['TOILET_A']
        self.assertEqual(len(actual),len(frame))
        self.assertEqual(actual.time.tolist(),frame.time.tolist())
        self.assertEqual(actual.value.tolist(),frame.value.tolist())
        self.assertFalse(actual.value.eq(0).any())
        assert_frame_equal(frame,before)
        self.assertTrue(suggest_exclusion(frame,'time','room',1))

    def test_closure_endpoints(self):
        times=pd.Series(pd.to_datetime(['2026-09-15 00:59','2026-09-15 01:00',
                                       '2026-09-15 05:59','2026-09-15 06:00']))
        self.assertEqual(outside_hours(times,DEFAULT_EXCLUDED_HOURS).tolist(),[True,False,False,True])

    def test_missing_operating_minute_still_fails(self):
        frame=history()
        for stamp in ['2026-09-16 00:58','2026-09-16 06:00','2026-09-16 06:01']:
            with self.subTest(stamp=stamp),self.assertRaisesRegex(ValueError,'다른 간격'):
                normalize(frame[frame.time.ne(pd.Timestamp(stamp))],'time','value','room',1,
                          excluded_hours=DEFAULT_EXCLUDED_HOURS)

    def test_missing_entire_operating_day_still_fails(self):
        frame=history()
        with self.assertRaisesRegex(ValueError,'다른 간격'):
            normalize(frame[frame.time.dt.day.ne(16)],'time','value','room',1,
                      excluded_hours=DEFAULT_EXCLUDED_HOURS)

    def test_no_mode_and_old_mode_do_not_silently_accept_gap(self):
        frame=history()
        for hours in [None,(2,5)]:
            with self.subTest(hours=hours),self.assertRaisesRegex(ValueError,'다른 간격'):
                normalize(frame,'time','value','room',1,excluded_hours=hours)

    def test_three_rooms_each_validate_their_own_history(self):
        frame=history(groups=('TOILET_A','TOILET_B','TOILET_C'))
        self.assertEqual(len(normalize(frame,'time','value','room',1,
                                      excluded_hours=DEFAULT_EXCLUDED_HOURS)),3)
        missing=(frame.room.eq('TOILET_B')&frame.time.eq(pd.Timestamp('2026-09-16 06:01')))
        with self.assertRaisesRegex(ValueError,'TOILET_B'):
            normalize(frame.loc[~missing],'time','value','room',1,excluded_hours=DEFAULT_EXCLUDED_HOURS)

    def test_future_keeps_wall_clock_horizon_and_skips_closed_times(self):
        times=future_times('2026-09-15 00:59',1,361,DEFAULT_EXCLUDED_HOURS)
        self.assertEqual(times[0],pd.Timestamp('2026-09-15 06:00'))
        self.assertEqual(times[-1],pd.Timestamp('2026-09-15 07:00'))
        self.assertEqual(len(times),61)
        with self.assertRaisesRegex(ValueError,'06:00'):
            future_times('2026-09-15 00:59',1,300,DEFAULT_EXCLUDED_HOURS)

    def test_auto_suggestion_does_not_hide_a_whole_missing_day(self):
        frame=history(days=3)
        frame=frame[frame.time.dt.day.isin([15,17])&frame.time.dt.hour.ge(6)]
        self.assertFalse(suggest_exclusion(frame,'time','room',1))

    def test_training_and_saved_model_use_same_hours(self):
        frame=history(days=14,interval=60)
        future,comparison,test,report,bundle=forecast_excluded(frame,'time','value','room',
            60,480,True,None,False,None,DEFAULT_EXCLUDED_HOURS)
        self.assertEqual(bundle['excluded_hours'],[1,6])
        self.assertEqual(report['제외시간'],[1,6])
        self.assertEqual(len(comparison),3)
        for result in (future,test):
            self.assertTrue(outside_hours(result['예측시각'],DEFAULT_EXCLUDED_HOURS).all())
        reused,updated,audit=run_saved_excluded(bundle,None,480,False)
        assert_frame_equal(future,reused)
        self.assertEqual(audit['제외시간'],[1,6])
        self.assertTrue(np.isfinite(future['예측값']).all())


if __name__=='__main__':unittest.main()
