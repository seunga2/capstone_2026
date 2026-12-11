"""Frame-boundary calibration changes without restarting the source or tracker."""
import copy
import json
from pathlib import Path

from calibration_bridge import LineCrossingEngine,normalize_web_calibration,queue_analysis_ready
from source_input import validate_camera


class RuntimeCalibration:
    def __init__(self,config,engine,source_key,control_file):
        self.config=config;self.engine=engine;self.source_key=source_key
        self.control_file=Path(control_file);self.revision=0;self.stamp=None
        self.error=None;self.applied_at=None;self.last_engine=engine;self.last_time=None;self.recent=[]

    def refresh(self,t):
        try:
            stamp=self.control_file.stat().st_mtime_ns
            if stamp==self.stamp:return
            self.stamp=stamp
            payload=json.loads(self.control_file.read_text(encoding='utf-8'))
            revision=payload['revision'];draft=payload['calibration']
            if not isinstance(draft,dict):raise ValueError('Calibration must be an object')
            if type(revision) is not int or revision<0:raise ValueError('Invalid calibration revision')
            if revision<=self.revision:return
            validate_camera(draft,self.source_key,self.config.get('source_type')=='stream')
            normalized=normalize_web_calibration(draft,allow_incomplete=True)
            if normalized['reference_size']!=self.config['reference_size']:
                raise ValueError('Calibration must use the current source dimensions')
            updated={**copy.deepcopy(self.config),**normalized}
            previous=self.engine or self.last_engine
            engine=LineCrossingEngine(updated) if queue_analysis_ready(updated) else None
            if engine and previous:
                for key in ('entries','exits','complete','uncertainty','crossing_counts','recent_crossings'):
                    setattr(engine,key,copy.deepcopy(getattr(previous,key)))
                engine.last_time=self.last_time
                engine.blank_offset=previous.blank_offset;engine.last_real_t=previous.last_real_t
                same_entry=(previous.config.get('boundary')==updated['boundary'] and
                            previous.config.get('entry_direction')==updated['entry_direction'] and self.engine is not None)
                if same_entry:
                    engine.tracks=copy.deepcopy(previous.tracks)
                    if engine.door is not None and previous.door is not None:engine.door=copy.deepcopy(previous.door)
                else:engine.complete=False;engine.uncertainty.add('entry_calibration_changed_or_missing')
                old=previous.config.get('web_calibration',{});new=updated.get('web_calibration',{})
                if old.get('lines')==new.get('lines') and old.get('distance_setting')==new.get('distance_setting'):
                    engine.queue_estimator=previous.queue_estimator;engine.queue_replay=previous.queue_replay
                elif self.engine is not None:
                    # Same source continuity: re-evaluate the recent past under the new lines.
                    engine.replay_queue_history(list(previous.queue_replay))
                else:engine.blank_offset=0.;engine.replay_queue_history(self._recent())
            elif engine and self.last_time is not None:
                engine.complete=False;engine.uncertainty.add('calibration_started_after_tracking')
                engine.replay_queue_history(self._recent())
            if engine:self.last_engine=engine
            self.engine=engine;self.config=updated;self.revision=revision;self.applied_at=t;self.error=None
        except FileNotFoundError:pass
        except (ValueError,KeyError,TypeError,OSError) as error:self.error=str(error)

    def _recent(self):
        # Tracking ran without queue lines; the last seconds are still evidence.
        horizon=float(self.config['rules'].get('waiting_confirm_s',3.))+float(self.config['rules'].get('motion_window_s',1.))+2.
        return [frame for frame in self.recent if self.recent and self.recent[-1][0]-frame[0]<=horizon]

    def consume(self,result):
        t=result['source_time_s']
        if result.get('counter_reset_required'):self.recent=[]
        self.refresh(t)
        if not result.get('source_blank'):
            self.recent.append((t,list(result['observations'])))
            horizon=float(self.config['rules'].get('waiting_confirm_s',3.))+float(self.config['rules'].get('motion_window_s',1.))+2.
            while self.recent and t-self.recent[0][0]>horizon:self.recent.pop(0)
        if self.engine is None and self.last_engine and result.get('counter_reset_required'):
            self.last_engine.tracks.clear();self.last_engine.queue_estimator.tracks.clear()
            self.last_engine.queue_estimator.lost.clear();self.last_engine.queue_estimator.duplicate_pairs.clear()
            self.last_engine.complete=False;self.last_engine.uncertainty.add('source_continuity_lost')
        if self.engine:analysis=self.engine.consume(result)
        else:
            previous=self.last_engine
            analysis={'status':'tracking_waiting_for_calibration','snapshot':{
                'source_time_s':t,'entries':previous.entries if previous else None,
                'exits':previous.exits if previous else None,'inside_estimate':None,
                'queue_people_estimate':None,'counts_complete':False,'expected_wait_s':None},
                'entry_exit_events':[],'queue_estimate':{'status':'unknown','candidate_people':None},
                'calibration':copy.deepcopy(self.config.get('web_calibration')),
                'reason':'Tracking continues; apply the queue start and distance reference lines.'}
        self.last_time=t
        analysis['runtime_calibration']={'revision':self.revision,'applied_at_s':self.applied_at,
            'error':self.error,'entry_counting_active':bool(self.engine and self.engine.boundary is not None),
            'queue_analysis_active':self.engine is not None,'entry_exit_issue':self.config.get('entry_exit_issue')}
        return analysis
