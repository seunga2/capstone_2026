"""Causal learned-queue shadow scoring; never modifies operational counts."""
import hashlib
import threading
import math
import multiprocessing
import queue
from collections import deque
from pathlib import Path
from queue_learning import QueueMembershipModel
from evaluate_queue_learning import observation_window


class LearnedQueueShadow:
    def __init__(self,path,refresh_s=.2,max_gap_s=.25,asynchronous=False):
        self.model=QueueMembershipModel(path)
        if self.model.spec.get('requires_predicted_pose'):raise ValueError('Live shadow adapter has no pose observations')
        self.sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest()
        self.history=deque(maxlen=256);self.cached=None;self.last_time=None;self.epoch=None
        self.refresh_s=refresh_s;self.max_gap_s=max_gap_s;self.history_resets=0
        self.asynchronous=asynchronous;self.lock=threading.Condition();self.pending=None;self.closed=False
        self.generation=0;self.last_request=-math.inf;self.error=None;self.worker=None
        if asynchronous:
            self.worker=threading.Thread(target=self._work,daemon=True);self.worker.start()

    def _score(self,history):
        t=history[-1]['time_s'];_,ids,features,valid=observation_window(history,t)
        scores=self.model.predict(features)
        return {'status':'shadow_only','applied_to_counts':False,'scored_at_source_s':t,
            'model_sha256':self.sha256,'threshold':self.model.spec['threshold'],
            'scores':{str(identity):float(scores[i]) for i,identity in enumerate(ids) if valid[i]},
            'selected_track_ids':[identity for i,identity in enumerate(ids) if valid[i] and scores[i]>=self.model.spec['threshold']]}

    def _work(self):
        while True:
            with self.lock:
                self.lock.wait_for(lambda:self.pending is not None or self.closed)
                if self.pending is None and self.closed:return
                generation,history=self.pending;self.pending=None
            try:
                value=self._score(history)
                with self.lock:
                    if generation==self.generation:self.cached=value;self.error=None
            except Exception as error:
                with self.lock:
                    if generation==self.generation:self.error=type(error).__name__

    def consume(self,row):
        with self.lock:return self._consume(row)

    def _consume(self,row):
        t=row['time_s'];epoch=row['epoch']
        if self.last_time is not None and t<=self.last_time:raise ValueError('Shadow source time must increase')
        reset=bool(row.get('reset_reasons')) or (self.epoch is not None and epoch!=self.epoch)
        if self.last_time is not None and t-self.last_time>self.max_gap_s:reset=True
        if reset:
            self.history.clear();self.cached=None;self.pending=None;self.history_resets+=1
            self.generation+=1;self.last_request=-math.inf
        # Retain observation data only, never a self-reference to the returned row.
        observed={'time_s':t,'epoch':epoch,'reset_reasons':list(row.get('reset_reasons',[])),
                  'tracked_persons':[dict(person,xyxy=list(person['xyxy'])) for person in row['tracked_persons']]}
        self.history.append(observed)
        while self.history and t-self.history[0]['time_s']>3+1e-9:self.history.popleft()
        self.last_time=t;self.epoch=epoch
        if self.asynchronous:
            if t-self.last_request>=self.refresh_s-1e-9:
                self.pending=(self.generation,list(self.history));self.last_request=t;self.lock.notify()
        elif self.cached is None or t-self.cached['scored_at_source_s']>=self.refresh_s-1e-9:
            self.cached=self._score(list(self.history))
        value=self.cached or {'status':'shadow_warming_up','applied_to_counts':False,'model_sha256':self.sha256,
                             'scored_at_source_s':None,'scores':{},'selected_track_ids':[]}
        return {**value,'history_resets':self.history_resets,'error':self.error}

    def close(self):
        if self.worker:
            with self.lock:self.closed=True;self.lock.notify()
            self.worker.join(timeout=5)

    def summary(self):
        return {'status':'shadow_only','applied_to_counts':False,'model_sha256':self.sha256,
                'refresh_s':self.refresh_s,'history_resets':self.history_resets,'asynchronous':self.asynchronous,'error':self.error}


def _process_shadow(incoming,outgoing,path,refresh_s,max_gap_s):
    try:
        scorer=LearnedQueueShadow(path,refresh_s,max_gap_s)
        while True:
            item=incoming.get()
            if item is None:return
            generation,row=item
            value=scorer.consume(row)
            try:outgoing.put_nowait((generation,value))
            except queue.Full:pass
    except Exception as error:
        try:outgoing.put_nowait((-1,{'error':type(error).__name__}))
        except queue.Full:pass


class ProcessLearnedQueueShadow:
    """Bounded optional comparison; overload drops shadow inputs, never counts."""
    def __init__(self,path,refresh_s=.2,max_gap_s=.25,worker_target=_process_shadow):
        self.sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest()
        self.refresh_s=refresh_s;self.max_gap_s=max_gap_s
        self.last_time=None;self.epoch=None;self.generation=0;self.history_resets=0
        self.cached=None;self.error=None;self.input_drops=0;self.closed=False
        ctx=multiprocessing.get_context('spawn')
        self.incoming=ctx.Queue(maxsize=8);self.outgoing=ctx.Queue(maxsize=8)
        self.worker=ctx.Process(target=worker_target,args=(self.incoming,self.outgoing,str(path),refresh_s,max_gap_s),daemon=True)
        self.worker.start()

    def snapshot(self):
        while True:
            try:generation,value=self.outgoing.get_nowait()
            except queue.Empty:break
            if generation==-1:self.error=value['error']
            elif generation==self.generation:self.cached=value
        value=self.cached or {'status':'shadow_warming_up','applied_to_counts':False,
            'model_sha256':self.sha256,'scored_at_source_s':None,'scores':{},'selected_track_ids':[]}
        return {**value,'history_resets':self.history_resets,'error':self.error,
                'shadow_input_drops':self.input_drops,'process_isolated':True}

    def consume(self,row):
        t=row['time_s'];epoch=row['epoch']
        if self.last_time is not None and t<=self.last_time:raise ValueError('Shadow source time must increase')
        if (row.get('reset_reasons') or (self.epoch is not None and epoch!=self.epoch)
            or (self.last_time is not None and t-self.last_time>self.max_gap_s)):
            self.generation+=1;self.history_resets+=1;self.cached=None
        self.last_time=t;self.epoch=epoch
        observed={k:row[k] for k in ('time_s','epoch','reset_reasons','tracked_persons')}
        try:self.incoming.put_nowait((self.generation,observed))
        except queue.Full:self.input_drops+=1
        return self.snapshot()

    def close(self):
        if self.closed:return
        self.closed=True
        try:self.incoming.put(None,timeout=.2)
        except queue.Full:pass
        self.worker.join(timeout=3)
        if self.worker.is_alive():
            self.worker.terminate();self.worker.join(timeout=1)
            self.error=self.error or 'worker_shutdown_timeout'
        elif self.worker.exitcode:self.error=self.error or 'worker_exit_'+str(self.worker.exitcode)
        # A failed worker must not leave a blocking queue feeder behind.
        self.incoming.cancel_join_thread();self.incoming.close();self.outgoing.close()

    def summary(self):
        return {'status':'shadow_only','applied_to_counts':False,'model_sha256':self.sha256,
            'refresh_s':self.refresh_s,'history_resets':self.history_resets,'process_isolated':True,
            'shadow_input_drops':self.input_drops,'error':self.error}
