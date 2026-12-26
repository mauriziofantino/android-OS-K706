import os,sys,time,subprocess
from pathlib import Path
run=Path(sys.argv[1])
while (run/'vm.pid').exists():
    stats=os.statvfs('.')
    if stats.f_bavail*stats.f_frsize<570000000:
        print('Paused due to low host disk space',flush=True)
        subprocess.run(['python3','qmp.py',str(run),'stop'])
        break
    time.sleep(4)
