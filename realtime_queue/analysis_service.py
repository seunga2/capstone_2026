"""Bounded local model jobs; sources are explicitly registered by file hash."""
import copy
import json
import math
import os
import subprocess
import sys
import threading
import uuid
import hashlib
import time
from pathlib import Path
from urllib.parse import urlsplit,unquote

from calibration_bridge import normalize_web_calibration
from minute_history_csv import validate_csv_options
from source_input import resolve_source

BASE=Path(__file__).resolve().parent
MODEL_ENTRY=BASE/'run_model.py'
MODEL_PYTHON=Path(os.environ.get('CCTV_MODEL_PYTHON',sys.executable))
REGISTRY=Path(os.environ.get('CCTV_SOURCE_REGISTRY',str(BASE/'source_registry.local.json')))
SOURCES={key:Path(value).expanduser().resolve() for key,value in
         (json.loads(REGISTRY.read_text(encoding='utf-8-sig')) if REGISTRY.is_file() else {}).items()}



class SourceDirectionHistory:
    """Source-time traces independent of HTTP polling; bounded to five seconds."""
    def __init__(self):
        self.offset=0;self.time=None;self.epoch=None;self.tracks={}

    def observe(self,row):
        t=row.get('time_s');epoch=row.get('epoch')
        if type(t) not in (int,float) or not math.isfinite(t) or type(epoch) is not int:return
        if t==self.time and epoch==self.epoch:return
        if self.time is not None and (epoch!=self.epoch or t<=self.time or t-self.time>1.25):self.tracks.clear()
        if row.get('reset_reasons'):self.tracks.clear()
        self.time=t;self.epoch=epoch
        for person in row.get('tracked_persons',[]):
            box=person.get('xyxy',[]);confidence=person.get('confidence');identity=person.get('id')
            if (type(identity) is not int or len(box)!=4 or
                    any(type(v) not in (int,float) or not math.isfinite(v) for v in box) or
                    box[2]<=box[0] or box[3]<=box[1] or type(confidence) not in (int,float) or
                    not math.isfinite(confidence) or confidence<.1):continue
            sample={'t':t,'p':[(box[0]+box[2])/2,box[3]],'h':box[3]-box[1]}
            trace=self.tracks.setdefault(identity,[])
            # Deterministic source-time buckets, never browser-time samples.
            if trace and math.floor(trace[-1]['t']*10+1e-9)==math.floor(t*10+1e-9):trace[-1]=sample
            else:trace.append(sample)
            self.tracks[identity]=[s for s in trace if t-s['t']<=5]
        self.tracks={identity:trace for identity,trace in self.tracks.items() if t-trace[-1]['t']<=.75}

    def read(self,path):
        try:
            with Path(path).open('rb') as handle:
                handle.seek(0,2);size=handle.tell()
                if size<self.offset:self.offset=0;self.time=None;self.epoch=None;self.tracks.clear()
                # Long disconnections skip old data, not an unbounded backlog.
                if size-self.offset>8*1024*1024:
                    handle.seek(size-8*1024*1024);handle.readline();self.offset=handle.tell()
                    self.time=None;self.epoch=None;self.tracks.clear()
                handle.seek(self.offset);data=handle.read(size-self.offset)
                complete=data.rfind(b'\n')+1
                for raw in data[:complete].splitlines():
                    try:self.observe(json.loads(raw))
                    except (ValueError,UnicodeDecodeError):self.time=None;self.epoch=None;self.tracks.clear()
                self.offset+=complete
        except FileNotFoundError:pass
        return {'time_s':self.time,'epoch':self.epoch,'sampling':'source_time_10hz',
                'tracks':[{'id':identity,'samples':copy.deepcopy(trace)} for identity,trace in self.tracks.items()]}


# Uploads are streamed to disk in 1MB chunks and the page hashes them in chunks,
# so the cap only bounds disk use; the page reads it from /api/limits.
MAX_UPLOAD_BYTES=2*1024**3
# Containers the model decoder (PyAV/FFmpeg) reads; phone and screen recordings are often MOV.
UPLOAD_EXTENSIONS=('.mp4','.mov','.m4v','.webm')
def upload_limit_label():
    return f'{MAX_UPLOAD_BYTES/1024**3:g}GB' if MAX_UPLOAD_BYTES>=1024**3 else f'{MAX_UPLOAD_BYTES/1024**2:g}MB'

