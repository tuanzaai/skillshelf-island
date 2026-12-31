# 文档与代码导航

先读[从文件清单到可撤销开关](01-foundation.md)，再用[演示库](../README.md#一分钟试用)观察一次切换。

| 想回答的问题 | 入口 |
| --- | --- |
| 为什么一个文件有多个平台入口 | [目录发现](../skilldesk/discovery.py) → [文件归并](../skilldesk/scan.py) → [展示与筛选](../web/library.js) |
| 预览为什么可能被拒绝 | [本地服务](../server.py) → [状态管理](../skilldesk/catalog.py) → [开关与备份](../skilldesk/switches.py) → [配置格式](../skilldesk/configio.py) |
| 缺少命令和依赖能否直接证明失效 | [依赖提示](../skilldesk/dependencies.py) |
| 哪些数字是记录，哪些是估算 | [使用线索](../skilldesk/activity.py)和[目录估算](../skilldesk/insights.py) |
| 如何复现而不使用个人数据 | [虚构样本](../skilldesk/demo.py)、[编程助手指南](../README-AI.md)和[数据保护](../SECURITY.md) |

这里按可核对的本地运行源码整理。只包含可从归档验证的浏览器端和 Python 服务，未归档的原生外壳及历史开发环境没有重建。
