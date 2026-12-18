# 路线图

## 已完成里程碑

- [DSH 三端分发与插件快照同步][m4]
- [独立 Skill 分发][m3]
- [维护体验与发布可靠性][m2]
- [Codex / Claude Code 多插件目录与分发][m1]

## 当前里程碑

当前无进行中的里程碑，入口见 [TODO][current]。

## Backlog

### 按实际需求扩展其他市场分发入口

DSH 与 StarBridge 收录已完成归档，以下候选仅指其余尚未指定的客户端。

- 价值：让有实际使用需求的其他客户端通过本市场发现和安装独立仓库的插件。
- 启动条件：用户明确目标客户端与安装需求后再确定范围，不预先承诺平台名单。
- 初步思路：优先复用现有 marketplace 格式与独立仓库提供的插件包；能直接复用时仅补充安装入口和说明，确需不同市场清单时再由统一 catalog 生成对应适配文件。
- 待决问题：目标客户端是否支持外部插件来源、能否直接复用现有市场格式，以及必要的市场字段与安装入口。

## 已取消安排

2026-10-13 已明确本仓库仅维护外部市场来源、快照与安装入口，以下旧规划已取消并归档原文，见[已取消规划归档][cancelled]：

- 外部市场与客户端生命周期 / 自动化
- 专属扩展 manifest
- Skills 目录与配置投影
- 跨 Harness 验证矩阵

[m4]: archive/milestone-2026-12-18-21-45-dsh-and-v0.1.0-sync.md
[m3]: archive/milestone-2026-10-13-12-45-standalone-skill-entry.md
[m2]: archive/milestone-2026-10-12-17-59-marketplace-maintenance.md
[m1]: archive/milestone-2026-08-13-codex-claude-multi-plugin-distribution.md
[current]: ../TODO.md
[cancelled]: archive/milestone-2026-10-13-00-00-cancelled-plans.md
