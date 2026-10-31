# FDE 个人本机工作台

当前版本：`0.2.0-alpha.4`，SQLite 结构 `0003`。基于 `0.1.0-demo.1` 演示源码建立独立工程，保留个人总体、项目全貌、需求与迭代、固定构建、验证证据和管理动作。

正式模式默认空库。只接入你明确预览、确认的项目目录；演示模式在另一数据目录初始化三个模拟项目。演示项目不是客户批准、上线或效果证据。

[研发接手状态](docs/接手状态.md) · [项目初始化与 Skill](docs/项目初始化规范.md) · [运行与恢复](docs/运行与恢复.md) · [架构决定](docs/架构决定.md) · [验证记录](docs/验证记录.md) · [变更记录](CHANGELOG.md)

## 安装与启动

已验证 macOS、Python 3.12；项目支持 Python 3.11–3.13，其他系统仍需对应实机验证。使用 uv 从锁文件安装：

```sh
uv sync --frozen
uv run --frozen python start.py
```

也可双击 `启动工作台.command`。仅监听 [127.0.0.1:8776](http://127.0.0.1:8776/)。默认端口被占用时加 `--port 其他端口`；不会停止其他服务。

```sh
# 明确指定独立用户数据目录，路径应在源码目录之外
uv run --frozen python start.py --data-dir "/你的用户数据/FDE" --no-browser
uv run --frozen python start.py --data-dir "/你的用户数据/FDE" --stop

# 模拟演示使用独立目录；不接入真实项目
uv run --frozen python start.py --mode demo --no-browser
uv run --frozen python start.py --mode demo --stop
```

macOS 默认位置：`~/Library/Application Support/FDEWorkbench/personal`；演示为相邻 `demo` 目录。Linux 使用 `$XDG_DATA_HOME/FDEWorkbench/personal`，未配置时为 `~/.local/share/FDEWorkbench/personal`；Windows 使用 `%LOCALAPPDATA%/FDEWorkbench/personal`。可通过 `--data-dir` 或 `FDE_WORKBENCH_DATA_DIR` 显式配置。数据库记录模式，拒绝正式和演示混用。

关闭网页不会停止服务。停止使用相同代码目录、数据目录和模式；启动器核对应用身份、进程、运行标识后停止。升级代码前先停止原代码启动的服务。

## 项目与版本

点击“新建项目”，填写已有父目录的完整路径和项目名称，先预览，再按仓库内 [fde-project-init Skill](.agents/skills/fde-project-init/SKILL.md) 的版本化模板初始化，生成 `00合同` 至 `07最终交付` 八个目录，以及 README、AGENTS、FDE项目规范的 Markdown 和 HTML 文档，并接入工作台。预览展示模板版本与生成文件；同名目录拒绝覆盖，已有材料请使用“接入项目”。创建文件失败时保留待重试状态，页面明确提示，不会假称已经全部完成。已有项目不自动补写新规范。

fork 后可直接读取仓库 Skill，使用其 `preview → apply → check` 命令；脚本与页面共用创建服务，不依赖原开发机器的绝对路径或全局 Skill 安装。目录用途、协作规则和可执行模板的修改入口见[项目初始化说明](docs/项目初始化规范.md)。页面执行确定性模板，不需要模型或额外凭据。

“项目管理”中可将项目**移除出当前工作台**；项目原件和全部历史保留，已移除项目不再计入总览和跨项目行动，可从同页“已移除项目”恢复。恢复继续使用原标识与固定版本关系。最后一个项目也可移除；文件输出待重试的项目需先处理待办。移除不删除磁盘目录，不释放该目录的原登记，重新使用时应恢复原项目。

点击顶部“项目管理”查看所有已接入项目，使用“＋ 接入项目”继续添加；接入新项目会保留已有项目。接入窗口支持每行填写一个完整项目路径，一次预览最多 20 个，再勾选确认。已有目录不会重复创建，单个项目失败会显示具体原因，成功项目保持已接入；通过“继续接入其他项目”添加下一批。顶部项目选择器用于在各项目与全局总览之间切换。

保留 `00合同` 至 `07最终交付` 的原目录。预览只读取允许范围的文件名清单；选择来源后读取对应文本。接入登记写 SQLite，不建立另一套可写 JSON 状态。已有旧 JSON 的项目必须经迁移命令导入，不能接入一个空项目掩盖旧状态。

行动有项目归属和完成证据。项目阶段、风险与下一检查点独立记录；新增需求版本不改写旧构建或验证。构建固定需求版本与迭代范围，验证固定具体构建、资料、配置、环境及输出。

项目目录移动后，通过页面“重新定位”先预览再绑定，历史来源不齐全则拒绝绑定。数据库管理记录仍可读取；原件缺失会提示，不自动删除项目。

## 旧 JSON 迁移

先停止旧演示及目标服务；单独保留旧 runtime 和归档。不执行 reset，不把旧 runtime 覆盖到新代码。迁移来源是含 `已接入项目.json` 和 `演示项目` 的旧 runtime 副本：

```sh
uv run --frozen python -m backend migrate preview "/旧副本/runtime"
uv run --frozen python -m backend migrate apply "/旧副本/runtime" --data-dir "/你的用户数据/FDE" --digest "预览输出的digest"
```

旧注册表的绝对路径失效时，按 runtime 副本中的项目目录重新定位；项目另放一处时使用 `--projects-root` 指定其父目录。来源发生变化会拒绝应用，需重新预览。应用先备份目标库，复制原件，在候选库逐字段核对标识、中文、空值、数量与引用，再切换 SQLite。同一批重复导入不重复建项目；失败不改旧原件。

## 保存、备份与升级

SQLite 是正式唯一主存。`exports` 下 JSON 和 Markdown 为带格式版本的阅读稿，不接受直接修改回写。保存时数据库状态、审计与待执行文件操作共同提交；文件导出失败显示“管理状态已保存，文件输出待重试”，使用页面或命令重试。已有不同内容的业务文件绝不覆盖。

```sh
uv run --frozen python -m backend backup --data-dir "/你的用户数据/FDE"
uv run --frozen python -m backend restore --backup "/备份/snapshot-标识" --destination "/尚不存在的恢复目录"
uv run --frozen python -m backend upgrade --check --data-dir "/你的用户数据/FDE"
uv run --frozen python -m backend upgrade --apply --data-dir "/你的用户数据/FDE"
```

备份和升级维护命令要求服务已停止；页面可在进程锁内生成备份。备份包含数据库、托管附件、托管演示及旧数据迁移副本，**外部项目交付原件需另行备份**。恢复必须到新目录并校验清单；不能只看到备份文件就认为恢复已完成。完整操作与故障入口见[运行与恢复](docs/运行与恢复.md)。

alpha.3 起使用结构 `0003`，增加可恢复的项目移除状态；alpha.4 沿用该结构，无需迁移。代码升级继续使用同一数据目录；`0002` 等已知旧结构需显式升级，未来或未知结构拒绝写入，不静默重建。

## 工程与检查

```sh
uv run --frozen python -m unittest discover -s tests -p 'test_*.py' -v
uv run --frozen ruff check .
uv run --frozen python tools/render_docs.py
```

源码结构：`backend` 为接口、应用、业务与存储分层；`frontend` 沿用原网页；`migrations` 保存 Alembic 脚本；`app` 保留旧演示适配与基线回归；`演示输入` 为冻结模拟材料。Git 和发布源码包排除数据库、runtime、附件、备份、日志、缓存与密钥。无远端仓库、未推送、未公网部署。

文档默认 Markdown 正文源、HTML 阅读稿；仅明确要求时导出 PDF 或 Word。AI 模型调用、候选人工确认、真实客户系统与多人协作不在此版本的已验证能力内，后续见[接手状态](docs/接手状态.md)。
