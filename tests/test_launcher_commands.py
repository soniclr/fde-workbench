"""Execute the macOS entry points without starting a service or touching user data."""

from pathlib import Path
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
ZSH = shutil.which("zsh")
COMMANDS = (
    ("启动工作台.command", []),
    ("启动演示.command", ["--mode", "demo"]),
)


@unittest.skipUnless(ZSH, "zsh is required to execute the macOS entry points")
class LauncherCommandChecks(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="fde-command-check-")
        self.base = Path(self.temporary.name).resolve()
        self.project = self.base / "工作台 副本"
        self.project.mkdir()
        self.caller = self.base / "其他 工作目录"
        self.caller.mkdir()
        self.binary = self.base / "测试工具"
        self.binary.mkdir()
        self.record = self.base / "调用记录.json"
        recorder = self.binary / "record_uv.py"
        recorder.write_text(
            "import json, os, pathlib, sys\n"
            "pathlib.Path(os.environ['FDE_COMMAND_RECORD']).write_text(json.dumps({\n"
            "    'argv': sys.argv[1:], 'cwd': str(pathlib.Path.cwd())\n"
            "}, ensure_ascii=False), encoding='utf-8')\n"
            "raise SystemExit(int(os.environ['FDE_COMMAND_EXIT']))\n",
            encoding="utf-8",
        )
        fake_uv = self.binary / "uv"
        fake_uv.write_text(
            "#!/bin/sh\nexec " + shlex.quote(sys.executable) + " "
            + shlex.quote(str(recorder)) + ' "$@"\n',
            encoding="utf-8",
        )
        fake_uv.chmod(0o755)
        for name, _ in COMMANDS:
            shutil.copy2(ROOT / name, self.project / name)

    def tearDown(self):
        self.temporary.cleanup()

    def invoke(self, name, arguments=(), exit_code=0):
        self.record.unlink(missing_ok=True)
        environment = {
            **os.environ,
            "PATH": str(self.binary) + os.pathsep + os.environ.get("PATH", ""),
            "FDE_COMMAND_RECORD": str(self.record),
            "FDE_COMMAND_EXIT": str(exit_code),
        }
        completed = subprocess.run(
            [ZSH, "-f", str(self.project / name), *arguments],
            cwd=self.caller,
            env=environment,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertTrue(self.record.is_file(), completed.stdout + completed.stderr)
        invocation = json.loads(self.record.read_text(encoding="utf-8"))
        self.assertEqual(invocation["cwd"], str(self.project))
        return completed, invocation["argv"]

    def test_stop_and_runtime_arguments_are_forwarded_without_splitting_paths(self):
        arguments = [
            "--stop", "--data-dir", str(self.base / "个人数据 有空格"),
            "--port", "43210", "--no-browser",
        ]
        for name, mode in COMMANDS:
            with self.subTest(command=name):
                completed, argv = self.invoke(name, arguments)
                self.assertEqual(completed.returncode, 0, completed.stderr)
                self.assertEqual(argv, ["run", "--frozen", "python", "start.py", *mode, *arguments])

    def test_zero_argument_launch_preserves_personal_and_demo_defaults(self):
        for name, mode in COMMANDS:
            with self.subTest(command=name):
                completed, argv = self.invoke(name)
                self.assertEqual(completed.returncode, 0, completed.stderr)
                self.assertEqual(argv, ["run", "--frozen", "python", "start.py", *mode])

    def test_uv_failure_is_reported_as_the_command_exit_status(self):
        for name, mode in COMMANDS:
            with self.subTest(command=name):
                completed, argv = self.invoke(name, ["--stop"], exit_code=73)
                self.assertEqual(completed.returncode, 73, completed.stdout + completed.stderr)
                self.assertEqual(argv, ["run", "--frozen", "python", "start.py", *mode, "--stop"])


if __name__ == "__main__":
    unittest.main()
