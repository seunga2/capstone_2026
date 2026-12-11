"""Headless model entry point for local video and RTSP/HTTP(S) CCTV input.

Manual camera JSON is optional. Absent calibration yields explicit unknown
counts/metres/wait; detections are never presented as queue occupancy.
"""
import argparse,base64,copy,hashlib,itertools,json,math,os,threading,time,uuid
from datetime import datetime,timedelta
from pathlib import Path
from realtime_adapter import ROOT,REPO,RealtimeDetector,FramePacket,LatestFrameBuffer
from legacy_engine import LegacyAnalysisEngine
from source_input import (SourceClock, configure_resolution, configure_source,
                          resolve_source, validate_camera)
from calibration_bridge import normalize_web_calibration, LineCrossingEngine, queue_analysis_ready
from minute_history_csv import MinuteHistoryCsv, validate_csv_options
from runtime_calibration import RuntimeCalibration
from learned_queue_adapter import ProcessLearnedQueueShadow

SOURCE_HASH='4b0835f7e8eefffb43548974b9e641b0c378757dd83f5a1b60fdbfa214049872'
MODEL_HASH='0ebbc80d4a7680d14987a577cd21342b65ecfd94632bd9a8da63ae6417644ee1'
def read_json(path):return json.loads(Path(path).read_text(encoding='utf-8-sig'))
def digest(path):
 with Path(path).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def prepare_config(camera_path=None,source_key=SOURCE_HASH,live=False,use_source_profile=False,allow_incomplete=False,detector_id=None):
 c=read_json(ROOT/'candidate_model_config.json');engine=None
 catalog=read_json(ROOT/'model_catalog.json');chosen=detector_id or catalog['default']
 if chosen not in catalog['models']:raise ValueError('Unknown approved detector')
 spec=catalog['models'][chosen]
 c['detector_id']=chosen;c['model_sha256']=spec['sha256']
 path=str(ROOT/spec['path'])
 c['model']=str(Path(path if detector_id else os.environ.get('CCTV_MODEL_PATH',path)).expanduser().resolve())
 c['cache_dir']=str(ROOT/'cache')
 configure_source(c,source_key,SOURCE_HASH)
 c['model_policy']='experimental_source_profile' if use_source_profile else 'shared'
 profile=c.get('source_model_profiles',{}).get(source_key) if use_source_profile else None
 if profile is not None:
  size=profile.get('imgsz')
  if type(size) is not int or size<32 or size%32:raise ValueError('Source model profile imgsz must be a positive multiple of 32')
  c['imgsz']=size;c['applied_model_profile_source']=source_key
  box_source=profile.get('observation_box_source','kalman')
  if box_source not in ('kalman','matched_detection'):raise ValueError('Unsupported source observation_box_source')
  c['observation_box_source']=box_source
 if camera_path:
  manual=read_json(camera_path)
  validate_camera(manual,source_key,live)
  export=validate_csv_options(manual.get('csv_export',{'enabled':False}))
  if export is not None:c['csv_export']=export
  if manual.get('coordinate_space')=='source_pixels':
   c.update(normalize_web_calibration(manual,allow_incomplete=allow_incomplete))
   c['analysis_mode']='finite_line_crossing';c['configured']=False
   return c,LineCrossingEngine(c) if queue_analysis_ready(c) else None
  allowed=('configured','reference_size','boundary','entry_direction','outside_zone','inside_zone','waiting_zone','transit_zone','excluded_zones','initial_inside','available_stalls','average_stall_use_s','record_interval_s')
  c.update({k:copy.deepcopy(manual[k]) for k in allowed if k in manual})
  engine=LegacyAnalysisEngine(c,manual.get('distance_setting'),source_key)
 return c,engine
def seek_frames(container,stream,first,start_s,fps):
 """Frames after the first, starting at the keyframe before start_s.

 A line-setup preview mid-video must not decode everything before its window.
 Returns None when the container cannot seek; the caller then decodes in order.
 """
 if first.pts is None or stream.time_base is None:return None
 try:container.seek(first.pts+round(start_s/stream.time_base),stream=stream)
 except Exception:return None
 def frames():
  for frame in container.decode(video=0):
   if frame.pts is None or frame.pts<=first.pts:continue
   # Media index (first frame = 1) from PTS, so declared cut frames keep their meaning after the jump.
   yield 1+round(float((frame.pts-first.pts)*frame.time_base)*fps),frame
 return frames()
