# 市场维护指南

本文面向维护者，说明如何更新外部插件收录和验证结果。数据来源、字段约束与脚本关系见[架构总览](tech/architecture.md)；首次安装见 [README](../README.md)。以下 Python 命令均在本仓库根目录运行。

## 更新已有插件

准备：目标插件已在其独立仓库完成内容修改、相关验证和发布。先读取该仓库的 `AGENTS.md`；插件版本以独立仓库双端 manifest 为准，本市场不修改插件版本或外部 manifest。

### 1. 预览并回填收录快照

以下以 `agent-docs-maintainer` 为例。第一条只预览；确认差异属于目标更新后，第二条写入 catalog、两份 marketplace 和 DSH 索引：

```bash
python3 scripts/sync_plugin_metadata.py --fetch-external --plugin agent-docs-maintainer
python3 scripts/sync_plugin_metadata.py --fetch-external --plugin agent-docs-maintainer --write
```

`--plugin` 可重复以选择多个插件；省略选择或传 `--all` 时处理全部插件。选择单个插件仍保留兄弟市场条目。没有外部更新、只需根据已编辑的 catalog 重新生成市场时运行：

```bash
python3 scripts/sync_plugin_metadata.py --write
```

已登记 DSH 的插件会从所选远端 `repo/ref` 的同一 checkout 读取 `package.json` 和完整 Git SHA，成套准备包版本、commit、`engines.dsh` 及包的展示字段。包名须与市场登记一致，包版本须与同一 checkout 的双端 manifest 一致，兼容范围须为非空字符串；缺失声明不会默认放宽为 `*`。未登记 DSH 的插件不要求提供该文件，也不会自动加入 DSH 市场。本地尚未推送的声明不会进入远端快照。

已登记 `platforms.antigravity` 的插件在 `--fetch-external` 与 `--check-external` 中会顺带核对外部 Antigravity manifest 的身份、版本、描述、仓库地址与 `logo` 路径；Antigravity 当前不支持第三方自定义市场，不会生成额外的市场索引文件。

预览先列出版本、commit、兼容范围、技能增删与字段变化，再输出 JSON diff。已有发布记录按以下规则保留：

- **同版本、同来源、同兼容范围：** 保留原记录及发布时间，允许更新插件级展示快照。
- **新版本：** 追加独立记录，各历史版本保留自己的兼容范围和时间；没有可靠发布时间时，只展示候选，不加入可安装索引。
- **同版本换 commit／来源路径：** 输出 `PENDING` 冲突，禁止覆盖历史记录。先在独立仓库发布新版本，不通过修改旧记录绕过冲突。
- **固定提交与旧记录的版本／范围不符：** 外部检查失败，先核对已有收录事实，不自动用最新分支修正历史。

只要选中插件存在待补事项，整次 `--write` 都会在写文件前拒绝，避免只更新双端版本或展示、却遗漏 DSH 发布记录。预览仍可查看候选差异，但不能把它当作已可发布的快照。

#### 为新版本补充发布时间

新版本的时间从维护者已核实的发布事件取得，例如实际推送成功记录或与该 commit 对应的正式发布记录；不把提交时间、tag 创建时间或本机当前时间当成发布时间。脚本不自动查询 GitHub／npm 的发布时间；没有输入时明确提示待补。

通过 `--release-info /absolute/path/to/release-info.json` 提供 JSON，结构如下。占位值仅用于说明，必须替换为实际插件 ID、版本、40 位 SHA、Unix 秒整数和可追溯的证据地址或记录引用，不能原样执行：

```json
{
  "releases": [
    {
      "plugin": "<plugin-id>",
      "version": "<published-version>",
      "commit": "<full-40-character-sha>",
      "publishTimestamp": "<replace-with-verified-Unix-seconds-integer>",
      "publishEvidence": "<publication-record-URL-or-reference>"
    }
  ]
}
```

```bash
python3 scripts/sync_plugin_metadata.py --fetch-external --plugin starbridge \
  --release-info /absolute/path/to/release-info.json
# 确认预览完整且差异符合预期后，重复相同命令并添加 --write。
```

证据由维护者核实；脚本只检查格式、非未来的正整数时间，以及插件／版本／commit 与本次候选的精确绑定，不声称已独立核实证据内容。重复记录、未选中或已过时 commit 的输入会报错。`publishEvidence` 保存在 catalog，不输出为 DSH 索引字段；已存在记录不会因新输入而改写时间或证据。旧记录未保存证据的，不虚构补齐。

#### 自动拉取正式 GitHub Release 并汇总同步

当独立插件仓库已在远端 `main` 发布正式 GitHub Release（`vX.Y.Z`，非 Draft／Prerelease，且 tag 与远端 `main` 指向同一完整 SHA）时，可直接使用集中同步脚本自动组装 `release-info` 并预览或回填全部就绪插件：