class AnalysisService:
    def __init__(self,root=None):
        self.root=Path(root) if root else BASE/'analysis_jobs'
        self.lock=threading.RLock();self.jobs={}

    def source_registered(self,key):
        with self.lock:return key in SOURCES and SOURCES[key].is_file()

    def upload_source(self,reader,length,key,name):
        if type(length) is not int or not 0<length<=MAX_UPLOAD_BYTES:raise ValueError('Video must be 1 byte to '+upload_limit_label())
        if not isinstance(key,str) or len(key)!=64 or any(c not in '0123456789abcdef' for c in key):raise ValueError('Video SHA-256 required')
        extension=Path(name).suffix.lower()
        if extension not in UPLOAD_EXTENSIONS:raise ValueError('Use '+', '.join(e[1:].upper() for e in UPLOAD_EXTENSIONS))
        folder=BASE/'uploads';folder.mkdir(exist_ok=True)
        temporary=folder/(uuid.uuid4().hex+'.partial');digest=hashlib.sha256();remaining=length
        try:
            with temporary.open('xb') as handle:
                while remaining:
                    chunk=reader.read(min(1024*1024,remaining))
                    if not chunk:raise ValueError('Video upload ended early')
                    handle.write(chunk);digest.update(chunk);remaining-=len(chunk)
            if digest.hexdigest()!=key:raise ValueError('Video checksum differs')
            target=folder/(key+extension)
            with self.lock:
                if target.exists():temporary.unlink()
                else:temporary.replace(target)
                SOURCES[key]=target.resolve()
                sources=json.loads(REGISTRY.read_text(encoding='utf-8-sig')) if REGISTRY.exists() else {}
                sources[key]=str(target.resolve());stage=REGISTRY.with_suffix('.json.partial')
                stage.write_text(json.dumps(sources,ensure_ascii=False,indent=2),encoding='utf-8');stage.replace(REGISTRY)
            return {'registered':True,'source_sha256':key}
        finally:
            if temporary.exists():temporary.unlink()

    def start_stream(self,url,calibration,max_seconds=None):
        if not isinstance(url,str) or len(url)>4096 or not url.lower().startswith(('rtsp://','rtsps://','http://','https://')):
            raise ValueError('RTSP/RTSPS/HTTP(S) video address required')
        if any(c.isspace() for c in url):raise ValueError('Video address must not contain whitespace')
        _,key,live=resolve_source(url)
        if not live or not isinstance(calibration,dict):raise ValueError('Invalid stream settings')
        draft=copy.deepcopy(calibration)
        draft.pop('video_sha256',None)
        draft.update(source_key=key,source_name='CCTV',reference_size=[1,1],lines={})
        if draft.get('distance_setting'):draft['distance_setting']['auto_generated_lines']=[]
        result=self.start(draft,max_seconds,True,False,stream_url=url)
        return {**result,'source_key':key}

    def start(self,calibration,max_seconds=None,demonstration=False,loop=False,stream_url=None,start_seconds=None):
        if type(demonstration) is not bool or type(loop) is not bool or (loop and not demonstration):raise ValueError('Invalid demonstration mode')
        if not isinstance(calibration,dict):raise ValueError('calibration must be a JSON object')
        calibration=copy.deepcopy(calibration)
        live=stream_url is not None
        key=calibration.get('source_key' if live else 'video_sha256')
        source=stream_url if live else (SOURCES.get(key) if isinstance(key,str) else None)
        if source is None:raise ValueError('Video is not registered for local analysis')
        normalize_web_calibration(calibration,allow_incomplete=demonstration)
        export=validate_csv_options(calibration.get('csv_export',{'enabled':False}))
        if loop and export and export['capture_time_kind']!='virtual':raise ValueError('Looped demonstration CSV requires virtual capture time')
        # No length cap: a job runs until the video ends or the user stops it.
        if max_seconds is not None and (type(max_seconds) not in (int,float) or not math.isfinite(max_seconds) or max_seconds<=0):
            raise ValueError('max_seconds must be a positive number or omitted')
        # A line-setup preview may track a short window that starts mid-video; it never counts or writes CSV.
        if start_seconds is not None:
            if type(start_seconds) not in (int,float) or not math.isfinite(start_seconds) or start_seconds<0:raise ValueError('start_seconds must be a non-negative number')
            if live or loop or not demonstration:raise ValueError('start_seconds is only for a prerecorded demonstration without repeat')
            if export:raise ValueError('A preview starting mid-video cannot write CSV')
            if max_seconds is not None and max_seconds<=start_seconds:raise ValueError('max_seconds must be after start_seconds')
        for path in ((MODEL_ENTRY,MODEL_PYTHON) if live else (source,MODEL_ENTRY,MODEL_PYTHON)):
            if not path.is_file():raise ValueError('Required local model/input file is missing: '+str(path))
        with self.lock:
            if any(j['status'] in ('starting','running','stopping') for j in self.jobs.values()):
                raise RuntimeError('A model job is already running')
            if len(self.jobs)>=20:raise RuntimeError('Session job limit reached; restart the service')
            identity=uuid.uuid4().hex
            folder=self.root/identity;folder.mkdir(parents=True,exist_ok=False)
            camera=folder/'camera.json'
            camera.write_text(json.dumps(calibration,ensure_ascii=False,indent=2),encoding='utf-8')
            job={'id':identity,'status':'starting','folder':folder,'process':None,'summary':None,
                 'error':None,'stop_requested':False,'source_name':'CCTV' if live else calibration.get('source_name',source.name),
                 'source_type':'stream' if live else 'file',
                 'demonstration':demonstration,'calibration':calibration,'requested_revision':0}
            self.jobs[identity]=job
            command=[str(MODEL_PYTHON),'-B',str(MODEL_ENTRY),
                     '--camera',str(camera),'--output-dir',str(folder/'model'),
                     '--stop-file',str(folder/'stop.request')]
            if max_seconds is not None:command.extend(['--max-seconds',str(max_seconds)])
            if start_seconds:command.extend(['--start-seconds',str(start_seconds)])
            if live:
                private=folder/'stream.private.json'
                private.write_text(json.dumps({'url':stream_url}),encoding='utf-8')
                command.extend(['--source-file',str(private)])
            else:command.extend(['--source',str(source)])
            if demonstration:
                control=folder/'calibration.control.json'
                control.write_text(json.dumps({'revision':0,'calibration':calibration},ensure_ascii=False),encoding='utf-8')
                command.extend(['--runtime-calibration',str(control)])
                if loop:command.append('--demo-loop')
            worker=threading.Thread(target=self._run,args=(identity,command),daemon=True)
            job['worker']=worker;worker.start()
            return {'id':identity,'status':job['status'],'source_name':'CCTV' if live else source.name}

    def update_calibration(self,identity,calibration,expected_revision):
        if not isinstance(calibration,dict):raise ValueError('Calibration must be an object')
        calibration=copy.deepcopy(calibration)
        normalize_web_calibration(calibration,allow_incomplete=True)
        with self.lock:
            job=self.jobs[identity]
            if not job['demonstration'] or job['status'] not in ('starting','running'):raise RuntimeError('A running demonstration is required')
            if type(expected_revision) is not int or expected_revision!=job['requested_revision']:raise RuntimeError('Calibration revision changed; refresh state')
            previous=job['calibration']
            if any(calibration.get(key)!=previous.get(key) for key in ('video_sha256','source_key','reference_size','csv_export','initial_inside')):
                raise ValueError('Source, dimensions, initial count and CSV session metadata cannot change during a session')
            revision=job['requested_revision']+1
            payload={'revision':revision,'calibration':calibration}
            history=job['folder']/'calibration_updates';history.mkdir(exist_ok=True)
            data=json.dumps(payload,ensure_ascii=False,indent=2)
            (history/f'{revision:06d}.json').write_text(data,encoding='utf-8')
            stage=job['folder']/'calibration.control.partial'
            stage.write_text(data,encoding='utf-8');stage.replace(job['folder']/'calibration.control.json')
            job['calibration']=calibration;job['requested_revision']=revision
            return {'id':identity,'requested_revision':revision,'status':'awaiting_next_frame'}

    def _run(self,identity,command):
        with self.lock:job=self.jobs[identity]
        try:
            with (job['folder']/'model.log').open('w',encoding='utf-8') as log:
                process=subprocess.Popen(command,stdout=log,stderr=subprocess.STDOUT,
                                         creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                with self.lock:
                    job['process']=process
                    job['status']='stopping' if job['stop_requested'] else 'running'
                code=process.wait()
            with self.lock:
                summary=job['folder']/'model/summary.json'
                if summary.is_file():job['summary']=json.loads(summary.read_text(encoding='utf-8'))
                if code==0 and job['summary'] is not None and not job['summary'].get('source_failure'):
                    job['status']='stopped' if job['stop_requested'] else 'completed'
                else:
                    job['status']='failed'
                    with (job['folder']/'model.log').open('rb') as log:
                        log.seek(0,2);size=log.tell();log.seek(max(0,size-4000))
                        job['error']=log.read().decode('utf-8',errors='replace') if job.get('source_type')!='stream' else 'CCTV 연결 또는 처리 실패. 주소·인증·영상 형식·네트워크를 확인하고 다시 연결하세요.'
        except Exception as error:
            with self.lock:job['status']='failed';job['error']=str(error)
        finally:
            private=job['folder']/'stream.private.json'
            if private.exists():
                # The private connection URL is never retained in process logs.
                address=json.loads(private.read_text(encoding='utf-8'))['url']
                log_path=job['folder']/'model.log'
                if log_path.exists():
                    data=log_path.read_text(encoding='utf-8',errors='replace').replace(address,'[CCTV]')
                    secret=urlsplit(address).password
                    if secret:
                        for value in {secret,unquote(secret)}:data=data.replace(value,'[REDACTED]')
                    log_path.write_text(data,encoding='utf-8')
                private.unlink()

    def snapshot(self,identity):
        with self.lock:
            job=self.jobs[identity]
            result={key:copy.deepcopy(job[key]) for key in ('id','status','source_name','summary','error','stop_requested')}
            result['demonstration']=job.get('demonstration',False);result['requested_calibration_revision']=job.get('requested_revision',0)
            result['source_type']=job.get('source_type','file')
            frames=job['folder']/'model/frames.jsonl'
        latest=None
        try:
            with frames.open('rb') as handle:
                handle.seek(0,2);size=handle.tell();handle.seek(max(0,size-262144))
                rows=handle.read().splitlines()
            for row in reversed(rows):
                try:latest=json.loads(row);break
                except (ValueError,UnicodeDecodeError):continue
        except FileNotFoundError:pass
        result['latest']=latest
        if result['source_type']=='stream':
            try:
                preview_path=job['folder']/'model/preview.json'
                preview=json.loads(preview_path.read_text(encoding='utf-8'))
                result['preview']=preview;result['latest']=preview['row']
                result['preview_age_s']=max(0,time.time()-preview_path.stat().st_mtime)
                result['source_health']='stale' if result['preview_age_s']>3 else 'connected'
                with self.lock:
                    if job['requested_revision']==0:job['calibration']['reference_size']=preview['reference_size']
            except (FileNotFoundError,ValueError):pass
        with self.lock:
            history=job.setdefault('direction_history_state',SourceDirectionHistory())
            result['direction_history']=history.read(frames)
        result['csv_files']=[{'name':p.name,'bytes':p.stat().st_size,'rows':max(0,p.read_bytes().count(b'\n')-1)}
                             for p in sorted((job['folder']/'model/csv').glob('*.csv'))]
        result['accuracy_validated']=False
        result['model_policy']='shared'
        return result

    def csv_file(self,identity,name):
        with self.lock:job=self.jobs[identity]
        if not name or Path(name).name!=name or '/' in name or '\\' in name or not name.endswith('.csv'):
            raise ValueError('Invalid CSV file name')
        path=job['folder']/'model/csv'/name
        if not path.is_file():raise FileNotFoundError(name)
        return path

    def stop(self,identity):
        with self.lock:
            job=self.jobs[identity]
            if job['status'] in ('starting','running','stopping'):
                (job['folder']/'stop.request').touch()
                job['stop_requested']=True;job['status']='stopping'
        return self.snapshot(identity)

    def close(self):
        with self.lock:identities=list(self.jobs)
        for identity in identities:self.stop(identity)
        for identity in identities:self.jobs[identity]['worker'].join(timeout=15)