LINE_KEYS=('boundary','entry_direction','queue_start','5','10','15')
def lines_complete(config):
 lines=(config.get('web_calibration') or {}).get('lines') or {}
 return all(lines.get(key) for key in LINE_KEYS) and bool(config.get('boundary'))
def main():
 p=argparse.ArgumentParser(description=__doc__)
 inputs=p.add_mutually_exclusive_group(required=True)
 inputs.add_argument('--source',help='Local video path or RTSP/HTTP(S) stream URL')
 inputs.add_argument('--source-file',type=Path,help='Private local JSON containing a stream URL; never logged')
 p.add_argument('--camera',type=Path,help='Manual camera JSON bound via video_sha256 (file) or source_key (stream)')
 p.add_argument('--output-dir',type=Path,help='New output directory for this run')
 p.add_argument('--max-seconds',type=float,help='Optional source-duration limit')
 p.add_argument('--start-seconds',type=float,default=0.,help='Skip prerecorded input before this source time (line-setup preview window)')
 p.add_argument('--imgsz',type=int,help='Common detector image size, positive multiple of 32; recorded in the model signature')
 p.add_argument('--detector',choices=('yolo11n','yolo11s'),help='Explicit approved shared detector candidate; no camera-specific selection')
 p.add_argument('--nms-iou',type=float,help='Common NMS IoU for a bounded shared-model comparison')
 p.add_argument('--learned-queue-model',type=Path,help='Causal learned queue SHADOW scoring only; counts remain governed by the validated engine')
 p.add_argument('--device',choices=('auto','cpu'),default='auto',help='auto: CUDA, else Apple GPU (MPS), else CPU; cpu forces CPU for comparison')
 p.add_argument('--stop-file',type=Path,help='Stop gracefully when this file exists')
 p.add_argument('--runtime-calibration',type=Path,help='Atomic revisioned calibration control for prerecorded realtime demonstration')
 p.add_argument('--demo-loop',action='store_true',help='Repeat prerecorded input with monotonic source time and explicit tracker resets')
 p.add_argument('--csv-dir',type=Path,help='Minute CSV directory; requires capture/ID metadata')
 p.add_argument('--capture-start',help='Capture start ISO timestamp with timezone')
 p.add_argument('--restroom-id',help='CSV restroom ID')
 p.add_argument('--video-id',help='CSV video/session ID')
 p.add_argument('--capture-time-kind',choices=('real','virtual'),help='Whether capture timestamps are real or simulated')
 p.add_argument('--experimental-source-profile',action='store_true',help='Explicit diagnostic opt-in to source-specific tuning; excluded from shared-model evaluation')
 args=p.parse_args()
 if args.max_seconds is not None and (not math.isfinite(args.max_seconds) or args.max_seconds<=0):p.error('--max-seconds must be positive and finite')
 selected=read_json(args.source_file)['url'] if args.source_file else args.source
 source,source_key,live=resolve_source(selected)
 if args.demo_loop and (live or not args.runtime_calibration):p.error('--demo-loop requires a prerecorded runtime-calibration session')
 if not math.isfinite(args.start_seconds) or args.start_seconds<0:p.error('--start-seconds must be non-negative and finite')
 if args.start_seconds and (live or args.demo_loop):p.error('--start-seconds is only for a single pass over a prerecorded file')
 if args.start_seconds and args.max_seconds is not None and args.max_seconds<=args.start_seconds:p.error('--max-seconds must be after --start-seconds')
 c,engine=prepare_config(args.camera,source_key,live,args.experimental_source_profile,bool(args.runtime_calibration),args.detector)
 if args.nms_iou is not None:
  if not math.isfinite(args.nms_iou) or not 0<args.nms_iou<=1:p.error('--nms-iou must be >0 and <=1')
  c['iou']=args.nms_iou
 if args.imgsz is not None:
  if args.imgsz<32 or args.imgsz%32:p.error('--imgsz must be a positive multiple of 32')
  c['imgsz']=args.imgsz
 spec={key:c.get(key,'kalman' if key=='observation_box_source' else None) for key in ('imgsz','confidence','iou','tracker','rules','observation_box_source')}
 spec['model_sha256']=c['model_sha256']
 spec['operational_engine_sha256']=digest(ROOT/'calibration_bridge.py')
 if args.learned_queue_model:spec['learned_queue_shadow_sha256']=digest(args.learned_queue_model)
 spec['analysis_engine']='RuntimeCalibration' if args.runtime_calibration else (type(engine).__name__ if engine is not None else 'unconfigured')
 if args.runtime_calibration:spec['runtime_calibration_sha256']=digest(ROOT/'runtime_calibration.py')
 c['model_signature']=hashlib.sha256(json.dumps(spec,sort_keys=True,separators=(',',':')).encode()).hexdigest()
 csv_options=copy.deepcopy(c.get('csv_export') or {'enabled':False})
 if args.csv_dir or any(value is not None for value in (args.capture_start,args.restroom_id,args.video_id,args.capture_time_kind)):
  csv_options['enabled']=True
  for key,value in (('capture_start',args.capture_start),('restroom_id',args.restroom_id),('video_id',args.video_id),('capture_time_kind',args.capture_time_kind)):
   if value is not None:csv_options[key]=value
 csv_options=validate_csv_options(csv_options)
 if args.demo_loop and csv_options and csv_options['capture_time_kind']!='virtual':p.error('Looped demonstration CSV must use virtual capture time')
 if csv_options is not None:c['csv_export']=csv_options
 if digest(c['model'])!=c['model_sha256']:raise ValueError('Official weights missing or changed; no download/replacement allowed')
 import av,torch
 c['device']='cpu';cuda_check=None
 if args.device=='cpu':pass
 elif torch.cuda.is_available():
  try:
   x=torch.arange(16,dtype=torch.float32,device='cuda').reshape(4,4);cuda_check=float((x@x.T).sum());torch.cuda.synchronize()
   if cuda_check!=3680:raise RuntimeError('CUDA tensor operation failed')
   c['device']='cuda:0'
  except Exception as e:cuda_check=repr(e)
 elif torch.backends.mps.is_available():
  # Apple GPU; a failed check falls back to CPU like CUDA does.
  try:
   x=torch.arange(16,dtype=torch.float32,device='mps').reshape(4,4);cuda_check=float((x@x.T).sum().cpu())
   if cuda_check!=3680:raise RuntimeError('MPS tensor operation failed')
   c['device']='mps'
  except Exception as e:cuda_check=repr(e)
 folder=args.output_dir or ROOT/('headless_'+datetime.now().strftime('%Y%m%d_%H%M%S')+'_'+uuid.uuid4().hex[:8]);folder.mkdir(parents=True,exist_ok=False)
 prepared=time.perf_counter();csv_recorder=None;csv_pending=False;csv_t0=0.
 container=av.open(source,timeout=(10.,10.)) if live else av.open(source)
 try:
  if not container.streams.video:raise ValueError('Input contains no video stream')
  stream=container.streams.video[0];fps=float(stream.average_rate) if stream.average_rate else 24.
  if not math.isfinite(fps) or fps<=0:fps=24.
  decoder=enumerate(container.decode(video=0),1)
  try:first_i,first=next(decoder)
  except StopIteration:raise ValueError('Input contains no decodable frames') from None
  first_image=first.to_ndarray(format='bgr24')
  pending_live=live and args.runtime_calibration and not c.get('web_calibration',{}).get('lines')
  configure_resolution(c,first_image,not pending_live and (engine is not None or bool(args.runtime_calibration)))
  # The template contains the historical clip path; save only the chosen identity.
  c['video']=source_key if live else source;c['source_key']=source_key;c['source_type']='stream' if live else 'file'
  if live:c.pop('discontinuity_frames',None)
  (folder/'resolved_config.json').write_text(json.dumps(c,ensure_ascii=False,indent=2),encoding='utf-8')
  detector=RealtimeDetector(c,fps);detector.warmup(first_image)
  runtime=RuntimeCalibration(c,engine,source_key,args.runtime_calibration) if args.runtime_calibration else None
  learned_shadow=ProcessLearnedQueueShadow(args.learned_queue_model,max_gap_s=c['rules']['max_observation_gap_s']) if args.learned_queue_model else None
  # Analysis (and its CSV) starts only once every reference line is set; with
  # runtime calibration the CSV is created when the lines are first complete.
  if csv_options and runtime and not lines_complete(c):csv_pending=True
  elif csv_options:csv_recorder=MinuteHistoryCsv(args.csv_dir or folder/'csv',csv_options,c)
 except BaseException:
  container.close();raise
 buffer=LatestFrameBuffer();stop=threading.Event();epoch=time.perf_counter_ns();n=0;stage=0.;infer=0.;max_lag=0.;resets=[];last_source_time=None;last_preview=-math.inf
 def produce():
  nonlocal container
  error=None
  try:
   cycle=0;offset=0.;index=0;limit=False
   frames=itertools.chain([(first_i,first)],decoder)
   if args.start_seconds:
    seeked=seek_frames(container,stream,first,args.start_seconds,fps)
    if seeked is not None:frames=itertools.chain([(first_i,first)],seeked)
   while True:
    clock=SourceClock(live,fps);last_t=None
    for i,frame in frames:
     if stop.is_set() or (args.stop_file and args.stop_file.exists()):break
     now=time.perf_counter_ns()
     pts=float(frame.pts*frame.time_base) if frame.pts is not None and frame.time_base is not None else None
     media_t=clock.timestamp(i,pts,(now-epoch)/1e9);t=offset+media_t
     if args.max_seconds is not None and t>=args.max_seconds:limit=True;break
     # Frames before the preview window are decoded only to advance; pacing starts at the window.
     if t<args.start_seconds:continue
     image=first_image if cycle==0 and i==first_i else frame.to_ndarray(format='bgr24');due=now if live else epoch+round((t-args.start_seconds)*1e9)
     if not live:
      while time.perf_counter_ns()<due and not stop.is_set() and not (args.stop_file and args.stop_file.exists()):
       stop.wait(min(.1,max(0,(due-time.perf_counter_ns())/1e9)))
     if stop.is_set() or (args.stop_file and args.stop_file.exists()):break
     index+=1;last_t=t
     buffer.put(FramePacket(index,t,image,due,time.perf_counter_ns(),media_t,cycle,i),None if live else (lambda:stop.is_set() or bool(args.stop_file and args.stop_file.exists())))
    if live and not limit and not stop.is_set() and not (args.stop_file and args.stop_file.exists()):raise ConnectionError('CCTV stream ended; reconnect required')
    if not args.demo_loop or limit or stop.is_set() or (args.stop_file and args.stop_file.exists()):break
    if last_t is None:raise ValueError('Repeated input produced no frames')
    offset=last_t+1/fps;cycle+=1;container.close();container=av.open(source)
    frames=enumerate(container.decode(video=0),1)
  except BaseException as e:error=e
  finally:container.close();buffer.close(error)
 preparation=time.perf_counter()-prepared;epoch=time.perf_counter_ns();worker=threading.Thread(target=produce,daemon=True);worker.start();processing_error=None
 try:
  with (folder/'frames.jsonl').open('x',encoding='utf-8',buffering=1) as output:
   while True:
    # A file's first frame may follow a long in-order skip to the preview window; the producer always closes the buffer.
    packet=buffer.take(12 if live else (2 if n else None))
    if packet is None:break
    start=time.perf_counter();result=detector.process(packet);stage+=time.perf_counter()-start;n+=1
    infer+=detector.detector.model.predictor.results[0].speed['inference']/1000
    if result['counter_reset_required']:resets.append(packet.index)
    analysis=runtime.consume(result) if runtime else (engine.consume(result) if engine else dict(status='camera_configuration_required',entries=None,exits=None,inside_estimate=None,queue_people=None,reached_m=None,expected_wait_s=None,reason='Manual entry line, ROIs and distance reference lines are not configured'))
    if runtime:c=runtime.config;engine=runtime.engine
    lag=(time.perf_counter_ns()-packet.due_ns)/1e6;max_lag=max(max_lag,lag)
    row=dict(frame=packet.index,time_s=packet.time_s,epoch=result['epoch'],reset_reasons=result['reset_reasons'],tracked_persons=[dict(id=o.track_id,xyxy=o.box,confidence=o.confidence) for o in result['observations']],analysis=analysis,source_lag_ms=lag,model_policy=c['model_policy'],model_signature=c['model_signature'])
    row['media_time_s']=packet.media_time_s if packet.media_time_s is not None else packet.time_s;row['loop_index']=packet.loop_index
    if runtime:row['calibration_revision']=runtime.revision
    if result.get('source_blank'):row['source_blank']=True
    if learned_shadow:row['learned_queue_shadow']=learned_shadow.consume(row)
    output.write(json.dumps(row,ensure_ascii=False)+'\n')
    if live and packet.time_s-last_preview>=.2:
     import cv2
     ok,jpeg=cv2.imencode('.jpg',packet.frame,[cv2.IMWRITE_JPEG_QUALITY,80])
     if not ok:raise RuntimeError('Preview encoding failed')
     preview={'row':row,'reference_size':c['reference_size'],'jpeg_base64':base64.b64encode(jpeg).decode('ascii')}
     stage_path=folder/'preview.partial'
     stage_path.write_text(json.dumps(preview,ensure_ascii=False),encoding='utf-8');stage_path.replace(folder/'preview.json');last_preview=packet.time_s
    if csv_pending and lines_complete(c):
     options=dict(csv_options);start=datetime.fromisoformat(options['capture_start'])
     options['capture_start']=(start+timedelta(seconds=packet.time_s)).isoformat()
     csv_recorder=MinuteHistoryCsv(args.csv_dir or folder/'csv',options,c);csv_t0=packet.time_s;csv_pending=False
    if csv_recorder:csv_recorder.observe({**row,'time_s':row['time_s']-csv_t0})
    last_source_time=packet.time_s
 except Exception as error:
  if not live:raise
  processing_error=type(error).__name__
 finally:
  stop.set();worker.join(12 if live else 5)
  if learned_shadow:learned_shadow.close()
  if csv_recorder and last_source_time is not None:
   end=last_source_time+1/fps
   if processing_error:
    csv_recorder.tags.add('영상연결끊김');end=max(end,(time.perf_counter_ns()-epoch)/1e9)
   csv_recorder.finish(end-csv_t0)
 elapsed=(time.perf_counter_ns()-epoch)/1e9
 summary=dict(scope='Live stream' if live else 'Paced local file',frames_produced=buffer.submitted,frames_processed=n,frames_replaced=buffer.replaced,preparation_s=preparation,elapsed_s=elapsed,overall_paced_fps=n/elapsed if elapsed else 0,adapter_compute_fps=n/stage if stage else 0,inference_only_fps=n/infer if infer else 0,max_lag_ms=max_lag,reset_frames=resets,device=c['device'],cuda_tensor_check=cuda_check,actual_backend=detector.detector.runtime_info,manual_camera_configured=engine is not None,source_key=source_key,source_sha256=None if live else source_key,model_sha256=c['model_sha256'])
 summary['detector_id']=c['detector_id'];summary['nms_iou']=c['iou']
 summary['stop_requested']=bool(args.stop_file and args.stop_file.exists());summary['max_source_seconds']=args.max_seconds
 summary['imgsz']=c['imgsz'];summary['observation_box_source']=c.get('observation_box_source','kalman');summary['applied_model_profile_source']=c.get('applied_model_profile_source')
 summary['csv_export']=csv_recorder.summary() if csv_recorder else None
 summary['model_policy']=c['model_policy'];summary['model_signature']=c['model_signature']
 if live:summary['source_failure']=processing_error
 if learned_shadow:summary['learned_queue_shadow']=learned_shadow.summary()
 if runtime:summary['calibration_revision']=runtime.revision;summary['demonstration_mode']='live_stream' if live else 'prerecorded_realtime';summary['calibration_error']=runtime.error
 (folder/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
 print(json.dumps(dict(output_folder=str(folder),**summary),ensure_ascii=False,indent=2))
 if processing_error:raise SystemExit('CCTV stream interrupted; partial results saved. Reconnect required.')
if __name__=='__main__':
 try:main()
 except Exception:
  if '--source-file' in os.sys.argv:raise SystemExit('CCTV input or processing failed; verify address, credentials, format and network.') from None
  raise
