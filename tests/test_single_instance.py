"""Изолированная проверка блокировки процессов без реальных баз."""
import os
import subprocess
import sys


def test_second_process_does_not_open_data_and_lock_releases(tmp_path):
    env = os.environ.copy()
    env['PYTHONPATH'] = os.pathsep.join(filter(None, [os.path.abspath('src'), env.get('PYTHONPATH', '')]))
    env['APPDATA'] = str(tmp_path / 'local')
    env['OPLATA_DATA_DIR'] = str(tmp_path / 'shared')
    env['QT_QPA_PLATFORM'] = 'offscreen'
    holder_code = '''
import sys
from pathlib import Path
from PySide6.QtCore import QLockFile
from oplata.storage import local_data_dir
p = local_data_dir(); p.mkdir(parents=True, exist_ok=True)
lock = QLockFile(str(p / 'oplata-instance.lock')); lock.setStaleLockTime(0)
assert lock.tryLock(0)
print('READY', flush=True)
sys.stdin.readline()
lock.unlock()
'''
    child_code = '''
from PySide6.QtWidgets import QMessageBox
from oplata import main
QMessageBox.warning = lambda parent, title, text: print('WARNING:' + text, flush=True)
main._run_application = lambda *args: print('OPENED_DATA', flush=True) or 0
print('RESULT:', main.main([]), flush=True)
'''
    holder = subprocess.Popen([sys.executable, '-c', holder_code], env=env,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == 'READY'
        attempt = subprocess.run([sys.executable, '-c', child_code], env=env,
                                 capture_output=True, text=True, timeout=30)
        assert attempt.returncode == 0, attempt.stderr
        assert 'уже открыта' in attempt.stdout
        assert 'OPENED_DATA' not in attempt.stdout
        assert not (tmp_path / 'shared').exists()
    finally:
        if holder.poll() is None:
            holder.stdin.write('\n'); holder.stdin.flush()
        holder.communicate(timeout=10)
    attempt = subprocess.run([sys.executable, '-c', child_code], env=env,
                             capture_output=True, text=True, timeout=30)
    assert attempt.returncode == 0, attempt.stderr
    assert 'OPENED_DATA' in attempt.stdout and 'RESULT: 0' in attempt.stdout
    assert not (tmp_path / 'shared').exists()
