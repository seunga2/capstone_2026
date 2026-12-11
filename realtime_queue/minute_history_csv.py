"""Nine-column minute history; 60 complete minute rows per session-hour CSV."""
import codecs
import copy
import csv
import io
import math
import os
import re
from datetime import datetime,timedelta,timezone
from pathlib import Path
from types import SimpleNamespace

FIELDS=['촬영시작시각','촬영종료시각','화장실ID','화장실_영상ID','구간_입장인원',
        '내부잔류인원_추정','현재대기인원_추정','측정상태','마지막대기자_거리구간']
# Value written in a count column that is not measured (counting off or unvalidated).
NOT_MEASURED='미측정'
KST=timezone(timedelta(hours=9))


def validate_csv_options(options):
    if not isinstance(options,dict) or type(options.get('enabled',False)) is not bool:
        raise ValueError('csv_export.enabled must be boolean')
    if not options.get('enabled'):return None
    result=copy.deepcopy(options)
    for key in ('restroom_id','video_id'):
        value=result.get(key)
        if not isinstance(value,str) or not value.strip() or len(value)>128 or any(ord(c)<32 for c in value):
            raise ValueError('CSV requires a nonempty '+key)
        value=value.strip()
        if value[0] in '=+-@':raise ValueError('CSV IDs must start with a letter, digit or underscore')
        result[key]=value
    raw=result.get('capture_start')
    if not isinstance(raw,str):raise ValueError('CSV requires capture_start with timezone')
    try:start=datetime.fromisoformat(raw)
    except ValueError:raise ValueError('Invalid CSV capture_start') from None
    if start.tzinfo is None:raise ValueError('CSV capture_start requires timezone, e.g. +09:00')
    result['capture_start']=start.astimezone(KST).isoformat()
    if result.get('capture_time_kind','real') not in ('real','virtual'):
        raise ValueError('CSV capture_time_kind must be real or virtual')
    return result


def _count(value):
    return value if type(value) is int and value>=0 else None


