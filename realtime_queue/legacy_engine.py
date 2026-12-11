"""Headless reuse of existing Counter and manual-distance rules, without web/UI code."""
import copy,math,sys
from realtime_adapter import REPO,LegacyCounterBridge
# Local distance helpers are bundled with this package.
from cctv.core import Counter
from cctv.config import validate,record_interval_s
from distance_demo import evaluate,unavailable
from distance_stability import at_time,unknown,HOLD_SECONDS,MAX_SAMPLE_GAP,CONSECUTIVE_OBSERVATIONS
from distance_occupancy import occupancy,unavailable as occupancy_unavailable

class IncrementalDistance:
 """Constant-memory equivalent of legacy distance_stability.stabilize."""
 def __init__(self):self.reset()
 def reset(self):
  self.accepted=None;self.last_valid=None;self.previous_t=None;self.pending_band=None;self.pending_count=0;self.pending_source=None;self.latest=None
 def step(self,rec,raw):
  t=float(rec['interval_end_s'])
  if not math.isfinite(t) or (self.previous_t is not None and t<=self.previous_t):raise ValueError('distance times must increase')
  gap=self.previous_t is not None and t-self.previous_t>MAX_SAMPLE_GAP
  expired=self.last_valid is not None and t-self.last_valid>HOLD_SECONDS+1e-9
  if expired:self.accepted=None
  if gap or expired:self.pending_band=None;self.pending_count=0;self.pending_source=None
  source=rec.get('detail',{}).get('state',{}).get('source_time_s')
  valid=(raw.get('reached_m') is not None and isinstance(source,(int,float)) and math.isfinite(source) and 0<=t-source<=MAX_SAMPLE_GAP)
  pending_message=None
  if valid:
   band=raw['reached_m']
   if self.accepted is None or band==self.accepted['reached_m']:
    self.accepted=dict(raw);self.last_valid=float(source);self.pending_band=None;self.pending_count=0;self.pending_source=None
   else:
    if band!=self.pending_band:self.pending_band=band;self.pending_count=1
    elif self.pending_source is not None and source>self.pending_source+1e-9:self.pending_count+=1
    self.pending_source=float(source)
    if self.pending_count>=CONSECUTIVE_OBSERVATIONS:
     self.accepted=dict(raw);self.last_valid=float(source);self.pending_band=None;self.pending_count=0;self.pending_source=None
    else:pending_message='단계 변경 연속 관측 확인 중 · 원시 판정 '+raw['status']
  else:self.pending_band=None;self.pending_count=0;self.pending_source=None
  if self.accepted is not None:
   result={**self.accepted,'last_valid_time_s':self.last_valid,'held':not valid or pending_message is not None,'raw_status':raw['status'],'raw_wait':raw['wait'],'raw_reason':raw['reason'],'pending_change':pending_message}
   self.latest=at_time(result,t,t)
  else:self.latest=unknown(('마지막 유효 관측 이후 3초 초과 · ' if expired else '')+raw['reason'],raw,self.last_valid)
  self.previous_t=t
  return self.latest
 def at(self,t):
  return at_time(self.latest,t,self.previous_t) if self.latest else unknown('이 시점의 거리 분석 기록이 없습니다.')

class LegacyAnalysisEngine:
 """One configured camera; preserve legacy rules and reporting cadence."""
 def __init__(self,camera_config,distance_setting=None,source_key=None):
  self.config=copy.deepcopy(camera_config)
  validate(self.config,require_zones=True,video_size=tuple(self.config['reference_size']))
  self.bridge=LegacyCounterBridge(Counter(self.config,*self.config['reference_size']))
  self.setting=copy.deepcopy(distance_setting);self.source_key=source_key
  self.interval=float(record_interval_s(self.config));self.stability=IncrementalDistance()
  self.next_sample=None;self.previous_snapshot=None
 def consume(self,result):
  snapshot,events,diagnostics=self.bridge.update(result)
  # The legacy batch counter accumulates its entire event log. This engine
  # returns each event to its caller for streaming persistence instead.
  self.bridge.counter.events.clear()
  t=snapshot['source_time_s']
  if result['counter_reset_required']:
   self.stability.reset();self.previous_snapshot=None;self.next_sample=None
  if self.next_sample is None:self.next_sample=math.ceil(t/self.interval-1e-9)*self.interval
  records=[]
  while self.next_sample<=t+1e-9:
   state=snapshot if abs(t-self.next_sample)<1e-8 else self.previous_snapshot
   if state is not None:
    record={'interval_end_s':self.next_sample,'detail':{'state':state}}
    raw=evaluate(record,self.setting,self.source_key) if self.setting else unavailable('수동 5m·10m·15m 기준선 미설정')
    stable=self.stability.step(record,raw)
    records.append({'record':record,'distance_raw':raw,'distance_stable':stable})
   self.next_sample+=self.interval
  self.previous_snapshot=snapshot
  counts=occupancy(snapshot,self.setting,self.source_key) if self.setting else occupancy_unavailable('Manual reference lines are not configured')
  return {'snapshot':snapshot,'entry_exit_events':events,'diagnostics':diagnostics,'records':records,'distance_current':self.stability.at(t),'distance_occupancy':counts}
