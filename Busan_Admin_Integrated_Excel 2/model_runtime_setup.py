"""Match the running environment to a locally saved model without unpickling it."""
import argparse
from collections import Counter
import importlib.metadata
import json
import os
from pathlib import Path
import re
import subprocess
import sys

DEPENDENCIES=('scikit-learn','numpy','scipy','pandas','joblib')


def valid_version(value):
    if not isinstance(value,str) or not re.fullmatch(r'\d+\.\d+(?:\.\d+)?(?:(?:a|b|rc)\d+)?',value):
        raise ValueError('지원하지 않는 버전 형식: '+str(value))
    return value


def saved_models(project):
    root=Path(os.environ.get('CCTV_DASHBOARD_DATA_DIR',project/'busan_restroom_dashboard/data')).expanduser().resolve()
    found=[]
    for path in (root/'combinations').glob('*/combination.json'):
        try:
            item=json.loads(path.read_text(encoding='utf-8'))
            if not (path.parent/'model.joblib').is_file():continue
            valid_version(item.get('sklearn_version'))
            found.append(item)
        except (ValueError,OSError):continue
    return sorted(found,key=lambda item:item.get('created_at',''),reverse=True)


def requirements_for(items,wanted=None):
    if wanted is None:
        if not items:return {}
        wanted=items[0]['sklearn_version']
    wanted=valid_version(wanted)
    selected=next((item for item in items if item['sklearn_version']==wanted),{})
    runtime=selected.get('runtime_versions') or {}
    requirements={'scikit-learn':wanted}
    for name in DEPENDENCIES[1:]:
        if runtime.get(name):requirements[name]=valid_version(runtime[name])
    return requirements


def align(project,wanted=None,check_only=False,runner=subprocess.check_call):
    project=Path(project).expanduser().resolve()
    if not (project/'start_all.py').is_file():raise ValueError('통합 프로젝트 경로를 확인하세요.')
    items=saved_models(project);requirements=requirements_for(items,wanted)
    if not requirements:
        print('저장 모델이 없어 현재 환경을 유지합니다.');return {}
    print('저장 모델 버전별 개수:',dict(Counter(item['sklearn_version'] for item in items)))
    print('사용할 scikit-learn 버전:',requirements['scikit-learn'])
    changes=[]
    for name,version in requirements.items():
        try:current=importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:current=None
        if current!=version:changes.append(name+'=='+version)
    if check_only:
        print('변경 필요:',changes or '없음');return requirements
    if changes:
        runner([sys.executable,'-m','pip','install','--disable-pip-version-check',*changes])
    for name,version in requirements.items():
        actual=importlib.metadata.version(name)
        if actual!=version:raise ValueError(f'{name} 버전 확인 실패: {actual} != {version}')
    print('저장 모델 환경 확인 완료. 기존 모델은 수정하거나 다시 학습하지 않았습니다.')
    return requirements


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project',type=Path,default=Path(__file__).resolve().parent)
    parser.add_argument('--version',help='생략하면 가장 최근에 저장한 모델의 버전')
    parser.add_argument('--check',action='store_true',help='확인만 하고 설치하지 않음')
    args=parser.parse_args()
    try:align(args.project,args.version,args.check)
    except (OSError,ValueError,subprocess.CalledProcessError) as error:raise SystemExit('환경 맞추기 중단: '+str(error))
