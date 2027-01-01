# 设计与实现参考

以下是开发中查阅过的公开规范和项目。链接供读者复核选择依据。运行时无需下载这些项目，也不会把本机清单发给它们。

| 设计问题 | 参考材料 | 在本项目中的选择 |
| --- | --- | --- |
| 如何区分目录、正文和资料 | [Agent Skills 规范](https://agentskills.io/specification)、[Anthropic Skills](https://github.com/anthropics/skills) | 分开呈现可发现入口、正文读取与附件证据。 |
| 多个客户端共享文件时怎么切换 | [CC Switch](https://github.com/farion1231/cc-switch)、[Toolport](https://github.com/btsouth/toolport) | 预览个人配置差异，保留共享文件、模型设置和项目目录。 |
| 快捷面板放在哪里 | [Not Boring Notch](https://github.com/AllenReder/not-boring-notch)、[Boring Notch](https://github.com/TheBoredTeam/boring.notch) | 依据当前屏幕的可用区域放置 AppKit 面板，同时提供菜单栏入口。 |
| 如何调用用户已有的 Codex | [Codex App Server](https://developers.openai.com/codex/app-server/)、[Noobi.ai](https://github.com/Innate-Labs/Noobi.ai) | 通过本机子进程的标准输入输出核对登录、模型和运行状态。每一批任务先预览再确认。 |
| 怎样保留对照结果 | [Agent Skills 评估指南](https://agentskills.io/skill-creation/evaluating-skills)、[Promptfoo](https://github.com/promptfoo/promptfoo) | 同一道题分别记录首次回答、执行状态、输入快照和人工复核。 |
| 使用次数能说明什么 | [skillusage](https://github.com/lovstudio/skillusage) | 保留平台和证据类型，不把按名调用次数分摊给多个安装位置。 |
| 很久不用的条目怎么处理 | [GitLab 待办](https://docs.gitlab.com/user/todos/)、[skill-usage-stats](https://github.com/cskwork/skill-usage-stats) | 可延后再看、恢复和标记归档。维护清单不会按时间自动关停或清理文件。 |

项目内分发的图标及其许可见[第三方声明](../NOTICE.md)。外部项目的源码、资源和商标仍遵循各自的授权条件。
