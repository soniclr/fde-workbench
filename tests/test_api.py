"""Product transport and process checks use only temporary data and random loopback ports."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request

from fastapi.testclient import TestClient

from backend.api import create_app
from backend.config import DataDirectoryLock, data_directory
from backend.domain import WorkbenchError

ROOT = Path(__file__).resolve().parents[1]


def free_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


class ApiChecks(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='fde-api-')
        self.base = Path(self.temporary.name).resolve()
        self.data = self.base / 'user-data'
        self.app = create_app(self.data, port=8123)
        self.client = TestClient(self.app, base_url='http://127.0.0.1:8123')
        self.headers = {'X-Workbench-Token': self.app.state.store.token}

    def tearDown(self):
        self.client.close()
        self.app.state.store.close()
        self.temporary.cleanup()

    def test_personal_empty_runtime_and_explicit_demo_boundary(self):
        value = self.client.get('/health').json()
        self.assertEqual(value['app'], 'fde-workbench')
        self.assertEqual(value['data_root'], str(self.data))
        self.assertEqual(value['mode'], 'personal')
        self.assertTrue(value['schema_version'])
        state = self.client.get('/api/state', headers=self.headers).json()
        self.assertEqual(state['projects'], [])
        self.assertEqual(state['runtime']['storage'], 'SQLite')
        response = self.client.post('/api/demo', json={}, headers=self.headers)
        self.assertEqual(response.status_code, 403)
        self.assertFalse((self.data / '演示项目').exists())
        self.assertIn(self.app.state.store.token, self.client.get('/').text)
        self.assertIn('no-store', self.client.get('/').headers['cache-control'])

    def test_local_boundary_and_bounded_typed_requests(self):
        self.assertEqual(self.client.get('/api/state').status_code, 403)
        response = self.client.get('/api/state', headers={**self.headers, 'Origin': 'https://outside.example'})
        self.assertEqual(response.status_code, 403)
        response = self.client.get('/health', headers={'Host': 'outside.example'})
        self.assertEqual(response.status_code, 403)
        response = self.client.post('/api/action', json={'project_id': 'missing', 'revision': True,
            'type': 'create_task', 'payload': {}}, headers=self.headers)
        self.assertEqual(response.status_code, 422)
        self.assertNotIn('True', response.text)
        response = self.client.post('/api/action', content=b'x' * (1024 * 1024 + 1),
            headers={**self.headers, 'Content-Type': 'application/json'})
        self.assertEqual(response.status_code, 413)
        response = self.client.post('/api/preview', content=b'{',
            headers={**self.headers, 'Content-Type': 'application/json'})
        self.assertEqual(response.status_code, 422)

    def test_preview_connect_save_conflict_and_relocation(self):
        project = self.base / 'specified-project'
        (project / '02需求').mkdir(parents=True)
        (project / '02需求' / '原文.md').write_text('原件\n', encoding='utf-8')
        before = {p.relative_to(project).as_posix() for p in project.rglob('*')}
        preview = self.client.post('/api/preview', json={'path': str(project)}, headers=self.headers)
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(before, {p.relative_to(project).as_posix() for p in project.rglob('*')})
        response = self.client.post('/api/connect', json={
            'preview_token': preview.json()['preview_token'], 'name': '中文项目'}, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        state = response.json()
        pid = state['active_project']['id']
        response = self.client.post('/api/action', json={'project_id': pid, 'revision': state['revision'],
            'type': 'create_task', 'payload': {'title': '继续核对', 'owner': '本人', 'status': '进行中'}},
            headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['tasks'][0]['title'], '继续核对')
        stale = self.client.post('/api/action', json={'project_id': pid, 'revision': state['revision'],
            'type': 'create_task', 'payload': {'title': '过期页面', 'owner': '本人'}}, headers=self.headers)
        self.assertEqual(stale.status_code, 409)
        moved = self.base / 'relocated-project'
        project.rename(moved)
        preview = self.client.post('/api/preview', json={'path': str(moved)}, headers=self.headers).json()
        rebound = self.client.post('/api/rebind', json={'project_id': pid,
            'preview_token': preview['preview_token']}, headers=self.headers)
        self.assertEqual(rebound.status_code, 200, rebound.text)
        self.assertEqual(rebound.json()['active_project']['id'], pid)
        self.assertEqual(rebound.json()['tasks'][0]['title'], '继续核对')
        self.assertEqual((moved / '02需求' / '原文.md').read_text(), '原件\n')
        self.assertFalse((moved / '工作台管理' / '管理记录.json').exists())

    def test_multiple_projects_keep_registration_tasks_history_and_selection_after_reopen(self):
        project_ids = []
        project_roots = []
        for index, name in enumerate(('调查项目', '实现项目', '验证项目')):
            root = self.base / name
            (root / '02需求').mkdir(parents=True)
            (root / '02需求' / '原文.md').write_text('独立原件：' + name, encoding='utf-8')
            project_roots.append(root)
            preview = self.client.post('/api/preview', json={'path': str(root)}, headers=self.headers)
            self.assertEqual(preview.status_code, 200, preview.text)
            before_connect = self.client.get('/api/portfolio', headers=self.headers).json()
            self.assertEqual(len(before_connect['projects']), index, '预览不能登记或替换已有项目')
            connected = self.client.post('/api/connect', json={
                'preview_token': preview.json()['preview_token'], 'name': name,
            }, headers=self.headers)
            self.assertEqual(connected.status_code, 200, connected.text)
            state = connected.json()
            project_ids.append(state['active_project']['id'])
            self.assertEqual([p['id'] for p in state['projects']], project_ids)

        self.assertEqual(len(set(project_ids)), 3)
        # Reconnecting a known directory selects its existing record; it neither
        # creates a duplicate project nor resets an earlier record.
        preview = self.client.post('/api/preview', json={'path': str(project_roots[0])}, headers=self.headers)
        duplicate = self.client.post('/api/connect', json={
            'preview_token': preview.json()['preview_token'],
        }, headers=self.headers)
        self.assertEqual(duplicate.status_code, 200, duplicate.text)
        self.assertEqual(duplicate.json()['active_project']['id'], project_ids[0])
        self.assertEqual(len(duplicate.json()['projects']), 3)

        saved_states = {}
        for index, project_id in enumerate(project_ids):
            state = self.client.get('/api/state', params={'project_id': project_id}, headers=self.headers).json()
            created = self.client.post('/api/action', json={
                'project_id': project_id, 'revision': state['revision'], 'type': 'create_task',
                'payload': {'title': f'项目 {index + 1} 的独立行动', 'owner': '本人'},
            }, headers=self.headers)
            self.assertEqual(created.status_code, 200, created.text)
            value = created.json()
            updated = self.client.post('/api/action', json={
                'project_id': project_id, 'revision': value['revision'], 'type': 'update_task',
                'payload': {'task_id': value['tasks'][0]['id'], 'status': '进行中',
                            'note': f'只属于项目 {index + 1} 的进展'},
            }, headers=self.headers)
            self.assertEqual(updated.status_code, 200, updated.text)
            saved = updated.json()
            self.assertEqual(saved['revision'], 2)
            self.assertEqual(len(saved['tasks']), 1)
            self.assertEqual(len(saved['activity']), 3)
            saved_states[project_id] = {key: saved[key] for key in ('revision', 'tasks', 'activity')}

        portfolio = self.client.get('/api/portfolio', headers=self.headers).json()
        self.assertEqual([p['id'] for p in portfolio['projects']], project_ids)
        for item in portfolio['projects']:
            self.assertEqual({key: item[key] for key in ('revision', 'tasks', 'activity')}, saved_states[item['id']])
        for project_id in project_ids:
            selected = self.client.post('/api/select', json={'project_id': project_id}, headers=self.headers)
            self.assertEqual(selected.status_code, 200, selected.text)
            self.assertEqual(selected.json()['active_project']['id'], project_id)
            self.assertEqual(len(selected.json()['projects']), 3)

        # Reopen a new application instance against the same SQLite data, not a
        # browser cache, and verify all three projects plus the last selection.
        self.client.close()
        self.app.state.store.close()
        self.app = create_app(self.data, port=8123)
        self.client = TestClient(self.app, base_url='http://127.0.0.1:8123')
        self.headers = {'X-Workbench-Token': self.app.state.store.token}
        resumed = self.client.get('/api/state', headers=self.headers).json()
        self.assertEqual(resumed['active_project']['id'], project_ids[-1])
        self.assertEqual([p['id'] for p in resumed['projects']], project_ids)
        for index, project_id in enumerate(project_ids):
            loaded = self.client.get('/api/state', params={'project_id': project_id}, headers=self.headers).json()
            self.assertEqual({key: loaded[key] for key in ('revision', 'tasks', 'activity')}, saved_states[project_id])
            self.assertEqual((project_roots[index] / '02需求' / '原文.md').read_text(encoding='utf-8'),
                             '独立原件：' + project_roots[index].name)

    def test_data_lock_and_source_data_separation(self):
        with DataDirectoryLock(self.base / 'locked'):
            with self.assertRaises(WorkbenchError):
                with DataDirectoryLock(self.base / 'locked'):
                    self.fail('second writer acquired lock')
        with self.assertRaises(WorkbenchError):
            data_directory(ROOT / 'data')


class LaunchChecks(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='fde-launch-')
        self.base = Path(self.temporary.name).resolve()
        self.data = self.base / 'data'
        self.port = free_port()
        self.url = f'http://127.0.0.1:{self.port}'
        self.code = ROOT
        self.mode = 'personal'

    def tearDown(self):
        try:
            self.launch('--stop')
        finally:
            self.temporary.cleanup()

    def launch(self, *extra):
        return subprocess.run([sys.executable, str(self.code / 'start.py'), '--data-dir', str(self.data),
            '--port', str(self.port), '--mode', self.mode, '--no-browser', *extra],
            cwd=self.code, capture_output=True, text=True, timeout=35)

    def request(self, path, body=None, token=None):
        headers = {'X-Workbench-Token': token} if token else {}
        if body is not None:
            headers['Content-Type'] = 'application/json'
        request = urllib.request.Request(self.url + path,
            data=json.dumps(body).encode() if body is not None else None, headers=headers)
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.read()

    def token(self):
        return re.search(r'name="workbench-token" content="([^"]+)"', self.request('/').decode()).group(1)

    def test_stop_reopen_and_code_replacement_keep_same_user_data(self):
        launched = self.launch()
        self.assertEqual(launched.returncode, 0, launched.stdout + launched.stderr)
        token = self.token()
        project = self.base / 'project'
        (project / '02需求').mkdir(parents=True)
        preview = json.loads(self.request('/api/preview', {'path': str(project)}, token))
        state = json.loads(self.request('/api/connect', {'preview_token': preview['preview_token']}, token))
        state = json.loads(self.request('/api/action', {'project_id': state['active_project']['id'],
            'revision': state['revision'], 'type': 'create_task', 'payload': {'title': '跨重启保留', 'owner': '本人'}}, token))
        self.assertEqual(self.launch('--stop').returncode, 0)
        moved_code = self.base / 'new-code'
        shutil.copytree(ROOT, moved_code, ignore=shutil.ignore_patterns('.git', '.venv', '__pycache__',
            '.ruff_cache', '.pytest_cache', 'runtime', '保存的演示记录'))
        self.code = moved_code
        launched = self.launch()
        self.assertEqual(launched.returncode, 0, launched.stdout + launched.stderr)
        loaded = json.loads(self.request('/api/state', token=self.token()))
        self.assertEqual(loaded['tasks'], state['tasks'])
        self.assertEqual(loaded['revision'], state['revision'])
        self.assertEqual(json.loads(self.request('/health'))['instance_root'], str(moved_code))

    def test_same_data_directory_cannot_have_second_writer(self):
        launched = self.launch()
        self.assertEqual(launched.returncode, 0, launched.stdout + launched.stderr)
        second = subprocess.run([sys.executable, '-m', 'backend', 'serve', '--data-dir', str(self.data),
            '--port', str(free_port())], cwd=ROOT, capture_output=True, text=True, timeout=10)
        self.assertNotEqual(second.returncode, 0)
        self.assertIn('另一个服务', second.stdout + second.stderr)
        self.assertEqual(json.loads(self.request('/health'))['data_root'], str(self.data))

    def test_explicit_demo_isolated_and_resume_does_not_reset(self):
        self.mode = 'demo'
        launched = self.launch()
        self.assertEqual(launched.returncode, 0, launched.stdout + launched.stderr)
        state = json.loads(self.request('/api/state', token=self.token()))
        self.assertEqual(len(state['projects']), 3)
        pid = state['active_project']['id']
        state = json.loads(self.request('/api/action', {'project_id': pid, 'revision': state['revision'],
            'type': 'update_task', 'payload': {'task_id': state['tasks'][0]['id'],
                'status': '进行中', 'note': '恢复核对'}}, self.token()))
        self.assertEqual(self.launch('--stop').returncode, 0)
        self.assertEqual(self.launch().returncode, 0)
        loaded = json.loads(self.request('/api/state', token=self.token()))
        self.assertEqual(loaded['tasks'], state['tasks'])
        self.assertEqual(loaded['iterations'], state['iterations'])
        self.assertEqual(loaded['validations'], state['validations'])

    def test_foreign_service_is_untouched(self):
        class Other(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                body = json.dumps({'app': 'fde-workbench', 'instance_root': '/other-code',
                    'data_root': '/other-data', 'mode': 'personal', 'pid': os.getpid()}).encode()
                self.send_response(200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        server = ThreadingHTTPServer(('127.0.0.1', self.port), Other)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            rejected = self.launch()
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn('其它', rejected.stdout + rejected.stderr)
            self.assertEqual(self.launch('--stop').returncode, 0)
            self.assertEqual(json.loads(self.request('/health'))['instance_root'], '/other-code')
        finally:
            server.shutdown()
            server.server_close()
            worker.join()


if __name__ == '__main__':
    unittest.main()
