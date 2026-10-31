# 冻结演示基线

[现行工作台入口](../../README.md) · [历史演示文档](../../docs/archive/demo-0.1/研发交接.md)

这里保留 `0.1.0-demo.1` 的演示代码与模拟输入，用于旧 JSON 迁移、演示初始化和基线回归。目录迁移只改变仓库位置，原文件内容保持不变。

| 目录或文件 | 当前用途 |
| --- | --- |
| app/server.py | 旧 JSON 工作台状态与迁移源适配 |
| app/seed_demo.py | 将冻结模拟输入复制到临时副本，供迁移和独立演示初始化 |
| app/index.html、app/app.js、app/style.css | 旧界面基线，保留原版本供对照 |
| app/legacy_start.py | 启动器测试的解压基线；测试时复制为临时目录的 start.py |
| 演示输入/ | 三个冻结模拟项目及固定版本、来源引用，不是用户运行数据 |

现行产品从仓库根目录 `start.py` 启动，使用 `backend/`、`frontend/` 和独立用户目录中的 SQLite。需要演示时使用根目录 `启动演示.command` 或 `start.py --mode demo`，不要直接用本目录旧服务写正式数据。

这些文件仍被 `backend/service.py`、`tests/test_persistence.py` 和 `tests/test_runtime.py` 使用，不能按重复源码清除。研究旧行为时先复制到独立临时位置；不在此目录生成 runtime，不改写冻结输入，也不把模拟结果当作客户批准或实际运行证据。

文档以 Markdown 为正文源、HTML 为阅读稿；本目录只维护本说明的阅读稿，不批量生成冻结输入或旧源码的派生文件。
