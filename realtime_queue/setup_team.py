"""Prepare the bundled team package and start Queue Studio without local paths."""
import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import uuid
import venv
import webbrowser

ROOT=Path(__file__).resolve().parent
REPO=ROOT.parent


def checked(command,**kwargs):
    subprocess.run([str(value) for value in command],check=True,**kwargs)


def verify_assets(root=ROOT):
    manifest=json.loads((root/'team_assets.json').read_text(encoding='utf-8'))
    for asset in manifest['assets']:
        path=(root/asset['path']).resolve()
        if not path.is_relative_to(root.resolve()) or not path.is_file():
            raise ValueError('Bundled asset missing: '+asset['path']+'; download the whole branch ZIP.')
        with path.open('rb') as handle:
            digest=hashlib.file_digest(handle,'sha256').hexdigest()
        if path.stat().st_size!=asset['bytes'] or digest!=asset['sha256']:
            raise ValueError('Bundled asset checksum differs: '+asset['path'])
    for required in ('cctv-analysis/src/cctv/detector.py','cctv-analysis/src/cctv/usage.py'):
        if not (root.parent/required).is_file():
            raise ValueError('Download the complete repository branch, not only realtime_queue/.')
    return manifest


def local_samples(manifest,root=ROOT):
    """Videos placed in samples/ by hand (too large for GitHub, e.g. video1) are registered as found."""
    bundled={(root/sample['video']).resolve() for sample in manifest['samples']}
    found=[]
    for path in sorted((root/'samples').glob('*')):
        if path.suffix.lower() not in ('.mp4','.mov','.m4v','.webm') or not path.is_file() or path.resolve() in bundled:continue
        with path.open('rb') as handle:found.append((hashlib.file_digest(handle,'sha256').hexdigest(),path))
    return found


def write_registry(manifest,root=ROOT):
    registry=root/'source_registry.local.json'
    sources=json.loads(registry.read_text(encoding='utf-8-sig')) if registry.exists() else {}
    # Entries whose file was moved or renamed are dropped; the page re-sends such a video.
    sources={key:value for key,value in sources.items() if Path(value).is_file()}
    for sample in manifest['samples']:
        sources[sample['sha256']]=str((root/sample['video']).resolve())
    for digest,path in local_samples(manifest,root):
        sources[digest]=str(path.resolve())
    temporary=registry.with_suffix('.json.partial')
    temporary.write_text(json.dumps(sources,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    temporary.replace(registry)


def runtime_environment(root=ROOT):
    env=os.environ.copy()
    # Each checkout uses its own code/assets, including when another checkout is running.
    env.update(CCTV_REPO_ROOT=str(root.parent),CCTV_MODEL_PATH=str(root/'models/yolo11n.pt'),
               CCTV_MODEL_PYTHON=sys.executable,CCTV_SOURCE_REGISTRY=str(root/'source_registry.local.json'),
               PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1')
    return env


def prepare_current(manifest,args):
    requirements=(ROOT/'requirements-team.txt').read_text(encoding='utf-8').splitlines()
    matched=True
    for requirement in requirements:
        if not requirement.strip() or requirement.startswith('#'):continue
        name,wanted=requirement.split('==')
        try:matched=matched and importlib.metadata.version(name).split('+')[0]==wanted
        except importlib.metadata.PackageNotFoundError:matched=False
    if not args.skip_install and not matched:
        checked([sys.executable,'-m','pip','install','-r',ROOT/'requirements-team.txt'])
    if not args.skip_install and args.gpu:
        if not importlib.metadata.version('torch').endswith('+cu132'):
            checked([sys.executable,'-m','pip','install','--upgrade',
                     'torch==2.14.1+cu132','torchvision==0.29.1+cu132',
                     '--index-url','https://download.pytorch.org/whl/cu132'])
    # Import actual runtime dependencies, not just package names.
    checked([sys.executable,'-B','-c',
             'import torch,torchvision,cv2,av,lap,ultralytics,streamlit; '
             'print("Runtime ready; CUDA:",torch.cuda.is_available())'],env=runtime_environment())
    write_registry(manifest)
    print('Bundled videos and saved camera settings:')
    for sample in manifest['samples']:
        print('  Video:',ROOT/sample['video'],'| Settings:',ROOT/sample['camera'])
    for _,path in local_samples(manifest):
        print('  Local video:',path,'| Settings: none (draw the lines in the page)')
    if args.smoke_test:
        sample=manifest['samples'][0]
        checked([sys.executable,'-B',ROOT/'run_model.py','--source',ROOT/sample['video'],
                 '--camera',ROOT/sample['camera'],'--max-seconds','2',
                 '--output-dir',ROOT/'outputs'/('team_smoke_'+uuid.uuid4().hex[:8])],
                cwd=ROOT,env=runtime_environment())


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prepare-only',action='store_true',help='Install and register bundled files without starting the server')
    parser.add_argument('--smoke-test',action='store_true',help='Also run two seconds of actual bundled video inference')
    parser.add_argument('--gpu',action='store_true',help='Install the validated CUDA 13.2 PyTorch build; CPU is the default')
    parser.add_argument('--dashboard',choices=('streamlit','web'),default='streamlit')
    parser.add_argument('--port',type=int)
    parser.add_argument('--no-browser',action='store_true')
    parser.add_argument('--use-current-env',action='store_true',help='Advanced: use the current Python environment')
    parser.add_argument('--skip-install',action='store_true',help='Advanced: dependencies are already installed')
    args=parser.parse_args()
    if sys.version_info<(3,12):parser.error('Python 3.12 or newer is required; Python 3.13 is recommended.')
    if sys.version_info[:3]==(3,14,1):parser.error('torchvision excludes Python 3.14.1; use Python 3.13 or a newer 3.14 patch.')
    manifest=verify_assets()
    if not args.use_current_env:
        environment=ROOT/'.venv'
        executable=environment/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
        if not executable.exists():
            print('Creating isolated Python environment...',flush=True)
            venv.EnvBuilder(with_pip=True).create(environment)
        return subprocess.call([str(executable),'-B',str(Path(__file__).resolve()),
                                *sys.argv[1:],'--use-current-env'],cwd=ROOT)
    prepare_current(manifest,args)
    if args.prepare_only:return 0
    port=args.port or (8501 if args.dashboard=='streamlit' else 8875)
    url=f'http://127.0.0.1:{port}/'
    print('Starting Queue Studio:',url,flush=True)
    if not args.no_browser:
        opener=threading.Timer(1.5,webbrowser.open,args=(url,));opener.daemon=True;opener.start()
    if args.dashboard=='streamlit':
        command=[sys.executable,'-B','-m','streamlit','run',str(ROOT/'streamlit_server.py'),
                 '--server.address=127.0.0.1','--server.port',str(port),'--server.headless=true']
    else:command=[sys.executable,'-B',str(ROOT/'web_app.py'),'--port',str(port)]
    return subprocess.call(command,cwd=ROOT,env=runtime_environment())


if __name__=='__main__':
    try:sys.exit(main())
    except (OSError,ValueError,subprocess.CalledProcessError) as error:
        print('Setup failed:',error,file=sys.stderr)
        sys.exit(1)
