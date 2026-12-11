"""Create a project-local Windows Python 3.13 environment."""
from pathlib import Path
import os
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parent


def main():
    if sys.platform != 'win32':
        raise SystemExit('Run setup-windows.cmd on Windows.')
    if sys.version_info[:2] != (3, 13) or struct.calcsize('P') != 8:
        raise SystemExit('Install standard 64-bit Python 3.13 from python.org, then retry.')
    for path in ('start_all.py', 'busan_restroom_dashboard/requirements-dashboard.txt', 'cctv-analysis/pyproject.toml'):
        if not (ROOT / path).is_file():
            raise SystemExit('Extract this patch into the existing project folder containing start_all.py.')
    env = dict(os.environ, PYTHONUTF8='1')
    python = ROOT / '.venv-windows/Scripts/python.exe'

    def run(args):
        subprocess.check_call(args, cwd=ROOT, env=env)

    if not python.is_file():
        run([sys.executable, '-m', 'venv', str(ROOT / '.venv-windows')])
    run([str(python), '-c', 'import sys,struct; assert sys.version_info[:2]==(3,13) and struct.calcsize("P")==8, "Recreate .venv-windows using 64-bit Python 3.13"'])
    run([str(python), '-m', 'pip', 'install', '--upgrade', 'pip'])
    run([str(python), '-m', 'pip', 'install', '-r', 'busan_restroom_dashboard/requirements-dashboard.txt', '-e', './cctv-analysis[analysis,streamlit]'])
    run([str(python), '-m', 'pip', 'check'])
    run([str(python), '-c', 'import streamlit, pandas, openpyxl, sklearn, statsmodels, holidays, psutil, av, cv2, torch, torchvision, ultralytics; import sys; sys.path.insert(0,"busan_restroom_dashboard"); from analysis_runtime import runtime_info; print(runtime_info())'])
    print('\nSetup complete. Double-click start-windows.cmd to open Flowguide.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, subprocess.CalledProcessError) as error:
        raise SystemExit('Setup failed. Check the error above and your internet connection.\n' + str(error))
