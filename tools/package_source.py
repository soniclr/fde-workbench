"""Package a verified Git ref only; never walk the live user-data tree."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import subprocess
import zipfile

root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument('--ref', default='HEAD')
args = parser.parse_args()
revision = subprocess.check_output(['git', 'rev-parse', '--verify', args.ref + '^{commit}'], cwd=root, text=True).strip()
raw = subprocess.check_output(['git', 'archive', '--format=zip', revision], cwd=root)
source = zipfile.ZipFile(io.BytesIO(raw))
for entry in source.namelist():
    parts = Path(entry).parts
    if entry.endswith(('.sqlite3', '.sqlite', '.db', '.log')) or any(p in {
        'runtime', '保存的演示记录', '.venv', 'attachments', 'backups', 'logs', '.env', '.playwright-cli', 'output'
    } for p in parts):
        raise SystemExit('源归档含禁止的数据路径：' + entry)
output = root / 'dist'
output.mkdir(exist_ok=True)
archive = output / ('fde-workbench-' + revision[:12] + '-source.zip')
manifest = {name: hashlib.sha256(source.read(name)).hexdigest()
            for name in source.namelist() if not name.endswith('/')}
with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED) as target:
    for name in source.namelist():
        target.writestr(name, source.read(name))
    target.writestr('SOURCE-MANIFEST.json', json.dumps({'commit': revision, 'files': manifest}, ensure_ascii=False, indent=2))
print(archive)
print('源码文件数：' + str(len(manifest)) + '；SHA256：' + hashlib.sha256(archive.read_bytes()).hexdigest())
