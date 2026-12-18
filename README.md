# FDE 个人工作台

在本机同时推进多个客户项目，把目标、需求、迭代、构建、验证和交付证据连起来。管理状态保存到独立用户目录中的 SQLite，业务材料保留在各项目原目录。

当前版本 **0.2.0-alpha.6** · 数据结构 **0003** · 个人本机预发布版。当前可用：多项目管理、版本关联、行动跟进、备份恢复及标准项目初始化；AI 模型调用、团队协作与云部署尚未实现。

## 快速开始

需要 uv 和 Python 3.11–3.13；已在 macOS / Python 3.12 验证。在仓库根目录运行：

```sh
uv sync --frozen
uv run --frozen python start.py
```

也可双击 `启动工作台.command`。默认打开 <http://127.0.0.1:8776/>；端口冲突时加 `--port 8777`。关闭网页后服务仍会运行，在仓库目录停止：

```sh
./启动工作台.command --stop
```

该命令等效于 `uv run --frozen python start.py --stop`。如启动时指定了 `--data-dir`，停止时也要指定相同目录；端口从该目录的进程记录读取。

只想体验模拟项目：双击 `启动演示.command`，或运行 `./启动演示.command --no-browser`；结束后运行 `./启动演示.command --stop`。演示使用独立数据目录。两个 `.command` 入口均支持传递 `--stop`、`--data-dir`、`--port` 等参数。

## 开始一个项目

- **新建项目**：填写已有父目录和名称，预览后确认。按仓库 [初始化 Skill](.agents/skills/fde-project-init/SKILL.md) 建立八个交付目录，以及项目协作、需求调查和技术设计的 Markdown/HTML 文件。
- **项目初始化**：填写具体项目目录，预览新增、保留和冲突，确认后只补缺项。`02需求`、`04开发情况` 下生成待填写文档，已有文件保留；重复执行无需重建，初始化后可另行接入工作台。
- **已有项目**：从“接入项目”预览并接入，可持续添加多个项目；含旧管理 JSON 的项目先按[迁移说明](docs/运行与恢复.md)导入。
- **日常推进**：看总览 → 更新目标与行动 → 核对需求和构建 → 留下验证与决定依据 → 回顾和备份，详见[使用指南](docs/使用指南.md)。

## 数据在哪里

macOS 默认：`~/Library/Application Support/FDEWorkbench/personal`；演示为相邻 `demo` 目录。也可用 `--data-dir "/独立数据目录"` 指定源码之外的位置。其他系统位置、迁移、备份和升级见[运行与恢复](docs/运行与恢复.md)。

已有目录不覆盖，移除项目可恢复；新增需求版本不改写旧构建或验证。数据库备份不包含外部项目原件，原件需另行备份。

## 仓库导航

```text
backend/           当前接口、业务与 SQLite 存储
frontend/          当前网页
migrations/        数据库结构迁移
tests/             自动验收
tools/             文档与发布工具
.agents/skills/    项目初始化 Skill、模板及入口
docs/              使用、开发、恢复与历史资料
legacy/demo/       冻结旧 Demo 与模拟输入，供迁移和回归使用
```

fork 后从[开发指南](docs/开发指南.md)开始；项目创建规则和完整操作集中在[初始化 Skill](.agents/skills/fde-project-init/SKILL.md)。旧 Demo 文档已集中到[历史归档](docs/archive/README.md)。

[全部文档](docs/README.md) · [接手状态](docs/接手状态.md) · [版本记录](CHANGELOG.md) · [MIT 许可证](LICENSE)
