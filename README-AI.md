# SkillShelf Island 给编程助手的说明

这个仓库同时包含 Python 本机服务、原生 JavaScript 页面和 macOS 宿主。请先用虚构目录复现，避免把操作者的技能、配置、登录信息和任务内容带入测试。

## 复现问题

在仓库根目录执行 `python3 -B server.py --demo --port 0`，使用进程打印的回环地址。若需要演示禁用写入，加入 `--read-only`。停止自己启动的服务即可重置样本。

| 要定位的现象 | 从哪里追踪 |
| --- | --- |
| 少了一份、重复出现、归到了别的平台 | [入口发现](skilldesk/discovery.py) → [文件身份](skilldesk/scan.py) → [前端分组](web/library.js) |
| 关闭、临时启用或恢复后不符合预期 | [个人开关](skilldesk/switches.py) → [配置格式](skilldesk/configio.py) → [临时记录](skilldesk/temporary.py) → [客户端核对](skilldesk/verify.py) |
| 面板与完整窗口不同步 | [AppKit 宿主](macos/SkillShelf.swift) → [窗口定位](macos/Island.swift) → [快捷页](web/island.js) → [传输层](web/transport.js) → [服务](server.py) |
| 体检误报、统计不明、清单建议不符 | [引用与资源](skilldesk/resources.py)、[体检](skilldesk/health.py)、[记录](skilldesk/activity.py)、[生命周期](skilldesk/lifecycle.py) |
| 对照材料、复核、替换前验证 | [输入](skilldesk/eval_inputs.py) → [选材](skilldesk/material_routes.py) → [执行](skilldesk/evaluation.py) → [副本](skilldesk/maintenance.py) → [写入](skilldesk/upgrade_files.py) |

## 保留的行为边界

- 同名和同文件要分别处理。平台个人设置、客户端清单、实际读取和任务效果分别核对。不要按名称自动合并或删除。
- 写操作需核对目标和当前版本，保留预览、冲突检查、备份和撤销。原始技能、脚本和附件不应因演示被修改。
- 在[模拟服务](tests/evaluation_host.py)验证请求和响应。真实评测、续跑及改写都会涉及数据外发和额度，须由操作者核对材料并确认。不要尝试用 API Key 替补。
- 保留每个任务的首次回答、实际模型、输入证据、未完成状态和人工判断。不要把未发送、未读到或用量未知填成零。
- 按[验证清单](docs/verification.md)选择测试。汇报时分开写模拟验证、已安装客户端验证和真实模型结果。对未执行的步骤保留说明。

[文档索引](docs/INDEX.md) · [安全说明](SECURITY.md) · [授权范围](NOTICE.md)
