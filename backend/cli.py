"""Explicit local runtime, migration and recovery commands."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import secrets

from backend.config import APP_ID, SOURCE_ROOT, DataDirectoryLock, app_version, data_directory, read_process
from backend.domain import WorkbenchError, atomic_text, json_text


def emit(value):
    print(json.dumps(value, ensure_ascii=False, indent=2, default=str))


def serve(data_dir: Path, mode: str, port: int):
    import uvicorn
    from backend.api import create_app

    run_id = secrets.token_hex(16)
    with DataDirectoryLock(data_dir):
        app = create_app(data_dir, mode=mode, port=port, run_id=run_id)
        process_file = data_dir / "process.json"
        atomic_text(
            process_file,
            json_text(
                {
                    "app": APP_ID,
                    "pid": os.getpid(),
                    "url": f"http://127.0.0.1:{port}",
                    "data_root": str(data_dir),
                    "instance_root": str(SOURCE_ROOT),
                    "run_id": run_id,
                    "mode": mode,
                }
            ),
        )

        def cleanup():
            if read_process(data_dir).get("run_id") == run_id:
                process_file.unlink(missing_ok=True)

        app.state.shutdown_callback = cleanup
        print(f"FDE {app_version()} | {mode} | http://127.0.0.1:{port}/ | {data_dir}", flush=True)
        try:
            uvicorn.run(app, host="127.0.0.1", port=port, access_log=False, log_level="warning")
        finally:
            app.state.store.close()
            cleanup()


def parser():
    command = argparse.ArgumentParser(description="FDE 个人本机工作台与数据维护")
    commands = command.add_subparsers(dest="command", required=True)

    runtime = commands.add_parser("serve", help="前台运行本机服务")
    runtime.add_argument("--data-dir", type=Path)
    runtime.add_argument("--mode", choices=["personal", "demo"], default="personal")
    runtime.add_argument("--port", type=int, default=8776)

    migrate = commands.add_parser("migrate", help="旧 JSON 先预览，再按摘要核对导入")
    migration_commands = migrate.add_subparsers(dest="migration_command", required=True)
    for name in ("preview", "apply"):
        operation = migration_commands.add_parser(name)
        operation.add_argument("source", type=Path)
        operation.add_argument("--projects-root", type=Path, help="显式指定旧项目副本的新父目录")
        if name == "apply":
            operation.add_argument("--data-dir", type=Path)
            operation.add_argument("--digest", required=True, help="preview 输出的 digest；源变化时拒绝导入")

    backup = commands.add_parser("backup", help="一致性快照及范围清单；需先停止服务")
    backup.add_argument("--data-dir", type=Path)

    restore = commands.add_parser("restore", help="校验后恢复到尚不存在的新目录")
    restore.add_argument("--backup", type=Path, required=True)
    restore.add_argument("--destination", type=Path, required=True)

    upgrade = commands.add_parser("upgrade", help="只检查，或先备份再显式升级结构")
    upgrade.add_argument("--data-dir", type=Path)
    upgrade_mode = upgrade.add_mutually_exclusive_group(required=True)
    upgrade_mode.add_argument("--check", action="store_true")
    upgrade_mode.add_argument("--apply", action="store_true")

    retry = commands.add_parser("retry-exports", help="重试已提交状态的待完成文件操作")
    retry.add_argument("--data-dir", type=Path)
    retry.add_argument("--mode", choices=["personal", "demo"], default="personal")
    retry.add_argument("--project-id")

    init = commands.add_parser("project-init", help="按仓库Skill预览、初始化或只读检查项目")
    init_commands = init.add_subparsers(dest="init_command", required=True)
    for name in ("preview", "apply"):
        operation = init_commands.add_parser(name)
        operation.add_argument("--parent-path", required=True)
        operation.add_argument("--name", required=True)
        operation.add_argument("--data-dir", type=Path, required=name == "apply")
        if name == "apply":
            operation.add_argument("--digest", required=True, help="preview输出的计划digest；路径或模板变化需重新预览")
    check = init_commands.add_parser("check")
    check.add_argument("--project-path", required=True)
    for name in ("fill-preview", "fill-apply"):
        operation = init_commands.add_parser(name, help="显式补齐项目结构，不登记或改动业务状态")
        operation.add_argument("--project-path", required=True)
        operation.add_argument("--data-dir", type=Path, required=True)
        if name == "fill-apply":
            operation.add_argument("--digest", required=True)
    return command


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == "project-init":
            from backend.project_template import build_creation_plan, check_project, public_plan

            if args.init_command in {"fill-preview", "fill-apply"}:
                from backend.project_initialization import (
                    apply_initialization_plan, build_initialization_plan, public_initialization_plan,
                )

                data_dir = data_directory(args.data_dir)
                plan = build_initialization_plan(args.project_path, data_dir)
                if args.init_command == "fill-preview":
                    emit(public_initialization_plan(plan))
                    return
                if args.digest != plan["digest"]:
                    raise WorkbenchError("初始化计划已变化，请重新预览", 409)
                result = apply_initialization_plan(plan, data_dir)
                emit(result)
                if result["errors"]:
                    raise SystemExit(1)
                return
            if args.init_command == "check":
                report = check_project(args.project_path)
                emit(report)
                if not report["ok"]:
                    raise SystemExit(1)
                return
            data_dir = data_directory(args.data_dir)
            plan = build_creation_plan(args.parent_path, args.name, data_dir)
            if args.init_command == "preview":
                emit(public_plan(plan))
                return
            # Reject stale plans before creating a data directory or opening SQLite.
            if args.digest != plan["digest"]:
                raise WorkbenchError("初始化计划已变化或digest不匹配，请重新预览", 409)
            with DataDirectoryLock(data_dir):
                from backend.service import WorkbenchService

                service = WorkbenchService(data_dir)
                try:
                    preview = service.preview_create_project(args.parent_path, args.name)
                    if preview["digest"] != args.digest:
                        raise WorkbenchError("初始化计划已变化，请重新预览", 409)
                    state = service.create_project(preview["preview_token"])
                    emit({"project": state["active_project"], "save_status": state["save_status"],
                          "revision": state["revision"], "template": preview["template"],
                          "pending_files": state.get("pending_files", []), "warnings": state.get("warnings", [])})
                    if state["save_status"] != "saved":
                        raise SystemExit(1)
                finally:
                    service.close()
            return
        if args.command == "migrate" and args.migration_command == "preview":
            from backend.transfer import preview_legacy

            emit(preview_legacy(args.source, projects_root=args.projects_root))
            return
        if args.command == "restore":
            from backend.backup import restore_backup

            # Restore rejects an existing target; taking a target lock would create it.
            destination = data_directory(args.destination)
            emit(restore_backup(args.backup, destination))
            return
        data_dir = data_directory(args.data_dir, getattr(args, "mode", "personal"))
        if args.command == "serve":
            if not 1024 <= args.port <= 65535:
                raise WorkbenchError("端口应在 1024–65535 之间")
            serve(data_dir, args.mode, args.port)
            return
        if args.command == "upgrade" and args.check:
            from backend.database import schema_status

            emit(schema_status(data_dir / "workbench.sqlite3"))
            return
        with DataDirectoryLock(data_dir):
            if args.command == "migrate":
                from backend.transfer import import_legacy

                emit(
                    import_legacy(
                        data_dir, args.source, projects_root=args.projects_root, expected_digest=args.digest
                    )
                )
            elif args.command == "backup":
                from backend.backup import create_backup

                emit(create_backup(data_dir))
            elif args.command == "upgrade":
                from backend.database import upgrade_database

                emit(upgrade_database(data_dir / "workbench.sqlite3"))
            elif args.command == "retry-exports":
                from backend.service import WorkbenchService

                service = WorkbenchService(data_dir, mode=args.mode)
                try:
                    emit(service.retry_exports(args.project_id))
                finally:
                    service.close()
    except (WorkbenchError, OSError, ValueError) as exc:
        emit({"error": str(exc)})
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
