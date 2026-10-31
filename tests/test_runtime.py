"""独立模拟数据、落盘和启动隔离检查；不测试客户系统。"""
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import copy
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

REPOSITORY = Path(__file__).resolve().parents[1]
LEGACY = REPOSITORY / 'legacy' / 'demo'
sys.path.insert(0, str(LEGACY / 'app'))
# Match the frozen demo's script-style imports without changing its source.
import server  # noqa: E402
import seed_demo  # noqa: E402


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def digest_tree(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob('*') if p.is_file()}


class StoreChecks(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='fde-demo-store-')
        self.root = Path(self.temporary.name)
        self.store = server.WorkbenchStore(self.root / 'runtime')
        seed_demo.ensure_demo(self.store)

    def tearDown(self):
        self.temporary.cleanup()

    def test_initial_three_projects_and_frozen_inputs(self):
        portfolio = self.store.portfolio()
        self.assertEqual(len(portfolio['projects']), 3)
        self.assertTrue(all(p['available'] and p['demo'] for p in portfolio['projects']))
        for p in portfolio['projects']:
            self.assertTrue(Path(p['root']).is_relative_to(self.store.projects_root))
            for validation in p['validations']:
                self.assertEqual(validation['result'], '样例')
                self.assertFalse(validation['actual_run'])
        self.assertEqual(portfolio['projects'][0]['context']['health'], '受阻')
        self.assertEqual(self.store.state()['active_project']['id'], portfolio['projects'][0]['id'])

    def test_seed_resume_preserves_progress_selection_and_sources(self):
        original_hash = digest_tree(LEGACY / '演示输入')
        state = self.store.state()
        project_id = state['active_project']['id']
        action_id = state['tasks'][0]['id']
        saved = self.store.action(project_id, state['revision'], 'update_task', {
            'task_id': action_id, 'status': '进行中', 'note': '演示实际保存进展，客户程序仍未执行。'})
        second_id = self.store.portfolio()['projects'][1]['id']
        self.store.select(second_id)
        resumed = server.WorkbenchStore(self.root / 'runtime')
        seed_demo.ensure_demo(resumed)
        self.assertEqual(resumed.state()['active_project']['id'], second_id)
        self.assertEqual(resumed.state(project_id)['revision'], saved['revision'])
        self.assertEqual(resumed.state(project_id)['tasks'][0]['status'], '进行中')
        self.assertEqual(original_hash, digest_tree(LEGACY / '演示输入'))
        self.assertTrue(list((Path(saved['active_project']['root']) / '工作台管理' / '备份').glob('*.json')))

    def test_versions_and_validation_stay_fixed(self):
        state = self.store.state()
        pid = state['active_project']['id']
        old_refs = copy.deepcopy(state['iterations'][0]['builds'][0]['requirementVersions'])
        old_validation = copy.deepcopy(state['validations'])
        new = self.store.action(pid, state['revision'], 'create_requirement', {
            'name': '人工接续', 'version': 'v2', 'status': '演示提案，待确认',
            'summary': '演练记录：补接续角色，实际确认待取得。'})
        self.assertEqual(new['iterations'][0]['builds'][0]['requirementVersions'], old_refs)
        self.assertEqual(new['validations'], old_validation)
        with self.assertRaises(server.WorkbenchError) as error:
            self.store.action(pid, new['revision'], 'record_validation', {
                'name': '没有实际运行的通过', 'build_id': 'filter-build',
                'requirement_version_ids': old_refs, 'environment': '模拟',
                'data_version': '片段v1', 'config_version': '配置v1',
                'result': '通过', 'actual_run': False, 'evidence': ''})
        self.assertIn('实际运行', str(error.exception))
        with self.assertRaises(server.WorkbenchError) as stale:
            self.store.action(pid, state['revision'], 'update_context', new['context'])
        self.assertEqual(stale.exception.status, 409)

    def test_real_paths_and_symlinks_are_not_connectable(self):
        outside = self.root / '真实目录样例'
        (outside / '02需求').mkdir(parents=True)
        with self.assertRaises(server.WorkbenchError) as denied:
            self.store.preview(str(outside))
        self.assertEqual(denied.exception.status, 403)
        self.assertFalse((outside / '工作台管理').exists())
        link = self.store.projects_root / '外部链接'
        link.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(server.WorkbenchError):
            self.store.preview(str(link))
        runtime_link = self.root / 'runtime-link'
        runtime_link.symlink_to(self.root / 'runtime', target_is_directory=True)
        with self.assertRaises(server.WorkbenchError):
            server.WorkbenchStore(runtime_link)

    def test_missing_project_isolated_in_portfolio(self):
        registry = self.store._registry()
        folder = Path(registry['projects'][1]['root'])
        folder.rename(folder.with_name('临时移开'))
        portfolio = self.store.portfolio()
        self.assertTrue(portfolio['projects'][0]['available'])
        self.assertFalse(portfolio['projects'][1]['available'])
        self.assertTrue(portfolio['projects'][2]['available'])

    def test_all_seed_links_and_relations_are_self_contained(self):
        for folder, _ in seed_demo.PROJECTS:
            root = LEGACY / '演示输入' / folder
            raw = json.loads((root / '演示状态.json').read_text())
            for r in raw.get('requirements', []):
                for v in r['versions']:
                    self.assertTrue((root / v['path']).is_file())
            for iteration in raw.get('iterations', []):
                self.assertTrue((root / iteration['path']).is_file())
                for build in iteration['builds']:
                    self.assertTrue((root / build['path']).is_file())
            for key in ('validations', 'decisions', 'deployments', 'deliveries'):
                for item in raw.get(key, []):
                    self.assertTrue((root / item['path']).is_file())
            for path in root.rglob('*.md'):
                for link in re.findall(r'\[[^\]]*\]\(([^)]+)\)', path.read_text()):
                    self.assertTrue((path.parent / link).is_file())


