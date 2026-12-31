# SkillShelf

1.0.0 · macOS 本地浏览器版

**在本机看清 Agent 装了哪些 Skill，确认影响范围后再切换。** 支持管理 Codex、Claude Code、Gemini CLI 的个人技能。项目副本、插件和规则文件可以一起查找。

[演示操作](#一分钟试用) · [文件索引](docs/INDEX.md) · [给编程助手](README-AI.md) · [数据与安全](SECURITY.md)

![虚构演示库，显示平台、文件来源、开关和最近使用线索](docs/assets/overview.png)

## 一分钟试用

建议在 macOS 上使用 Python 3.11 或更高版本。使用 Python 3.9 或 3.10 时，请先在同一环境安装 `tomli`，否则无法解析 Codex 配置。无需安装前端依赖。先启动隔离演示库，打开终端显示的本机地址。

```sh
git clone https://github.com/tuanzaai/skillshelf-island.git
cd skillshelf-island
python3 -B server.py --demo --port 0
```

1. 在「技能库」搜索 `product-prd`。点开详情，看一份文件如何通过多个入口被发现。
2. 在「工作场景」预览「产品与评测」。先点「返回调整」，再点「放弃」清空草稿。重新预览并确认应用到演示库，Codex 会保留两个可管理的个人技能。
3. 在「变更记录」撤销，核对数量恢复。按 Control+C 停止，临时样本会清空。

## 看自己的技能

| 目标 | 从仓库根目录运行 |
| --- | --- |
| 只读扫描，核对来源、规则和重复版本 | `python3 -B server.py --read-only --port 0` |
| 保存标记、管理场景和个人平台开关 | `python3 -B server.py --port 0` |

在「设置」检查项目目录和插件扫描范围。可选的 PyYAML 有助于解析复杂的 YAML 文件头。客户端配置格式与版本会影响可用操作。其他系统尚未验证。

**应用前请看预览。** 应用场景会关闭所选平台中未勾选的可管理个人技能。个人设置可能影响多个项目。应用前会备份配置，检测到外部修改时暂停覆盖。旧会话、同名副本及项目规则可能仍然有效。

## 能看出什么

- **同名与重复**　对照路径、文件内容及配套资源。标记常用、备用或归档只影响本机管理视图。
- **使用线索**　分开查看文件读取和按名称统计的调用。缺少记录时仍可能使用过。
- **目录估算**　比较切换前后技能目录可能占用的上下文。实际模型用量要看客户端回执。

服务只监听本机回环地址。偏好和备份在 `~/Library/Application Support/SkillShelf/`。配置备份可能含凭据，请勿公开。反馈时请使用演示库复现。

## 许可

[tuanzaai](https://github.com/tuanzaai) 独立维护。原创程序采用 [MIT](LICENSE)，原创说明文字采用 [CC BY 4.0](LICENSES/CC-BY-4.0.txt)。[图标许可与署名](NOTICE.md)。
