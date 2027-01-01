"""Find skill entry points and instruction files in explicitly scoped locations."""
import os
import sys
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from typing import Tuple


# Direct entry points, not predictions of every client that may import them.
_USER_ROOTS = {
    ".agents/skills": ("codex", "gemini"),
    ".codex/skills": ("codex",),
    ".claude/skills": ("claude",),
    ".gemini/skills": ("gemini",),
    ".gemini/config/skills": ("antigravity",),
    ".gemini/antigravity/skills": ("antigravity",),
    ".cursor/skills": ("cursor",),
    ".grok/skills": ("grok",),
    ".codebuddy/skills": ("codebuddy",),
    ".workbuddy/skills": ("workbuddy",),
    ".workbuddy-ai/skills": ("workbuddy",),
    ".copilot/skills": ("copilot",),
    ".config/opencode/skills": ("opencode",),
    "Library/Application Support/Tabbit/LocalAgent/skills": ("tabbit",),
    "Library/Application Support/CherryStudio/Data/Skills": ("cherry",),
}
_SYSTEM_ROOTS = {
    ".codex/skills/.system": "codex",
    ".cursor/skills-cursor": "cursor",
    ".grok/managed-skills": "grok",
    ".gemini/antigravity/builtin": "antigravity",
    ".gemini/antigravity-cli/builtin": "antigravity",
    ".local/lib/node_modules/@google/gemini-cli/bundle/builtin": "gemini",
}
_PLUGIN_ROOTS = {
    ".codex/plugins/cache": "codex",
    ".claude/plugins/cache": "claude",
    ".cursor/plugins": "cursor",
    ".grok/installed-plugins": "grok",
    ".gemini/config/plugins": "antigravity",
    ".gemini/extensions": "gemini",
    ".codebuddy/plugins/cache": "codebuddy",
    ".workbuddy/plugins/cache": "workbuddy",
    ".workbuddy-ai/plugins/cache": "workbuddy",
}
_MARKET_ROOTS = {
    ".codex/plugins/marketplaces": "codex",
    ".claude/plugins/marketplaces": "claude",
    ".grok/marketplace-cache": "grok",
    ".codebuddy/plugins/marketplaces": "codebuddy",
    ".workbuddy/plugins/marketplaces": "workbuddy",
    ".workbuddy-ai/plugins/marketplaces": "workbuddy",
}
_PROJECT_ROOTS = {
    ".agents": ("codex", "gemini", "antigravity"),
    ".agent": ("antigravity",),
    ".codex": ("codex",),
    ".claude": ("claude",),
    ".gemini": ("gemini",),
    ".cursor": ("cursor",),
    ".grok": ("grok",),
    ".workbuddy": ("workbuddy",),
    ".workbuddy-ai": ("workbuddy",),
    ".codebuddy": ("codebuddy",),
    ".opencode": ("opencode",),
    ".github": ("copilot",),
    ".copilot": ("copilot",),
    ".mewcode": ("mewcode",),
}
_RULE_FILES = {
    "agents.md": ("codex",),
    "agents.override.md": ("codex",),
    "agent.md": (),  # Non-standard name; no automatic-loading claim.
    "claude.md": ("claude",),
    "claude.local.md": ("claude",),
    "gemini.md": ("gemini",),
    "copilot-instructions.md": ("copilot",),
    "codebuddy.md": ("codebuddy",),
}
_SKILL_FILES = {"skill.md", "skill.md.disabled"}
_PRIVATE = {
    ".aws", ".ssh", ".gnupg", ".kube", ".azure", ".secrets", ".password-store",
    ".keychain", ".git", "keychains", "cookies", "sessions", "archived_sessions",
    "conversations", "chats", "credentials", "secrets", "密码备份",
}
_SKIP = _PRIVATE | {
    "node_modules", "__pycache__", "venv", "env", "site-packages", "dist", "build",
    "vendor", "pods", "target", "bower_components", "coverage", "deriveddata",
    "__macosx", "library", "logs", "tmp", "history", "cache", "caches", "backups",
}
_NO_DESCENT = {"references", "scripts", "assets", "templates", "evals", "examples"}
_RESOURCE_ROOT = Path("/Applications/Orca.app/Contents/Resources/native-chat-visuals/skills")
MAX_DIRECTORIES = 80000
MAX_PER_DIRECTORY = 12000
MAX_WARNINGS = 80


@dataclass(frozen=True)
class Candidate:
    path: Path
    scope: str
    agents: Tuple[str, ...]
    project: str = ""
    kind: str = "skill"
    conflict: bool = False


def _is_under(path, root):
    return path == root or root in path.parents


def _is_local_mac_home(home):
    # A demo can redirect HOME. Use the OS account record, never that environment
    # variable, to decide if this is the live account's own application bundle.
    if sys.platform != "darwin":
        return False
    import pwd
    try:
        return home == Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
    except (KeyError, OSError):
        return False