```bash
python3 scripts/sync_published_releases.py
python3 scripts/sync_published_releases.py --write --verify
```

`--plugin <id>` 可只指定单个或多个目标（指定目标缺少正式 Release 或与远端 `main` 不一致时直接报错；全量扫描模式则会跳过尚未发布 Release 的兄弟插件，不阻塞其余已就绪插件同步）。

云端由本仓库的 [sync-external-releases.yml](../.github/workflows/sync-external-releases.yml) 统一执行（支持每日定时巡检与手动 `workflow_dispatch`，无需在各独立插件仓库配置跨仓 PAT）：工作流使用本仓库内置 `GITHUB_TOKEN`（需仓库 Actions 设置开启允许创建 PR）在写入前后复核上游 `main` SHA、运行全套交付检查，并在单个滚动分支 `automation/sync-external-releases` 上创建或更新聚合同步 PR；若该分支包含人工补充提交（如同步调整 README 或测试），脚本拒绝强推覆盖。

同步命令退出码：`0` 表示检查通过或预览可应用，`2` 表示预览存在待补／冲突；元数据校验失败或 `--write` 遇到待补时返回 `1`，在写入前拒绝。命令行参数用法错误由 argparse 返回 `2`；写入阶段的文件系统错误与恢复边界见下面的生成过程。

