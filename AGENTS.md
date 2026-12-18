# AGENTS.md

开始或继续项目任务前读取 [TODO.md](TODO.md) 当前里程碑；涉及未来安排时再读[路线图](docs/roadmap.md)。

## 按改动类型阅读

| 改动 | 先读 |
| --- | --- |
| 公开定位、插件选择或安装说明 | [README.md](README.md) 与[中文 README](README.zh-CN.md) |
| 文档结构、入口或所有权 | [文档索引](docs/index.md) |
| catalog、展示快照、生成器或平台适配 | [架构总览](docs/tech/architecture.md) |
| 收录更新、检查流程、客户端迁移或回退 | [维护指南](docs/maintenance.md) |

## 项目边界

- 本仓库只维护外部插件市场，不恢复旧本地插件；技能、manifest、版本与源码在各自独立仓库维护，改动前先切到对应仓库并读取其 `AGENTS.md`。
- [`plugin-catalog.json`](plugin-catalog.json) 是来源与收录快照的唯一维护入口；三端目录（`.agents/plugins/marketplace.json`、`.claude-plugin/marketplace.json`、`dsh/index.json`）由 `scripts/sync_plugin_metadata.py` 生成，不手改生成物，不在此修改外部插件版本；平台专属字段只进入对应适配层。
- 独立仓库发布后按[维护指南](docs/maintenance.md)先预览再回填快照；未发布联调仅用 `--local-plugin` 本地覆盖验证。
- 修改公开内容导致与 README 已有内容产生冲突时，仅同步修正 `README.md` 和 `README.zh-CN.md` 中受影响的已有内容，使其与公共事实对齐；无冲突不顺带修改。未经用户明确授权，不新增内容；删除任何 README 现有内容前须征得用户同意。
- 本次改动产生值得补充或调整的 README 内容时，主动沿用现有章节、格式和语气提出具体修改草案，说明位置与理由，并询问是否同步更新双语 README；确认前不写入，不仅等待用户提出要求。
- 交付执行[维护指南](docs/maintenance.md#3-执行本地交付检查)中的本地检查；涉及外部收录内容时显式执行 `python3 scripts/check_codex_install.py --all --check-external`。
- 修改真实客户端配置、更新日常安装与推送须获用户明确授权。
