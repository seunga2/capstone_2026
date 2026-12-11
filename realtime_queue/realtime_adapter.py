"""Minimal realtime adapter around the existing Detector; no new neural architecture."""
import copy,os,sys,math,threading,time
from dataclasses import dataclass
from pathlib import Path
ROOT=Path(__file__).resolve().parent;REPO=Path(os.environ.get('CCTV_REPO_ROOT',str(ROOT.parent))).expanduser().resolve()
sys.dont_write_bytecode=True
sys.path.insert(0,str(REPO/'cctv-analysis/src'))
os.environ.update(YOLO_AUTOINSTALL='false',YOLO_OFFLINE='true',YOLO_CONFIG_DIR=str(ROOT/'cache/yolo'),MPLCONFIGDIR=str(ROOT/'cache/mpl'),CCTV_CACHE_DIR=str(ROOT/'cache'))

@dataclass(frozen=True)
class FramePacket:
 index:int
 time_s:float
 frame:object
 due_ns:int
 arrival_ns:int
 media_time_s:float|None=None
 loop_index:int=0
 media_frame_index:int|None=None

class LatestFrameBuffer:
 """A single pending frame prevents an unbounded live-input backlog."""
 def __init__(self):
  self.condition=threading.Condition();self.pending=None;self.closed=False;self.replaced=0;self.submitted=0;self.error=None
 def put(self,packet,until_free=None):
  """until_free (a stop check) makes a prerecorded source wait for the model
  instead of replacing frames, so slow CPU runs keep every frame."""
  with self.condition:
   while until_free is not None and self.pending is not None and not self.closed and not until_free():self.condition.wait(.1)
   if self.closed:raise RuntimeError('buffer closed')
   if self.pending is not None:self.replaced+=1
   self.pending=packet;self.submitted+=1;self.condition.notify()
 def take(self,timeout=1):
  with self.condition:
   if not self.condition.wait_for(lambda:self.pending is not None or self.closed,timeout):raise TimeoutError('no frame available')
   if self.pending is not None:
    result=self.pending;self.pending=None;self.condition.notify_all();return result
   if self.error is not None:raise self.error
   return None
 def close(self,error=None):
  with self.condition:self.closed=True;self.error=error;self.condition.notify_all()

class RealtimeDetector:
 """Return the same cctv.core.Observation objects plus explicit continuity metadata."""
 def __init__(self,config,fps,detector_factory=None):
  if detector_factory is None:
   from cctv.detector import Detector
   detector_factory=Detector
  self.config=copy.deepcopy(config)
  self.detector=detector_factory(self.config,fps)
  self.size=tuple(self.config['reference_size'])
  self.last_index=None;self.last_time=None;self.epoch=0;self.last_loop=None
 def warmup(self,reference_frame=None):
  self.detector.warmup(*self.size)
  if reference_frame is not None:
   if tuple(reference_frame.shape[:2][::-1])!=self.size:raise ValueError('reference size mismatch')
   # Prime actual person/NMS/metadata paths, then erase all preparation IDs.
   self.detector.observe(reference_frame)
   self.detector.tracker.reset()
 def process(self,packet):
  if type(packet.index) is not int or packet.index<1 or not math.isfinite(packet.time_s):raise ValueError('invalid frame index/time')
  if self.last_index is not None and (packet.index<=self.last_index or packet.time_s<=self.last_time):raise ValueError('out-of-order source frame')
  if tuple(packet.frame.shape[:2][::-1])!=self.size or len(packet.frame.shape)!=3 or packet.frame.shape[2]!=3:raise ValueError('camera size changed; reconfigure ROI and distance lines')
  reasons=[]
  # Skipped frames alone are not a discontinuity: a short time step keeps the
  # tracker and queue history; only a gap beyond max_observation_gap_s resets.
  skipped=0 if self.last_index is None else max(0,packet.index-self.last_index-1)
  if self.last_time is not None and packet.time_s-self.last_time>self.config['rules']['max_observation_gap_s']:reasons.append('source_time_gap')
  if self.last_loop is not None and packet.loop_index!=self.last_loop:reasons.append('demonstration_loop_restart')
  if (packet.media_frame_index or packet.index) in self.config.get('discontinuity_frames',[]):reasons.append('declared_source_discontinuity')
  if reasons:self.detector.tracker.reset();self.epoch+=1
  # A black/flat frame (signal dropout) shows nobody. The tracker is not stepped,
  # so people keep their IDs when the picture returns; downstream holds its result.
  blank=False
  if not reasons and hasattr(packet.frame,'mean'):
   sample=packet.frame[::8,::8];blank=float(sample.mean())<12 and float(sample.std())<12
  observations=[] if blank else self.detector.observe(packet.frame)
  self.last_index,self.last_time=packet.index,packet.time_s;self.last_loop=packet.loop_index
  # Never fabricate observations to fill an ID gap. Counter must not cross it.
  return dict(observations=observations,raw_detections=[] if blank else self.detector.raw_detections,epoch=self.epoch,
              counter_reset_required=bool(reasons),reset_reasons=reasons,source_blank=blank,skipped_frames=skipped,
              source_frame_index=packet.index,source_time_s=packet.time_s)
 def metadata(self):return self.detector.metadata()

class LegacyCounterBridge:
 """Optional bridge: retain all existing rules while propagating missing-source uncertainty."""
 def __init__(self,counter):self.counter=counter;self.continuity_lost=False
 def update(self,result):
  if result['counter_reset_required']:
   self.counter.tracks.clear();self.counter.distance_candidates.history.clear();self.continuity_lost=True
  snapshot,events,details=self.counter.update(result['source_time_s'],result['source_frame_index'],result['observations'])
  if self.continuity_lost:
   for key in ('inside_estimate','internal_waiting_estimate','current_waiting_estimate','total_queue_estimate','available_stalls_estimate','expected_wait_s'):snapshot[key]=None
   snapshot['measurement_status']+=';source_continuity_lost'
  snapshot['realtime_continuity']=dict(complete=not self.continuity_lost,epoch=result['epoch'],reset_reasons=result['reset_reasons'])
  return snapshot,events,details

