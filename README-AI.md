# 给编程助手的使用说明

在本地源码目录工作，默认用虚构目录验证，不需要个人登录或用户的技能库。

| 任务 | 优先阅读 |
| --- | --- |
| 明确扫描边界和文件身份 | [发现入口](skilldesk/discovery.py)、[扫描](skilldesk/scan.py) |
| 核对平台状态或解释依赖 | [平台控制](skilldesk/switches.py)、[依赖](skilldesk/dependencies.py) |
| 理解预览、备份和恢复 | [目录服务](skilldesk/catalog.py)、[配置读写](skilldesk/configio.py) |
| 使用记录与目录估算 | [本机活动](skilldesk/activity.py)、[估算](skilldesk/insights.py) |
| 看界面如何呈现 | [视图](web/views.js)、[对话框](web/panels.js)、[动作](web/app.js) |

在仓库根目录执行 `python3 -B server.py --demo --port 0`，按[演示步骤](README.md#一分钟试用)检查预览、取消、应用和撤销。需要验证只读行为时加入 `--read-only`。使用终端提供的随机地址，结束后关闭测试进程。

同名条目必须保留各自的文件身份。区分目录可见、个人配置、读取记录与任务完成。不要自动删除、合并、移动真实技能，或为了测试修改客户端配置。复现材料请使用虚构的项目、用户名和路径。

[代码索引](docs/INDEX.md) · [安全反馈说明](SECURITY.md)
