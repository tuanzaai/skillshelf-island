# 文档与文件索引

| 从哪个问题开始 | 推荐入口 |
| --- | --- |
| 想先试，不动自己的配置 | [快速试用](../README.md#快速试用)与[操作指南](guide.md) |
| 想知道最早怎样做出一个可撤销的开关 | [0→1　一个开关究竟改了什么](01-foundation.md) |
| 想了解灵动岛、体检、真实对照、维护副本和使用分析 | [1→10　从切换技能到判断改动是否值得保留](02-evolution.md) |
| 想确认哪些信息保留在本机、什么时候会外发 | [数据、权限与报告问题](../SECURITY.md) |
| 想复核实现、测试和借鉴来源 | [验证清单](verification.md) · [技术参考](references.md) · [作者与许可](../NOTICE.md) |
| 想让编程助手接手 | [模块导航与修改边界](../README-AI.md) |

## 两个阶段的源码

[首版快照](https://github.com/tuanzaai/skillshelf-island/tree/c634da0adda8c6785fd38c9f1a19e15bb8cd5416)来自 1.0.0 的运行资源，能独立启动浏览器核心。那次归档未保留原生外壳源码和测试。阶段记录按可核实的产物撰写，两个提交代表公开整理的两个截面，没有倒填开发时间。

[当前源码](../README.md)包含 1.5.0 build 8 的服务、浏览器界面、macOS 宿主和测试。文中版本号用于定位设计取舍。下表列的是当前树中适合开始阅读的文件。

| 文件组 | 代码 | 可复核的例子 |
| --- | --- | --- |
| 本机服务与权限 | [server.py](../server.py)、[目录和版本](../skilldesk/catalog.py) | [请求来源、演示与真实库隔离](../tests/test_server.py) |
| 发现与分组 | [入口](../skilldesk/discovery.py)、[扫描](../skilldesk/scan.py)、[个人与项目](../web/library.js) | [硬链接、软链接和同名副本](../tests/test_scan.py) |
| 修改与撤销 | [开关](../skilldesk/switches.py)、[格式](../skilldesk/configio.py)、[预览](../web/panels.js) | [配置冲突与恢复](../tests/test_switches.py) |
| 原生入口 | [构建](../macos/build.sh)、[应用](../macos/SkillShelf.swift)、[面板](../macos/Island.swift)、[临时启用](../skilldesk/temporary.py) | [面板交互](../tests/IslandSmoke.swift) |
| 依赖和文件 | [声明](../skilldesk/dependencies.py)、[资源](../skilldesk/resources.py)、[体检](../skilldesk/health.py) | [问题归属](../tests/test_health.py) |
| 对照评测 | [材料](../skilldesk/eval_inputs.py)、[执行与证据](../skilldesk/evaluation.py)、[本机 Codex](../skilldesk/codex_eval.py) | [模拟评测](../tests/test_evaluation.py)、[并发复核](../tests/test_concurrent_review.py) |
| 修改技能 | [选材](../skilldesk/material_routes.py)、[维护](../skilldesk/maintenance.py)、[备份与替换](../skilldesk/upgrade_files.py) | [虚构题目](../tests/material_fixture.py)、[复测与恢复](../tests/test_maintenance.py) |
| 使用与建议 | [读取与调用](../skilldesk/activity.py)、[估算](../skilldesk/insights.py)、[清单](../skilldesk/lifecycle.py)、[呈现](../web/lifecycle.js) | [证据冲突](../tests/test_lifecycle_review.py)、[合成索引](../tests/lifecycle_scale.py) |

公开演示和选材示例只使用虚构文本。品牌图形以通用缩写代替，用户自定义目录和私人规则不随源码分发。原始评测材料、本地构建物、用户配置和依赖特定旧安装包的回退测试均不在仓库中。
