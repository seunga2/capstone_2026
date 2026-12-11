from pathlib import Path
import sys,json,unicodedata
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'busan_restroom_dashboard'))
import core


def test_project_videos_names_and_priority(tmp_path):
    app=tmp_path/'busan_restroom_dashboard';app.mkdir()
    videos=tmp_path/'videos';videos.mkdir()
    for name in ['북쪽_화장실.mp4','신관_화장실.MOV',unicodedata.normalize('NFD','남쪽_화장실.mov')]:
        (videos/name).write_bytes(b'clip')
    (app/'north.mp4').write_bytes(b'old')
    (videos/'북쪽_남쪽.mp4').write_bytes(b'ambiguous')
    (videos/'east.mp4').write_bytes(b'')
    found=core.discover_videos(app)
    assert set(found)==set(core.ROOMS)
    assert all(Path(p).parent==videos for p in found.values())
    assert '신관' in Path(found['east']).name


def test_existing_external_paths_overridden_only_by_local_videos(tmp_path,monkeypatch):
    app=tmp_path/'project'/'busan_restroom_dashboard';app.mkdir(parents=True)
    data=app/'data';data.mkdir()
    videos=app.parent/'videos';videos.mkdir()
    old=tmp_path/'north.mp4';old.write_bytes(b'old')
    selected={r:str(old) for r in core.ROOMS}
    (data/'settings.json').write_text(json.dumps({'videos':selected}))
    monkeypatch.setattr(core,'ROOT',app);monkeypatch.setattr(core,'DATA',data)
    monkeypatch.setattr(core,'discover_model',lambda *args:None)
    north=videos/'북쪽.mp4';north.write_bytes(b'new')
    cfg=core.settings()
    assert cfg['videos']['north']==str(north)
    assert cfg['videos']['east']==str(old) and cfg['videos']['south']==str(old)
    # Old 동쪽 filenames are still understood for the 신관 slot.
    east=videos/'동쪽_화장실.mov';east.write_bytes(b'east')
    assert core.settings()['videos']['east']==str(east)
