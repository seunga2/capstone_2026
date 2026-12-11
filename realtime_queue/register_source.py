"""Register explicitly chosen local videos for the localhost analysis service."""
import argparse
import json
import os
from pathlib import Path

from source_input import resolve_source


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('videos',nargs='+',type=Path)
    parser.add_argument('--registry',type=Path,default=Path(os.environ.get(
        'CCTV_SOURCE_REGISTRY',str(Path(__file__).resolve().parent/'source_registry.local.json'))))
    args=parser.parse_args()
    registry=args.registry.expanduser().resolve()
    existing=json.loads(registry.read_text(encoding='utf-8-sig')) if registry.is_file() else {}
    if not isinstance(existing,dict):parser.error('Registry must be a hash-to-file-path object')
    for video in args.videos:
        value,key,live=resolve_source(video)
        if live:parser.error('Register local videos only; use run_model.py for live streams')
        existing[key]=value
    registry.parent.mkdir(parents=True,exist_ok=True)
    temporary=registry.with_suffix('.json.partial')
    temporary.write_text(json.dumps(existing,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    temporary.replace(registry)
    print(f'Registered {len(args.videos)} video(s). Restart web_app.py to load the registry.')


if __name__=='__main__':main()
