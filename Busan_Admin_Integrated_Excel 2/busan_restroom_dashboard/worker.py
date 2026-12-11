"""Sequential service consumer; runs outside the Streamlit process, spawn-safe."""
import json, sys, time, traceback
from core import get_run, update_run, store_batch, DATA, ROOMS, TERMINAL, demo_profile
from analysis_runtime import runtime_info, validate_selection, start_room

def run(rid):
    request=json.loads(get_run(rid)['request'])
    try:
        runtime_info()
        validate_selection(request)
        from cctv import AnalysisService
        profile_path=DATA/rid/'cctv_profile.json'
        profile_path.parent.mkdir(parents=True,exist_ok=True)
        profile_path.write_text(json.dumps(demo_profile(request),ensure_ascii=False),encoding='utf-8')
        with AnalysisService() as service:
            for room in ROOMS:
                if get_run(rid).get('stop'):
                    update_run(rid, status='stopped');return
                job=start_room(service,request,room,owner=rid,video_path=request['videos'][room],
                    # Service adds job_<id>/analysis/<run>/shared/<CSV>; keep below MAX_PATH.
                    output_dir=str(DATA.parent.parent/'analysis_runs'/rid),profile=str(profile_path),
                    end=request['end'] or None,save_video=request['save_video'])
                cursor=0;stop_sent=False
                while True:
                    batch=job.read_records(cursor,limit=1000)
                    status=job.status()
                    stop=store_batch(rid,room,batch.records,status)
                    cursor=batch.next_cursor
                    if stop and not stop_sent:job.stop(wait=False);stop_sent=True
                    if batch.incomplete_tail and batch.done:raise RuntimeError('분석 기록 끝부분이 불완전합니다. 원본 CSV와 로그를 확인하세요.')
                    if batch.done:
                        if status.get('worker_alive'):
                            time.sleep(.1);continue
                        if status['status']!='completed':
                            update_run(rid, status='stopped' if stop else 'failed', error=status.get('error') or status['status'])
                            return
                        break
                    time.sleep(.25)
            update_run(rid, status='completed', heartbeat=time.time())
    except BaseException as e:
        traceback.print_exc()
        update_run(rid, status='failed', error=f'{type(e).__name__}: {e}', heartbeat=time.time())
        return 1
    return 0

if __name__=='__main__':
    import multiprocessing
    multiprocessing.freeze_support()
    raise SystemExit(run(sys.argv[1]))