默认离线检查与显式外部回填的区别、保留字段及失败恢复方式见[生成过程](tech/architecture.md#数据来源与生成过程)。不要手改生成物。

### 2. 同步公开入口

核对外部来源、版本、完整技能清单和展示快照是否符合这次发布；仅在变化与 README 已有内容冲突时同步修正已有表述；不得擅自新增内容，任何删除均须先征得用户同意。具体用法和示例在独立仓库维护。两端来源应指向同一仓库和 `ref`，插件网站链接指向独立仓库。

插件使用说明、设计与审查继续链接到对应独立仓库。当前市场不保留旧插件兼容包或别名，不恢复本地技能副本。

### 3. 执行本地交付检查

```bash
python3 scripts/sync_plugin_metadata.py
python3 scripts/check_codex_install.py --all
python3 scripts/check_markdown_links.py
python3 -m unittest discover -s tests -p "test_*.py" -v
git diff --check
```

这些命令成功退出时返回 `0`。安装检查失败返回 `1`，诊断指出市场路径、插件 ID 和字段。另行核对改动的 HTML 链接、页内锚点、正式翻译章节和 Mermaid 图；现有链接脚本不能覆盖这些内容。沿用已有测试，未经用户授权不新增测试。

涉及外部收录内容时，再显式检查实际包：

```bash
python3 scripts/check_codex_install.py --all --check-external
```

检查使用临时 clone，完成后清理，不修改日常安装、不调用模型。离线、外部包与客户端检查的覆盖区别见[检查边界](tech/architecture.md#检查能够证明什么)。

### 4. 发布市场并核对远端

只有用户明确要求时才提交和推送本市场，暂存范围限于本轮相关文件。推送后检查已发布入口：

```bash
python3 scripts/check_codex_install.py --remote --all --check-external
```

远端模式从 catalog 的市场仓库地址克隆默认分支。需要检查指定分支或 tag 时使用 `--remote --ref <branch-or-tag>`；`--ref` 不能单独使用。此命令验证远端 checkout 的安装契约，不代表未发布本地修改或真实客户端操作已通过。

## 新增收录

先在独立仓库建立可分发插件，再按 [catalog 契约](tech/architecture.md#catalog-契约)添加唯一 ID、GitHub 来源、收录字段、完整技能清单和双端平台配置。需要 Codex 安装前详情时启用 `platforms.codex.marketplaceMetadata: true`，然后预览实际 manifest 回填，避免手工编写第二套展示文案。

生成三端目录，核对 catalog 中的插件选择和安装来源，执行上述本地与外部包检查，核对本市场声明的来源、版本与技能入口。客户端展示和安装结果用于补充确认分发入口可用，不追加客户端完整生命周期验证门槛。

## 选择检查目标

安装检查默认覆盖全部插件，也支持单个或多个目标：

```bash
python3 scripts/check_codex_install.py --plugin agent-dev-standards
python3 scripts/check_codex_install.py --plugin agent-docs-maintainer --plugin agent-task-resume
```

选定目标只缩小逐插件检查范围，市场顶层身份和完整条目集合仍须正确。提交市场变更前执行全市场检查，避免只验证目标插件而遗漏兄弟条目。

## 客户端更新与旧安装迁移

市场发布后，用户在客户端刷新 `laxpud-vibekits`，再安装或更新需要的插件。市场快照更新不会自动完成日常安装更新。

| 旧插件 ID | 当前插件 ID |
| --- | --- |
| `project-docs` | `agent-docs-maintainer` |
| `task-continuation` | `agent-task-resume` |
| `code-quality`、`python-project` | `agent-dev-standards` |

先安装并确认新插件可用，再禁用或卸载对应旧插件，避免重复技能。Skill ID 保持不变，显式调用时使用新插件前缀；具体调用方式与示例见对应独立仓库的技能说明。具体刷新与管理操作参照 [Codex 官方插件说明](https://learn.chatgpt.com/docs/plugins)和 [Claude Code 官方插件管理说明](https://code.claude.com/docs/en/discover-plugins)。

本市场交付检查聚焦插件来源、收录快照、包内技能入口及安装更新说明。客户端负责执行刷新、安装、更新和已安装插件管理；启停、本地降级、客户端安装隔离和失败恢复不作为本市场交付门槛。日常配置修改只在当前任务明确授权的范围内执行。

旧同仓库 E2E、临时发布分支与日常晋级工具已移除，不作为市场维护工作恢复。客户端生命周期验证及其自动化规划已取消，原范围见[路线图](roadmap.md#已取消安排)。

## 回退与常见失败

- **生成物与 catalog 不一致：** 检查 catalog 修改是否正确，再用 `--write` 重新生成。不要通过手改 marketplace 消除报错。
- **外部拉取失败或双端版本不一致：** 检查来源、网络和独立仓库发布状态；外部回填在候选校验通过前不写本地文件。
- **外部检查报告版本或技能入口变化：** 核对独立仓库是否已发布新内容；按预览流程更新收录快照，不降低校验条件。
- **客户端显示或加载异常：** 检查市场是否刷新、目标插件是否安装并启用，以及当前会话是否已加载新技能。静态检查通过不能替代该环节。
- **需要回退市场收录：** 恢复对应 catalog 修改，重新生成两份 marketplace，执行同样的交付检查。
- **需要回退插件内容或已安装版本：** 插件内容在独立仓库处理；恢复旧内容后发布更高版本按正常收录更新维护。已安装版本的恢复由客户端处理，本市场不实现本地降级；恢复市场快照不会自动恢复客户端已安装内容。

## 三端收录与发布前本地检查

StarBridge 的未提交实现可通过本地覆盖验收；其他插件仍按 catalog 的远端来源检查：

```bash
python3 scripts/sync_plugin_metadata.py
python3 scripts/check_codex_install.py --all --check-external --local-plugin starbridge=/absolute/path/to/StarBridge
```

本地覆盖只影响验证输入，不改 catalog 来源，不写日常客户端配置。发布前不使用 `--fetch-external --plugin starbridge --write` 从旧远端覆盖新的本地快照。默认的 `--all --check-external` 仍检查实际远端，未发布时可能报告 StarBridge 缺少 manifest；应如实记录该边界。

DSH bundle 在 StarBridge 根目录通过 `npm pack --ignore-scripts` 生成，用 `dsh plugin --profile <isolated-profile> add /absolute/path/to/package.tgz` 安装。实际 MCP 和 Skill 验证在 StarBridge 维护，市场脚本不启动模型。StarBridge 与三个 Agent 插件的 DSH 索引使用各自仓库的真实 Git commit。后续未发布改动仍可按相同机制使用本地覆盖检查：

```bash
python3 scripts/check_codex_install.py --all --check-external \
  --local-plugin agent-dev-standards=/absolute/path/to/agent-dev-standards \
  --local-plugin agent-docs-maintainer=/absolute/path/to/agent-docs-maintainer \
  --local-plugin agent-task-resume=/absolute/path/to/agent-task-resume
```

该命令对三个 Agent 插件使用本地覆盖，对 StarBridge 仍检查远端；不把本地结果描述成已发布或安装成功。本地覆盖只检查当前目录的包声明，不 checkout 或核对该插件的历史固定提交；正式发布前仍须运行不带覆盖的外部检查。

获得发布授权后，先发布独立插件，再按上面的预览流程生成 DSH 新版本记录，提供绑定该 commit 的可靠发布时间及证据，确认没有待补项后写入三端目录并检查。当前索引地址为 https://raw.githubusercontent.com/Laxpud/my-awesome-vibekits/main/dsh/index.json，可在 DSH 的实验性 Custom plugin indexes 中添加该地址。StarBridge 的既有发布已验证 Git 来源安装，使用 GitHub Raw 提供索引，不启用 Pages 或发布 npm／PyPI 包；后续提交、推送或发布仍需用户明确授权。

[返回文档索引](index.md) · [架构总览](tech/architecture.md)
