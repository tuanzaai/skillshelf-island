"""Isolated, reset-on-exit sample library for testing switches without touching a real agent."""
import json
import os
import time
from pathlib import Path

from .catalog import Catalog


def create_demo(root, read_only=False):
    home = Path(root) / "sample-home"

    def write(name, body):
        file = home / name
        file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        file.write_text(body, "utf-8")
        return file

    rows = [
        ("product-prd", "产品 PRD", "梳理产品目标和用户需求，输出可验收的产品需求文档。", "shared"),
        ("model-eval", "模型评测", "建立评测用例、比较模型输出并整理评测报告。", "shared"),
        ("ai-headline-guide", "标题助手", "根据文章和渠道生成标题，保留原文的核心切口。", "shared"),
        ("review-notes", "访谈整理", "提取用户访谈里的观点和原话，整理为主题卡片。", "codex"),
        ("user-interviews", "访谈分析", "提取用户访谈里的观点和原话，整理为主题卡片。", "gemini"),
        ("archive", "资料归档", "将参考资料按项目分类，写入归档目录。", "shared"),
        ("archive", "资料归档", "按项目和时间整理资料，并保留原文件索引。", "claude"),
        ("browser-pilot", "浏览器助手", "在本地浏览器中核对页面并记录界面问题。", "codex"),
        ("browser-pilot", "浏览器助手", "在本地浏览器中核对页面并记录界面问题。", "claude"),
        ("lark-doc", "飞书文档", "查找和整理飞书文档。", "shared"),
        ("lark-shared", "飞书共享规则", "检查登录和授权问题。", "shared"),
        ("lark-drive", "飞书云盘", "查看飞书云盘里的文件。", "shared"),
        ("lark-sheets", "飞书表格", "检查工作表和字段。", "shared"),
        ("roadmap", "路线图", "为产品版本划分里程碑和验收目标。", "project"),
        ("review-kit", "审查清单", "汇总项目审查项。", "plugin"),
    ]
    folders = {"shared": ".agents/skills", "codex": ".codex/skills", "claude": ".claude/skills",
               "gemini": ".gemini/skills", "project": "Projects/Workbench/.codex/skills",
               "plugin": ".codex/plugins/cache/example/work/1.0/skills"}
    for day, (key, label, purpose, where) in enumerate(rows):
        folder = f"{folders[where]}/{key}"
        version = "1.2" if where == "claude" and key == "archive" else "1.0"
        missing = "\n请运行 ~/.codex/skills/archive/scripts/index.py" if key == "archive" and where == "shared" else ""
        required = '  requires:\n    skills: ["lark-shared"]\n' if key == "lark-doc" else ""
        path = write(folder + "/SKILL.md",
                     f'---\nname: {key}\ndescription: {purpose}\nmetadata:\n  version: "{version}"\n'
                     f'  author: SkillShelf Demo\n{required}---\n\n# {label}\n\n{purpose}\n{missing}\n\n这是用于预览的虚构技能。\n')
        write(folder + "/agents/openai.yaml", f'interface:\n  display_name: "{label}"\n')
        stamp = time.time() - 86400 * (day + 1)
        os.utime(path, (stamp, stamp))
    for key in ("product-prd", "model-eval", "lark-doc"):
        (home / ".claude/skills" / key).symlink_to(home / ".agents/skills" / key, target_is_directory=True)
    write(".codex/config.toml", '[[skills.config]]\npath = ' +
          json.dumps(str(home / ".agents/skills/archive/SKILL.md")) + '\nenabled = false\n')
    write(".gemini/settings.json", '{"skills":{"disabled":["ai-headline-guide"]}}')
    write(".claude/settings.json", '{"skillOverrides":{"browser-pilot":"user-invocable-only"}}')
    write(".claude.json", json.dumps({"skillUsage": {
        name: {"usageCount": num, "lastUsedAt": int((time.time() - ago*86400)*1000)}
        for name, num, ago in [("product-prd", 14, 0), ("model-eval", 7, 1),
                               ("lark-doc", 24, 5), ("browser-pilot", 3, 47)]}}))
    write("Projects/Workbench/AGENTS.md", "# 项目协作\n\n先列计划，再实现。每个改动都带测试。\n")
    write("Projects/Workbench/GEMINI.md", "# 项目说明\n\n界面文案使用中文。\n")
    write(".claude/CLAUDE.md", "# 全局规则\n\n不要提交个人凭据。\n")
    library = Catalog(home, Path(root) / "sample-data", demo=True, read_only=read_only)
    library.settings.update(projects=[str(home / "Projects")], plugins=True)
    return library