def _private(path):
    parts = [p.casefold() for p in path.parts]
    # "conversations" is both a real Antigravity skill and a directory with
    # private chats. Permit the exact skill entry, not arbitrary chat folders.
    if (len(parts) >= 6 and parts[-1] in _SKILL_FILES
            and parts[-4:-1] == ["builtin", "skills", "conversations"]
            and parts[-5] in ("antigravity", "antigravity-cli") and parts[-6] == ".gemini"):
        parts = parts[:-2]
    return any(p in _PRIVATE for p in parts) or any(
        host in (".claude", ".codex", ".gemini") and sub in ("projects", "memories", "tmp")
        for host, sub in zip(parts, parts[1:])
    )


class Discovery:
    """A bounded read-only walk. Symlinks are resolved per entry, not per name."""

    def __init__(self, home, projects=(), include_plugins=True, include_market=False):
        self.home = Path(home).expanduser().resolve()
        self.include_plugins = include_plugins
        self.include_market = include_market
        self.warnings = []
        self.missed_skills = []
        self.directories = 0
        self.projects = []
        self.roots = [self.home]
        if _is_local_mac_home(self.home):
            self.roots.append(_RESOURCE_ROOT)
        if isinstance(projects, (str, os.PathLike)):
            projects = [projects]
        for raw in projects or ():
            try:
                base = Path(raw).expanduser().resolve(strict=True)
                if (not base.is_dir() or _is_under(self.home, base) or _private(base)
                        or base in (Path("/tmp").resolve(), Path("/Applications"), self.home / "Library")):
                    self.warn(f"已跳过范围过大或私密的目录：{base}")
                    continue
            except (OSError, RuntimeError, ValueError, TypeError):
                self.warn(f"项目目录不可访问：{str(raw)[:220]}")
                continue
            if base not in self.projects:
                self.projects.append(base)
                self.roots.append(base)

    def warn(self, message):
        if len(self.warnings) < MAX_WARNINGS:
            self.warnings.append(str(message)[:400])
        elif len(self.warnings) == MAX_WARNINGS:
            self.warnings.append("还有更多扫描提示，请缩小扫描范围后重试。")

    def missed(self, candidate, code):
        """Keep a separate, bounded list for entries without a readable manifest."""
        if candidate.kind != "skill" or len(self.missed_skills) >= MAX_WARNINGS:
            return
        path = candidate.path
        self.missed_skills.append({
            "scope": candidate.scope, "agents": list(candidate.agents), "code": code,
            "path": str(path), "name": path.parent.name if path.name.casefold() in _SKILL_FILES else path.name,
        })

    def _missed_directory(self, path, root, scope, agents, code):
        if scope == "project":
            guess = _project_entry(root, path / "SKILL.md", False)
            scope, agents = guess.scope, guess.agents
        self.missed(Candidate(path, scope, agents), code)

    def resolve(self, path, *, optional=False):
        """Reject loops, secret directories, and links escaping allowed locations."""
        try:
            target = path.resolve(strict=True)
        except (RuntimeError, OSError, ValueError):
            if not optional or path.is_symlink():
                self.warn(f"链接失效或路径不可访问：{path}")
            return None
        if _private(target) or not any(_is_under(target, root) for root in self.roots):
            self.warn(f"已跳过范围外或私密的路径：{path}")
            return None
        return target

    def files(self):
        for scope, locations in (("user", _USER_ROOTS), ("system", _SYSTEM_ROOTS)):
            for relative, agents in locations.items():
                if isinstance(agents, str):
                    agents = (agents,)
                yield from self._walk(self.home / relative, scope, agents)
        if _RESOURCE_ROOT in self.roots:
            yield from self._walk(_RESOURCE_ROOT, "system", ("orca",))
        for folder in ("", ".codex", ".claude", ".gemini", ".gemini/config",
                       ".agents", ".cursor", ".grok", ".github", ".codebuddy"):
            for name, agents in _RULE_FILES.items():
                filename = {
                    "agents.override.md": "AGENTS.override.md",
                    "claude.local.md": "CLAUDE.local.md",
                    "copilot-instructions.md": "copilot-instructions.md",
                }.get(name, name[:-3].upper() + ".md")
                path = self.home / folder / filename
                if path.is_file():
                    yield Candidate(path, "user", agents, kind="rule")
        for folder, client in ((".claude/rules", "claude"), (".cursor/rules", "cursor"),
                               (".gemini/config/rules", "antigravity")):
            yield from self._walk(self.home / folder, "user", (client,), rules=True)
        for base in self.projects:
            yield from self._walk(base, "project", ())
        for enabled, scope, locations in ((self.include_plugins, "plugin", _PLUGIN_ROOTS),
                                          (self.include_market, "market", _MARKET_ROOTS)):
            if enabled:
                for relative, agent in locations.items():
                    yield from self._walk(self.home / relative, scope, (agent,))

    def _walk(self, root, scope, agents, rules=False):
        resolved = self.resolve(root, optional=scope != "project")
        if resolved is None or not resolved.is_dir():
            return
        if resolved != root and _is_under(root.parent.resolve(), resolved):
            self.warn(f"已跳过指向上级目录的链接：{root}")
            return
        max_depth = 20 if scope == "project" else (6 if scope == "user" else 12)
        stack = [(root, 0)]
        while stack:
            if self.directories >= MAX_DIRECTORIES:
                self.warn("已达到扫描目录上限，部分项目或插件未包含。请缩小扫描范围。")
                return
            directory, depth = stack.pop()
            self.directories += 1
            try:
                with os.scandir(directory) as stream:
                    nodes = sorted(islice(stream, MAX_PER_DIRECTORY + 1), key=lambda x: x.name)
            except OSError:
                self.warn(f"目录不可读：{directory}")
                if directory.parent.name == "skills" and not rules:
                    self._missed_directory(directory, root, scope, agents, "read")
                continue
            if len(nodes) > MAX_PER_DIRECTORY:
                self.warn(f"目录内容过多，仅处理前 {MAX_PER_DIRECTORY} 项：{directory}")
                nodes.pop()
            skill_names = {node.name.casefold() for node in nodes} & _SKILL_FILES
            rules_dir = _project_rules(directory, root) if scope == "project" else None
            for node in nodes:
                key = node.name.casefold()
                if key in _SKILL_FILES and not rules:
                    path = directory / node.name
                    if scope == "project":
                        yield _project_entry(root, path, len(skill_names) > 1)
                    else:
                        active = agents
                        if depth > 1 and scope == "user":
                            active = tuple(a for a in agents if a not in ("claude", "gemini", "antigravity"))
                        yield Candidate(path, scope if active else "source", active,
                                        conflict=len(skill_names) > 1)
                elif rules and key.endswith((".md", ".mdc")):
                    yield Candidate(directory / node.name, scope, agents, kind="rule")
                elif scope == "project" and key in _RULE_FILES:
                    project = directory.parent if directory.name in _PROJECT_ROOTS else directory
                    yield Candidate(directory / node.name, scope, _RULE_FILES[key], str(project), "rule")
                elif rules_dir and key.endswith((".md", ".mdc")):
                    yield Candidate(directory / node.name, scope,
                                    _PROJECT_ROOTS[rules_dir.parent.name], str(rules_dir.parent.parent), "rule")
            if skill_names and scope != "project":
                continue
            children = []
            for node in nodes:
                key = node.name.casefold()
                if (key.endswith((".app", ".photoslibrary", ".bundle", ".framework"))
                        or key.startswith(".") and (scope != "project" or key not in _PROJECT_ROOTS)
                        or skill_names and key in _NO_DESCENT
                        or directory.name in _PROJECT_ROOTS and key not in ("skills", "rules")):
                    continue
                if key in _SKIP:
                    # Some registry publishers or skills have ordinary names
                    # such as "vendor", "build", or "conversations".
                    registry = scope in ("plugin", "market") and depth == 0 and key == "vendor"
                    manifest = directory / node.name / "SKILL.md"
                    package = directory.name == "skills" and not _private(manifest) and manifest.is_file()
                    if not (registry or package):
                        continue
                try:
                    if node.is_symlink():
                        if key in _SKILL_FILES or (directory.name != "skills" and key != "skills"):
                            continue
                        target = self.resolve(directory / node.name)
                        if directory.name == "skills" and not rules and not target:
                            # Preserve the observed entry path only, never its external destination.
                            self._missed_directory(directory / node.name, root, scope, agents, "link")
                        if not target or not target.is_dir():
                            continue
                        if _is_under(directory.resolve(), target):
                            self.warn(f"已跳过循环链接：{directory / node.name}")
                            if directory.name == "skills" and not rules:
                                self._missed_directory(directory / node.name, root, scope, agents, "link")
                            continue
                        if key != "skills" and not any((target / name).is_file() for name in ("SKILL.md", "SKILL.md.disabled")):
                            if not rules:
                                self._missed_directory(directory / node.name, root, scope, agents, "manifest")
                            continue
                    elif not node.is_dir(follow_symlinks=False):
                        continue
                except OSError:
                    self.warn(f"目录不可访问：{directory / node.name}")
                    continue
                if depth >= max_depth:
                    self.warn(f"目录层级超过 {max_depth}，已跳过：{directory / node.name}")
                    continue
                children.append((directory / node.name, depth + 1))
            stack.extend(reversed(children))


def _project_rules(directory, root):
    while True:
        if directory.name == "rules" and directory.parent.name in _PROJECT_ROOTS:
            return directory
        if directory == root or directory == directory.parent:
            return None
        directory = directory.parent


def _project_entry(root, path, conflict):
    # A source checkout by itself is not an installed project skill.
    for parent in path.parents:
        if parent.name == "skills" and parent.parent.name in _PROJECT_ROOTS:
            agents = _PROJECT_ROOTS[parent.parent.name]
            if path.parent.parent != parent:
                agents = tuple(a for a in agents if a not in ("claude", "gemini", "antigravity"))
            if agents:
                return Candidate(path, "project", agents, str(parent.parent.parent), conflict=conflict)
        if parent == root:
            break
    return Candidate(path, "source", (), str(root), conflict=conflict)