class MinuteHistoryCsv:
    def __init__(self,directory,options,config):
        self.options=validate_csv_options(options)
        if self.options is None:raise ValueError('CSV export is not enabled')
        self.directory=Path(directory);self.directory.mkdir(parents=True,exist_ok=True)
        self.config=copy.deepcopy(config)
        self.capture_start=datetime.fromisoformat(self.options['capture_start'])
        self.max_gap=float(config.get('rules',{}).get('max_observation_gap_s',.25))
        # Entries are written when enabled; exits (and the inside count, which
        # needs them) only when exit counting is enabled separately.
        self.entry_exit=config.get('rules',{}).get('entry_exit_counting_enabled') is True
        self.exits_enabled=self.entry_exit and config.get('rules',{}).get('exit_counting_enabled') is True
        self.minute=0;self.last=None;self.last_t=None;self.previous_totals=None
        self.deltas=[0,0];self.counts_seen=False;self.counts_partial=False;self.bad_ranges=[];self.tags=set()
        self.paths=[];self.rows_written=0;self.finished=False
        def slug(text):return re.sub(r'[^\w.-]+','_',text,flags=re.UNICODE)[:80]
        self.prefix=slug(self.options['restroom_id'])+'_'+slug(self.options['video_id'])+'_'+self.capture_start.strftime('%Y%m%d_%H%M%S')
        # The file exists (header only) as soon as analysis starts; rows are appended each minute.
        self._file(1)

    def _file(self,part):
        path=self.directory/f'{self.prefix}_hour_{part:04d}.csv'
        if path not in self.paths:
            header=io.StringIO(newline='');csv.writer(header).writerow(FIELDS)
            with path.open('xb') as handle:handle.write(codecs.BOM_UTF8+header.getvalue().encode('utf-8'))
            self.paths.append(path)
        return path

    def observe(self,row):
        if self.finished:raise RuntimeError('CSV recorder already finished')
        t=row['time_s']
        if type(t) not in (float,int) or not math.isfinite(t) or t<0 or (self.last_t is not None and t<=self.last_t):
            raise ValueError('CSV source timestamps must increase')
        if self.last_t is None and t>self.max_gap:self.bad_ranges.append((0,t))
        if self.last_t is not None and (t-self.last_t>self.max_gap+1e-9 or row.get('reset_reasons')):
            self.bad_ranges.append((self.last_t,t+1e-9))
        # A frame/event exactly at 60s belongs to the next minute.
        while t+1e-9>=(self.minute+1)*60:
            self._emit((self.minute+1)*60,False)
            self.minute+=1;self.deltas=[0,0];self.counts_partial=False;self.tags=set()
            self.counts_seen=self.previous_totals is not None and None not in self.previous_totals
            self.bad_ranges=[pair for pair in self.bad_ranges if pair[1]>self.minute*60]
        analysis=row.get('analysis') or {};snapshot=analysis.get('snapshot',analysis)
        revision=row.get('calibration_revision')
        if revision is not None:
            if hasattr(self,'calibration_revision') and revision!=self.calibration_revision:self.tags.add('기준선변경구간')
            self.calibration_revision=revision
        totals=(_count(snapshot.get('entries')),_count(snapshot.get('exits')))
        # Counts observed in part of a minute are still written (as a minimum,
        # tagged); only a minute with no counting at all stays blank.
        if None in totals:self.counts_partial=True
        else:
            self.counts_seen=True
            if self.previous_totals is not None and None not in self.previous_totals:
                changes=[totals[i]-self.previous_totals[i] for i in (0,1)]
                if any(change<0 for change in changes):self.counts_partial=True;self.tags.add('입퇴장누계초기화')
                else:self.deltas=[self.deltas[i]+changes[i] for i in (0,1)]
            elif self.last_t is not None:self.counts_partial=True
        self.previous_totals=totals
        if snapshot.get('counts_complete') is False:self.tags.add('집계불완전_관측값')
        if snapshot.get('measurement_status'):self.tags.add(snapshot['measurement_status'])
        self.last=copy.deepcopy(row);self.last_t=float(t)

    def _tail_band(self,row):
        analysis=row.get('analysis') or {};queue=analysis.get('queue_estimate') or {}
        calibration=analysis.get('calibration') or self.config.get('web_calibration') or {}
        setting=calibration.get('distance_setting') or {}
        values=[setting.get('values',{}).get(key) for key in ('5','10','15')]
        if queue.get('status')=='provisional_estimate':
            identities=set(queue.get('candidate_track_ids',[]))
            if not identities:return '',[]
            from calibration_bridge import observed_distance_occupancy
            observations=[SimpleNamespace(track_id=o['id'],box=o['xyxy'],confidence=o['confidence'])
                          for o in row.get('tracked_persons',[]) if o['id'] in identities]
            if len(observations)!=len(identities):return '',['마지막대기자관측불확실']
            config={**self.config,'web_calibration':calibration}
            result=observed_distance_occupancy(config,observations)
            if result['status']!='observed_only':return '',['대기자거리미산정']
            thresholds={**result.get('support_track_reached_m',{}),**result.get('track_reached_m',{})}
            reached=max((thresholds.get(identity,0) for identity in identities),default=0)
            tags=['대기후보거리_추정']
            if setting.get('mode')=='user_defined':tags.append('거리기준_사용자지정')
        else:
            distance=analysis.get('distance_current') or {}
            if distance.get('tail_track_id') is None:return '',['마지막대기자거리미산정']
            reached=distance.get('reached_m');values=[5,10,15];tags=['기존수동거리기준']
        if reached is None or any(type(v) not in (int,float) or not math.isfinite(v) for v in values):
            return '',['대기자거리미산정']
        if reached<values[0]:return f'{values[0]:g}m 미만',tags
        if reached<values[1]:return f'{values[0]:g}m 이상~{values[1]:g}m 미만',tags
        if reached<values[2]:return f'{values[1]:g}m 이상~{values[2]:g}m 미만',tags
        return f'{values[2]:g}m 이상',tags

    def _emit(self,end,partial):
        start=self.minute*60;tags=set(self.tags)
        gap=any(a<end and b>start for a,b in self.bad_ranges)
        missing=sum(max(0.,min(b,end)-max(a,start)) for a,b in self.bad_ranges)
        # A brief break (a reset or cut) keeps the counts as a tagged minimum;
        # when most of the interval was not observed the counts stay blank.
        mostly_missing=missing>=.5*max(end-start,1e-9)
        fresh=self.last is not None and 0<=end-self.last_t<=self.max_gap+1e-8
        counts=list(self.deltas) if self.counts_seen and self.last is not None and not mostly_missing else [None,None]
        snapshot={};band=''
        if fresh:
            analysis=self.last.get('analysis') or {};snapshot=analysis.get('snapshot',analysis)
            band,tail_tags=self._tail_band(self.last);tags.update(tail_tags)
            if (analysis.get('queue_congestion') or {}).get('level')=='very_congested':tags.add('매우혼잡')
        else:tags.add('구간말관측없음')
        if not self.entry_exit:counts=[NOT_MEASURED,None];tags.add('입장미측정')
        else:
            if mostly_missing:tags.add('원본관측누락_구간입퇴장미산정')
            elif gap:tags.add('원본관측누락_구간입퇴장최소값')
            elif self.counts_partial and counts[0] is not None:tags.add('입퇴장_일부구간만집계')
            tags.add('입장_시험값')
            if not self.exits_enabled:counts=[counts[0],None];tags.add('퇴장미검증')
        if partial:tags.add('부분구간')
        if self.options.get('capture_time_kind','real')=='virtual':tags.add('모의시각')
        inside=_count(snapshot.get('inside_estimate')) if self.exits_enabled else NOT_MEASURED
        waiting=_count(snapshot.get('current_waiting_estimate',snapshot.get('total_queue_estimate')))
        if waiting is None and fresh:
            # Distance mode reports the connected queue; an unconfirmed queue gives its minimum.
            queue=(self.last.get('analysis') or {}).get('queue_estimate') or {}
            waiting=_count(snapshot.get('queue_people_estimate'))
            if waiting is None and queue.get('status')=='collecting_evidence' and _count(queue.get('candidate_people')) is not None:
                waiting=queue['candidate_people'];tags.add('현재대기_최소값')
        if inside is None and self.exits_enabled:tags.add('내부잔류미산정')
        if waiting is None:tags.add('현재대기미산정')
        tags.add('정확도검증전')
        if self.options.get('measurement_status_label'):tags.add(str(self.options['measurement_status_label']))
        begin=(self.capture_start+timedelta(seconds=start)).strftime('%Y-%m-%d %H:%M:%S')
        finish=(self.capture_start+timedelta(seconds=end)).strftime('%Y-%m-%d %H:%M:%S')
        row=[begin,finish,self.options['restroom_id'],self.options['video_id'],counts[0],inside,waiting,';'.join(sorted(tags)),band]
        path=self._file(self.minute//60+1)
        buffer=io.StringIO(newline='');csv.writer(buffer).writerow(row)
        with path.open('ab') as handle:
            handle.write(buffer.getvalue().encode('utf-8'));handle.flush();os.fsync(handle.fileno())
        self.rows_written+=1

    def finish(self,end_time_s=None):
        if self.finished:return
        if self.last_t is None:self.finished=True;return
        end=self.last_t if end_time_s is None else end_time_s
        if end is not None:
            if not math.isfinite(end) or end<self.last_t:raise ValueError('CSV end time precedes last frame')
            if end-self.last_t>self.max_gap:self.bad_ranges.append((self.last_t,end))
            while end+1e-9>=(self.minute+1)*60:
                self._emit((self.minute+1)*60,False);self.minute+=1
                self.deltas=[0,0];self.counts_seen=False;self.counts_partial=False;self.tags=set()
            if end>self.minute*60+1e-8:self._emit(end,True)
        self.finished=True

    def summary(self):
        return {'interval_seconds':60,'file_window_seconds':3600,'columns':FIELDS,
                'rows_written':self.rows_written,'files':[str(path) for path in self.paths],
                'time_basis':'source timeline; capture_start in KST; each file holds 60 minute intervals',
                'partial_final_interval':'written with 부분구간 status; no invented full minute'}
