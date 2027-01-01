# SkillShelf Island

**在 Mac 上管理 Codex、Claude Code 和 Gemini CLI 的 Skill。** 把每天要用的技能存成场景，在屏幕顶部切换。碰到重名、失效或很久没用的技能，点开就能看路径、依赖和使用记录。

**1.5.0 · macOS 13+**　[快速试用](#快速试用) · [灵动岛与菜单栏](#灵动岛与菜单栏) · [操作指南](docs/guide.md) · [文档索引](docs/INDEX.md) · [给编程助手](README-AI.md)

![虚构演示库中的个人技能与三个客户端的开关](docs/assets/overview.png)

## 快速试用

推荐 Python 3.11 或更高版本。Python 3.9、3.10 需要在同一解释器中安装 `tomli` 才能解析 Codex 配置。前端无需安装依赖。

```sh
git clone https://github.com/tuanzaai/skillshelf-island.git
cd skillshelf-island
python3 -B server.py --demo --port 0
```

打开终端显示的本机地址。演示库使用临时文件，不需要客户端账号。按 Control+C 停止服务，演示改动随之清空。

1. 在「工作场景」预览 **产品与评测**，查看应用后保留的两项和准备关闭的条目。
2. 确认应用到演示库。回到「技能库」，Codex 个人启用数从 **9 变为 2**，另两个平台保持原值。在「变更记录」撤销后，数字恢复为 9。
3. 打开「使用分析 → 维护清单」。点「访谈整理」的「查看体检」，找到失效的引用。再点「产品 PRD」的「对比同名」，核对个人版与项目版的路径。

## 灵动岛与菜单栏

用 Xcode Command Line Tools 在本机编译。下面的命令以演示模式启动原生应用。

```sh
bash macos/build.sh
"dist/SkillShelf Island.app/Contents/MacOS/SkillShelf" --demo
```

按 **Control + Option + K** 呼出面板，用 **⌘K** 搜索，按 **Esc** 收起。没有刘海的显示器可从菜单栏进入。临时启用会列出需要一起打开的依赖，用完后点「结束临时使用」预览恢复。收起面板时开关保持原状。

<img src="docs/assets/island.png" width="404" alt="演示库的快捷面板，可切换场景、临时启用、体检和查看维护清单">

原生外壳优先使用 `/usr/bin/python3`。若它低于 3.11，请确认该解释器能导入 `tomli`。构建脚本在本机签名。退出演示后，双击构建出的应用即可打开本机库。

## 看自己的技能

| 想做什么 | 从仓库根目录启动 |
| --- | --- |
| 只读核对技能、项目副本、插件和规则 | `python3 -B server.py --read-only --port 0` |
| 保存场景、管理个人开关与本机标记 | `python3 -B server.py --port 0` |

在「设置」检查扫描位置。**应用场景会关闭目标平台上未选中的可管理个人技能。** 预览时请核对写入位置和同名入口。个人配置可能影响多个项目，旧会话和独立副本仍可能可用。关闭入口不会撤销本地文件的读取权限。

## 判断一个 Skill 还值不值得留

| 问题 | 从哪里看 |
| --- | --- |
| 还有谁在用 | 「使用分析」区分 Codex 的正文读取、资料读取和 Claude Code 的按名调用。没有记录时保留未知。 |
| 为什么突然用不了 | 「Skill 体检」定位失效路径、缺少的命令和依赖。静态检查不会运行技能脚本。 |
| 换模型后还有帮助吗 | 「Codex 评测」对比同题、同模型、有无技能时的首份回答。核对模型、材料和可比条件后由人判断。 |
| 改动是否值得保留 | 在「维护副本」逐题选择附件、编辑正文和复测。替换个人入口需要单独确认并备份。 |

![维护清单把待修复问题、同名对比和可恢复的本机标记放在一起](docs/assets/queue.png)

目录 Token 是估算。评测用量只统计有回执的任务，不能据此推算日常账单。标记备用、归档或稍后再看都不会删除文件或关闭入口。

**数据与额度**　盘点和体检在本机完成。真实评测与改写需连接已登录的 Codex，确认后会把预览中的材料发给 OpenAI，可能消耗 ChatGPT 额度。演示库只预览。请先读[数据与安全说明](SECURITY.md)，再决定是否发送。

## 许可

[tuanzaai](https://github.com/tuanzaai) 独立维护。原创程序采用 [MIT](LICENSE)，原创说明文字采用 [CC BY 4.0](LICENSES/CC-BY-4.0.txt)。[图标及第三方声明](NOTICE.md) · [验证方法](docs/verification.md)
