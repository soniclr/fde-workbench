"""只在首次接入时复制本包模拟输入；已有记录与进展不覆盖。"""
from pathlib import Path
import shutil
import tempfile

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
PROJECTS = (
    ('云栖咨询助手', '云栖咨询助手 · 演示'),
    ('订单受理助手', '订单受理助手 · 演示'),
    ('知识接入梳理', '知识接入梳理 · 演示'),
)


def ensure_demo(store):
    """补齐尚未接入的内置模拟项目，重启时不重置现有任何记录。"""
    with store.lock:
        registry = store._registry()
        previous = registry.get('active_project_id')
        for folder, display_name in PROJECTS:
            target = store.projects_root / folder
            existing = next((p for p in registry['projects'] if p['root'] == str(target)), None)
            if existing:
                # 即使现有文件被损坏也不自动重置，留给操作者核对或明确重置。
                continue
            source = PACKAGE_ROOT / '演示输入' / folder
            if not source.is_dir() or any(p.is_symlink() for p in source.rglob('*')):
                raise RuntimeError('内置演示材料缺失或包含符号链接：' + folder)
            if not target.exists():
                temporary = Path(tempfile.mkdtemp(prefix='.准备演示-', dir=store.projects_root))
                try:
                    shutil.copytree(source, temporary / folder)
                    (temporary / folder).rename(target)
                finally:
                    shutil.rmtree(temporary)
            preview = store.preview(str(target))
            store.connect(preview['preview_token'], display_name, demo=True)
            registry = store._registry()
        registry = store._registry()
        valid_ids = {p['id'] for p in registry['projects']}
        if previous in valid_ids:
            registry['active_project_id'] = previous
        elif registry['projects']:
            registry['active_project_id'] = registry['projects'][0]['id']
        store._save_registry(registry)
        return registry