class LaunchChecks(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='fde-demo-extracted-')
        self.root = Path(self.temporary.name) / '独立解压目录'
        (self.root / 'app').mkdir(parents=True)
        for name in ('server.py', 'seed_demo.py'):
            shutil.copy2(LEGACY / 'app' / name, self.root / 'app' / name)
        shutil.copy2(LEGACY / 'app' / 'legacy_start.py', self.root / 'start.py')
        shutil.copytree(LEGACY / '演示输入', self.root / '演示输入')
        (self.root / 'app' / 'index.html').write_text('<meta name="workbench-token" content="__WORKBENCH_TOKEN__">')
        self.port = free_port()
        self.url = f'http://127.0.0.1:{self.port}'

    def tearDown(self):
        subprocess.run([sys.executable, str(self.root / 'start.py'), '--stop', '--port', str(self.port)],
                       capture_output=True, text=True, timeout=15)
        self.temporary.cleanup()

    def run_start(self, *arguments):
        return subprocess.run([sys.executable, str(self.root / 'start.py'), '--port', str(self.port),
                               '--no-browser', *arguments], capture_output=True, text=True, timeout=20)

    def get(self, path, token=None):
        req = urllib.request.Request(self.url + path,
                                     headers={'X-Workbench-Token': token} if token else {})
        with urllib.request.urlopen(req, timeout=3) as response:
            return response.read()

    def test_fresh_copy_launch_identity_persistence_and_archive_reset(self):
        result = self.run_start()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        health = json.loads(self.get('/health'))
        self.assertEqual(health['app'], 'fde-demo-workbench')
        self.assertEqual(health['instance_root'], str(self.root.resolve()))
        token = re.search(r'content="([^"]+)"', self.get('/').decode()).group(1)
        with self.assertRaises(urllib.error.HTTPError) as missing_token:
            self.get('/api/portfolio')
        self.assertEqual(missing_token.exception.code, 403)
        missing_token.exception.close()
        state = json.loads(self.get('/api/state', token))
        self.assertEqual(len(state['projects']), 3)
        payload = {'project_id': state['active_project']['id'], 'revision': state['revision'],
                   'type': 'update_task', 'payload': {'task_id': state['tasks'][0]['id'],
                   'status': '进行中', 'note': '隔离解压目录中实际保存，非客户程序运行。'}}
        request = urllib.request.Request(self.url + '/api/action', method='POST',
                    headers={'X-Workbench-Token': token, 'Content-Type': 'application/json'},
                    data=json.dumps(payload).encode())
        with urllib.request.urlopen(request, timeout=3) as response:
            saved = json.load(response)
        self.assertEqual(saved['revision'], 1)
        stop = self.run_start('--stop')
        self.assertEqual(stop.returncode, 0, stop.stdout + stop.stderr)
        restarted = self.run_start()
        self.assertEqual(restarted.returncode, 0, restarted.stdout + restarted.stderr)
        new_token = re.search(r'content="([^"]+)"', self.get('/').decode()).group(1)
        self.assertEqual(json.loads(self.get('/api/state', new_token))['tasks'][0]['status'], '进行中')
        self.assertEqual(self.run_start('--reset').returncode, 0)
        reset_token = re.search(r'content="([^"]+)"', self.get('/').decode()).group(1)
        self.assertEqual(json.loads(self.get('/api/state', reset_token))['tasks'][0]['status'], '待处理')
        archives = list((self.root / '保存的演示记录').glob('重置前-*'))
        self.assertEqual(len(archives), 1)
        old_path = archives[0] / '演示项目' / '云栖咨询助手' / '工作台管理' / '管理记录.json'
        self.assertEqual(json.loads(old_path.read_text())['tasks'][0]['status'], '进行中')

    def test_other_service_is_not_reused_or_stopped(self):
        class OtherHandler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                body = json.dumps({'ok': True, 'app': 'fde-demo-workbench',
                                   'instance_root': '/another-package', 'data_root': '/another-package/runtime',
                                   'pid': os.getpid()}).encode()
                self.send_response(200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        listener = ThreadingHTTPServer(('127.0.0.1', self.port), OtherHandler)
        thread = threading.Thread(target=listener.serve_forever, daemon=True)
        thread.start()
        try:
            rejected = self.run_start()
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn('其它', rejected.stderr + rejected.stdout)
            stop = self.run_start('--stop')
            self.assertNotEqual(stop.returncode, 0)
            self.assertIn('未停止', stop.stderr + stop.stdout)
            self.assertEqual(json.loads(self.get('/health'))['instance_root'], '/another-package')
        finally:
            listener.shutdown()
            listener.server_close()
            thread.join()

    def test_same_package_does_not_open_second_writer(self):
        self.assertEqual(self.run_start().returncode, 0)
        other_port = free_port()
        rejected = subprocess.run([sys.executable, str(self.root / 'start.py'), '--port', str(other_port),
                                   '--no-browser'], capture_output=True, text=True, timeout=10)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn('不同时写同一套记录', rejected.stdout + rejected.stderr)


if __name__ == '__main__':
    unittest.main()
