#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""이슈 노트·개인 맥락 자동 관리(issue-notes) — Claude Code와 Codex가 같이 쓰는 훅·도구.

정본: https://github.com/medmemara/agent-plugins 의 plugins/issue-notes/skills/context-maintainer/scripts/issue_notes.py
설치 모양은 이 파일이 놓인 곳으로 정한다.
- 플러그인: 각자 Claude·Codex 에 issue-notes 플러그인을 설치했다. 스킬·훅은 플러그인이 준다. 메인 체크아웃은
  세션 폴더의 git 공통 폴더로 찾아서, 어느 worktree(앱이 만든 것, 메인 밖의 것)에서도 돈다.
  저장소의 프로젝트 설정(.claude/settings*.json 의 enabledPlugins, .codex/config.toml 의 plugins)이 켠 곳에서만 일한다.
  켜지 않은 저장소에서는 아무것도 하지 않는다(파일도 안 쓴다).
- 개인용(예전): <메인 체크아웃>/.claude/skills/ 의 git 제외 사본. 훅은 개인 설정 파일에 등록한다.
  `retire-personal` 로 플러그인 모양으로 옮긴다. 안내: ../../../README.md

구조
- 이슈 노트: 작업하는 checkout 의 docs/issues/YYYY-MM-DD-<slug>/notes.md (작업 브랜치와 같이 커밋해도 된다).
- 개인 인덱스: 메인 체크아웃 AGENTS.local.md 의 Active Issues. 훅이 모든 worktree·브랜치를 훑어 자동으로 만든다.
- 사람마다 다른 파일: AGENTS.local.md, 링크, .local/agent-context/(실행 기록, 도구 링크), 기록 담당 생성 파일.

훅:   issue_notes.py hook claude|codex      (stdin = 훅 입력 JSON)
도구: issue_notes.py install [--allow-main] | lint | status | index | new-issue | close-issue | adopt-note
      | checkpoint | add-rule | local-hash | local-write | sync-agents | mark-reviewed | retire-personal | selftest
      스킬·지시 파일은 `T=` 줄(TOOL_DEF)의 고정 링크로 부른다. 훅이 링크를 지금 스크립트로 맞춘다.

턴 끝 맥락 점검은 답 본문 표시가 아니라 `checkpoint` 명령·기록 담당 위임·노트 쓰기로 남긴다.

Python 3.9(/usr/bin/python3)에서 돌아야 한다. 표준 라이브러리만 쓴다. 안의 git 명령은 모두 읽기 전용이다.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import fcntl
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import unicodedata
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

# ---------------------------------------------------------------- 설정값
TOOL_THRESHOLD = 4          # 도구를 이만큼 쓴 턴은 '작업한 턴'
STALE_DAYS = 14             # 이슈 노트를 이만큼 안 고치면 경고
REVIEW_DAYS = 14            # 정리 패스 주기
STATE_TTL_DAYS = 7          # 세션 상태 파일 보관 기간
LOCAL_WARN_LINES = 120      # AGENTS.local.md 경고 줄 수 (목표 100줄 이하)
LOCAL_MAX_LINES = 200       # 공식 문서 권장 상한
TEAM_WARN_LINES = 200
MEMORY_WARN_LINES = 150     # auto memory MEMORY.md (Claude는 200줄까지만 읽는다)
SESSION_PROBLEM_LIMIT = 8   # 세션 시작 때 보여 줄 문제 수
BACKUP_KEEP = 20
NOTE_BACKUP_KEEP = 5        # 이슈마다 남길 '커밋 안 된 노트' 백업 수
INDEX_MAX_ROWS = 15         # AGENTS.local.md 인덱스 최대 줄 수(나머지는 `index` 로 본다)
CANDIDATE_SHOW = 5          # 세션 시작 때 보여 줄 새 candidate 수
CHECKPOINT_LOG_MAX = 500_000
INDEX_LOCK_WAIT = 3.0       # 세션 시작이 인덱스 잠금을 기다리는 최대 초(넘으면 그 단계만 건너뛴다)
CODEX_MAX_ASKS = 3          # Codex 에서 한 작업 묶음(이어진 턴)에 점검을 묻는 최대 횟수(되돌림 고리 상한)
CACHE_VERSION = 3           # 3: 노트 시각을 작성 시각(%at)으로, UTF-8 아닌 blob 표시
TERRA_FALLBACK = "gpt-6.1-terra"   # 모델 목록을 못 읽을 때만 쓴다
NOTES_REL = "docs/issues"

CLAUDE_KEEPER = "issue-notes-keeper"
CODEX_KEEPER = "issue_notes_keeper"
KEEPER_RE = re.compile(r"issue[-_]notes[-_]keeper")
CHECKPOINT_KINDS = ("none", "delegated", "candidate", "updated")
# 명령 출력의 성공 표시. Codex 는 셸 결과를 글자로만 줘서(종료 코드 없음) 훅이 이 글자로 성공을 판단한다.
CHECKPOINT_OK, CHECKPOINT_DEFERRED = "점검 기록:", "점검 기록 대기:"
DONE_MARK = "(완료: {})"
# 훅 설정에서 '우리 훅'을 알아보는 스크립트 이름. retire-personal --legacy-script 가 옛 이름을 더한다.
HOOK_SCRIPT_NAMES = ["context-maintainer/scripts/issue_notes.py"]
SCRIPT_WRITE_SUBCOMMANDS = ("new-issue", "close-issue", "adopt-note", "add-rule", "local-write")
STATUS_RE = re.compile(r"^>\s*Status:\s*(.*)$", re.MULTILINE)
HTML_COMMENT_RE = re.compile(r"(`[^`\n]*`)|<!--.*?-->\s*", re.DOTALL)   # 인라인 코드 속 예시는 남긴다
TERRA_RE = re.compile(r"gpt-(\d+(?:\.\d+)*)-terra")
INDEX_START = "<!-- issue-notes:index:start 훅이 자동으로 만든다. 직접 고치지 않는다. -->"
INDEX_END = "<!-- issue-notes:index:end -->"
INDEX_BLOCK_RE = re.compile(r"^<!-- issue-notes:index:start.*?-->.*?^<!-- issue-notes:index:end -->",
                            re.DOTALL | re.MULTILINE)   # 줄 맨 앞의 표시만(글 속 예시·인용은 건드리지 않는다)

EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit", "apply_patch"}
SHELL_TOOLS = {"Bash", "shell", "local_shell", "exec_command"}   # Codex 셸·unified exec 도 Bash 로 잡힌다
AGENT_TOOLS = {"Agent", "Task", "spawn_agent"}                    # Codex spawn_agent 도 훅에 잡힌다(이름공간이 붙어도)
AGENT_ID_KEYS = ("agent_type", "agent", "agent_name", "role", "name")
IGNORED_TOOLS = {
    "ToolSearch", "TodoWrite", "TaskCreate", "TaskUpdate", "TaskList", "TaskGet",
    "AskUserQuestion", "EnterPlanMode", "ExitPlanMode", "ReadNotifications", "SendUserFile",
    # Codex 보조 도구(작업이 아니다)
    "update_plan", "request_user_input", "view_image", "get_goal", "create_goal", "update_goal",
    "wait_agent", "list_agents",
}
IGNORED_PREFIXES = ("mcp__ccd_",)   # 데스크톱 앱의 진행 표시용 도구
NOTE_FILE_RE = re.compile(r"(^|/)docs/issues/[^/]+/notes\.md$")
PATCH_FILE_RE = re.compile(r"^\*\*\* (?:Add|Update|Delete) File: (.+?)\s*$|^\*\*\* Move to: (.+?)\s*$", re.MULTILINE)
# 노트나 브랜치를 바꿀 수 있는 git 명령만. 읽기 전용(`git branch --show-current`, `git worktree list`,
# `git stash list`)은 뺀다. 앞에 붙는 전역 옵션(`-C 경로`, `-c 키=값`, `--no-pager`)은 건너뛰고 본다.
GIT_MOVES_RE = re.compile(r"\bgit\s+(?:(?:-C|-c|--git-dir|--work-tree)\s+\S+\s+|--?[A-Za-z][\w-]*(?:=\S+)?\s+)*"
                          r"(?:checkout|switch|merge|pull|rebase|reset|cherry-pick|revert|am|mv|rm|restore|"
                          r"stash(?!\s+(?:list|show)\b)|worktree\s+(?:add|remove|move|prune)|"
                          r"branch\s+(?:-[dDmMcCf]\b|--delete|--move|--copy|--force))")
HEREDOC_RE = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n.*?\n[ \t]*\2[ \t]*(?=\n|$)", re.DOTALL)
EXCLUDE_HEADER = "# issue-notes personal agent context (local only; every worktree shares this file)"
# 플러그인(저장소의 plugins/issue-notes). 이 파일이 <플러그인>/skills/<스킬>/scripts/ 에 있고 그 플러그인 폴더에
# 이름표(manifest)가 있으면 플러그인 모양이다.
PLUGIN_NAME = "issue-notes"
PLUGIN_REL = f"plugins/{PLUGIN_NAME}"
PLUGIN_MANIFESTS = (".claude-plugin/plugin.json", ".codex-plugin/plugin.json")
# 개인용 모양: 스킬·훅·기록 담당을 모두 git 에서 뺀다.
EXCLUDE_PATTERNS = (
    "/AGENTS.local.md", "/CLAUDE.local.md", "/CLAUDE.md", "/.local/agent-context/",
    "/.claude/skills/", "/.claude/agents/", "/.agents/skills/", "/.codex/",
)
# 플러그인 모양: 스킬·훅은 플러그인에 있고 기록 담당은 사용자 폴더에 만든다. 저장소에는 이 플러그인이 만드는 개인 파일만.
# (/CLAUDE.md 는 이 플러그인이 링크를 만들었을 때만 더한다)
PLUGIN_EXCLUDE_PATTERNS = ("/AGENTS.local.md", "/CLAUDE.local.md", "/.local/agent-context/")
HOOK_DESC = "issue-notes personal context hooks (local only)."
SKILLS = ("issue-notes", "context-maintainer")     # 플러그인(개인용이면 .claude/skills)에 두는 스킬
# 저장소 바로 위 폴더의 .claude/skills 에서 링크만 걸어 줄 스킬 이름(없으면 건너뛴다). 기본은 없음.
EXTERNAL_SKILLS: Tuple[str, ...] = ()
SCRIPT_REL = ".claude/skills/context-maintainer/scripts/issue_notes.py"   # 개인용 사본 위치
KEEPER_REL = f"{PLUGIN_REL}/skills/context-maintainer/subagents/keeper.md"      # 기록 담당 정본(저장소)
SCRIPT_IN_PLUGIN = "skills/context-maintainer/scripts/issue_notes.py"
HOOK_IN_PLUGIN = "skills/context-maintainer/scripts/hook.py"   # 훅 입구: 켜지 않은 저장소에서는 큰 스크립트를 안 읽고 끝낸다
TOOL_LINK_REL = ".local/agent-context/issue_notes.py"   # 훅이 지금 스크립트로 맞추는 고정 링크
# 스킬·지시 파일에 쓰는 도구 정의. 메인 체크아웃이든 worktree 든 git 공통 폴더로 메인 체크아웃을 찾는다.
# 플러그인은 업데이트마다 캐시 경로가 바뀌어서, 바뀌지 않는 링크를 부른다.
TOOL_DEF = f'T="$(git rev-parse --path-format=absolute --git-common-dir)/../{TOOL_LINK_REL}"'
# 개인 지침 템플릿·기록 담당 정본의 자리. 만들 때 이 사람의 절대 경로로 채운다(생성 파일은 개인 파일이라 괜찮다).
TEMPLATE_MAIN, TEMPLATE_TOOL, TEMPLATE_SKILLS = "{{MAIN}}", "{{TOOL}}", "{{SKILLS}}"

NOTE_TEMPLATE = """# {date} {title}

> Status: {status} ({today})

## 증상 (Symptom)

- 무엇이, 언제부터, 어디서. 본 로그·화면·관련 링크.

## 확인된 사실 (Confirmed)

- 사실 — 근거(`파일:줄`, 커밋, 명령 결과).

## 배제한 가설 (Ruled Out)

- 가설 — 배제 근거. 근거 없는 배제는 쓰지 않는다.

## 남은 가설 (Open)

1. 우선순위 순. 각 가설에 "다음에 어떻게 확인할지" 한 줄.

## 결정 대기 (Decisions)

- 사용자·팀이 정해야 할 것. 없으면 이 절을 지운다.

## 다음 스텝 + 사용한 명령

- 다시 돌릴 수 있게 그대로 적는다. 안전 경계(읽기 전용 등)도 여기에.

## 관련

- 브랜치·PR·문서 경로. 저장소 밖 경로는 링크 대신 `백틱`으로 쓴다(커밋 검사).
"""


# ---------------------------------------------------------------- 경로
class Paths:
    def __init__(self, main: Path, agent_home: Path, codex_models: Path, plugin_root: Optional[Path] = None,
                 claude_home: Optional[Path] = None, codex_home: Optional[Path] = None) -> None:
        self.main = main                                       # 메인 체크아웃
        self.agent_home = agent_home
        self.claude_home = claude_home or agent_home / ".claude"   # CLAUDE_CONFIG_DIR
        self.codex_home = codex_home or agent_home / ".codex"      # CODEX_HOME
        self.plugin_root = plugin_root                         # 플러그인 모양이면 설치된 플러그인 폴더
        self.plugin = plugin_root is not None
        self.local_md = main / "AGENTS.local.md"               # 개인 정본(인덱스 + 개인 규칙)
        self.claude_local = main / "CLAUDE.local.md"           # → AGENTS.local.md
        self.agents_md = main / "AGENTS.md"
        self.claude_md = main / "CLAUDE.md"                    # → AGENTS.md (로컬 링크)
        self.exclude = main / ".git" / "info" / "exclude"
        self.project_skills = main / ".claude" / "skills"      # 개인용 스킬 사본, 워크스페이스 스킬 링크
        self.skills = plugin_root / "skills" if plugin_root else self.project_skills   # 이 도구가 쓰는 스킬
        self.agents_skills = main / ".agents" / "skills"       # Codex 링크
        self.skill_dir = self.skills / "context-maintainer"
        self.script = self.skill_dir / "scripts" / "issue_notes.py"
        self.personal_script = self.project_skills / "context-maintainer" / "scripts" / "issue_notes.py"
        self.keeper_template = self.skill_dir / "subagents" / "keeper.md"
        # 이름이 *.local.md 면 팀 .gitignore·커밋 검사가 막아서 .template.md 로 둔다(예전 개인용 사본은 옛 이름)
        tpl = self.skill_dir / "templates"
        self.local_template = (tpl / "AGENTS.local.md" if not (tpl / "AGENTS.local.template.md").is_file()
                               and (tpl / "AGENTS.local.md").is_file() else tpl / "AGENTS.local.template.md")
        # 기록 담당 생성 파일. 플러그인은 어느 worktree 에서도 보여야 해서 사용자 폴더에 둔다.
        self.project_claude_agent = main / ".claude" / "agents" / f"{CLAUDE_KEEPER}.md"
        self.project_codex_agent = main / ".codex" / "agents" / f"{CODEX_KEEPER}.toml"
        if self.plugin:
            self.claude_agent = self.claude_home / "agents" / f"{CLAUDE_KEEPER}.md"
            self.codex_agent = self.codex_home / "agents" / f"{CODEX_KEEPER}.toml"
        else:
            self.claude_agent, self.codex_agent = self.project_claude_agent, self.project_codex_agent
        self.claude_settings_local = main / ".claude" / "settings.local.json"
        self.claude_settings = self.claude_settings_local      # 개인용 Claude 훅(플러그인 모양은 훅을 쓰지 않는다)
        self.codex_hooks = main / ".codex" / "hooks.json"      # 개인용 Codex 훅
        self.external_skills = {n: main.parent / ".claude" / "skills" / n for n in EXTERNAL_SKILLS}
        self.runtime = main / ".local" / "agent-context"       # 실행 기록(.git/info/exclude 로 뺀다)
        self.tool_link = main / TOOL_LINK_REL                  # → 지금 스크립트(스킬의 `T=` 줄이 부른다)
        # → 지금 스킬 폴더(플러그인). 기록 담당 생성 파일이 이 고정 경로를 써서, Claude·Codex 캐시가 달라도 같은 내용이 된다
        self.skills_link = self.runtime / "skills"
        self.state = self.runtime / "state"
        self.errors = self.runtime / "hook-errors.log"
        self.last_review = self.runtime / "last-review"
        self.backups = self.runtime / "backups"
        self.cache = self.runtime / "index-cache.json"
        self.lock = self.runtime / "index.lock"
        self.checkpoints = self.runtime / "checkpoints.log"    # checkpoint 기록(JSON 줄, candidate 요약 포함)
        self.seen = self.runtime / "seen.json"                 # 세션 시작 때 이미 보여 준 위치(후보·오류)
        self.note_backups = self.runtime / "note-backups"      # 커밋 안 된 노트 백업(이슈별, 내용 해시별)
        self.adopted = self.runtime / "adopted"                # adopt-note 가 옮긴 원래 사본·덮기 전 사본
        self.adopted_blobs = self.runtime / "adopted.json"     # adopt-note 때의 사본 blob(나중에 '옛 버전'으로 본다)
        self.refresh_pending = self.runtime / "index.pending"  # 인덱스 재생성이 겹쳤을 때 '한 번 더' 표시
        self.codex_seen = self.runtime / "codex-hooks-seen.json"   # Codex 플러그인 훅이 마지막으로 돈 판(이벤트별)
        self.codex_models = codex_models
        project = re.sub(r"[^A-Za-z0-9]", "-", str(main))
        self.memory_index = self.claude_home / "projects" / project / "memory" / "MEMORY.md"

    def tool(self) -> str:
        """사람·에이전트에게 알려 줄 도구 경로. 플러그인 캐시 경로는 업데이트마다 바뀌어서 고정 링크를 준다."""
        return str(self.tool_link) if self.plugin else str(self.script)


def plugin_root_of(script: Path) -> Optional[Path]:
    """스크립트가 <플러그인>/skills/<스킬>/scripts/ 에 있고 그 플러그인에 이름표가 있으면 플러그인 폴더."""
    if len(script.parents) < 4:
        return None
    root = script.parents[3]
    return root if any((root / m).is_file() for m in PLUGIN_MANIFESTS) else None


def git_main(start: Path) -> Optional[Path]:
    """start 가 든 저장소의 메인 체크아웃(git 공통 폴더의 상위). worktree(메인 밖 포함)도 같은 곳을 준다.
    훅마다 불리므로 git 을 부르지 않고 .git 을 직접 읽는다. 저장소가 아니거나 모양이 다르면 None."""
    try:
        start = start.resolve()
    except (OSError, RuntimeError):
        return None
    for d in (start, *start.parents):
        dotgit = d / ".git"
        if dotgit.is_dir():
            return d
        if dotgit.is_file():
            m = re.match(r"gitdir:\s*(.+)", read_text(dotgit).strip())
            if not m:
                return None
            gd = Path(m.group(1).strip())
            gd = gd if gd.is_absolute() else d / gd
            rel = read_text(gd / "commondir").strip()
            common = (gd / rel).resolve() if rel else gd.resolve()
            return common.parent if common.name == ".git" else None
    return None


def checkout_top(start: Path) -> Optional[Path]:
    """start 가 든 checkout 의 맨 위 폴더(.git 이 있는 곳). 저장소가 아니면 None."""
    try:
        start = start.resolve()
    except (OSError, RuntimeError):
        return None
    for d in (start, *start.parents):
        if (d / ".git").exists():
            return d
    return None


def codex_switch(text: str) -> Optional[bool]:
    """Codex 설정 글자에서 이 플러그인의 enabled 값. 말이 없으면 None.
    Python 3.11+ 는 tomllib 로 읽는다. 3.9 에서는 흔한 모양을 읽는다:
    [plugins."이름@목록"] + enabled = …, [plugins] + "이름@목록" = { enabled = … } 또는 "이름@목록".enabled = …,
    맨 위 plugins."이름@목록".enabled = …"""
    try:
        import tomllib                  # type: ignore[import-not-found]
    except ImportError:
        tomllib = None
    if tomllib is not None:
        try:
            plugins = (tomllib.loads(text).get("plugins") or {})
        except Exception:
            plugins = None
        if isinstance(plugins, dict):
            for k, v in plugins.items():
                if str(k).split("@")[0] == PLUGIN_NAME and isinstance(v, dict) and isinstance(v.get("enabled"), bool):
                    return v["enabled"]
            return None
    name = re.escape(PLUGIN_NAME) + r"@[^\"']+"
    q = r"[\"']"
    section = ""
    for line in text.splitlines():
        s = line.split("#", 1)[0].strip()
        if s.startswith("["):
            section = s
            continue
        m = (re.match(rf"plugins\.{q}{name}{q}\.enabled\s*=\s*(true|false)\b", s) if section == "" else None) or \
            (re.match(rf"{q}{name}{q}\.enabled\s*=\s*(true|false)\b", s) if section == "[plugins]" else None) or \
            (re.match(rf"{q}{name}{q}\s*=\s*\{{[^}}]*\benabled\s*=\s*(true|false)\b", s) if section == "[plugins]" else None)
        if m:
            return m.group(1) == "true"
    return codex_switch_table(text)


def codex_switch_table(text: str) -> Optional[bool]:
    """[plugins."이름@목록"] (또는 '…') 표 아래의 enabled 값."""
    head = re.compile(r'\[plugins\.["\']' + re.escape(PLUGIN_NAME) + r'@[^"\']+["\']\]\s*(?:#.*)?$')
    inside = False
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("["):
            inside = bool(head.match(s))
        elif inside:
            m = re.match(r"enabled\s*=\s*(true|false)\b", s)
            if m:
                return m.group(1) == "true"
    return None


def plugin_switch(top: Path, tool: Optional[str]) -> Optional[bool]:
    """이 checkout 의 프로젝트 설정이 이 플러그인을 켰나(True)·껐나(False)·말이 없나(None).
    Claude: .claude/settings.local.json 이 .claude/settings.json 보다 먼저.
    Codex: .codex/config.toml 이 말하면 그것, 없으면 Claude 설정(enabledPlugins)을 켜기 표시로 본다.
    권장 모양은 두 도구 모두 사용자 범위에서 끄고 저장소 설정으로 켜는 것이다. 그러면 Codex 는 저장소의
    .codex/config.toml 이 켠 곳에서만 플러그인을 싣는다. Claude 표시를 보는 것은 Codex 를 사용자 범위에서
    켜 둔 사람을 위한 것이다(예전 안내).
    tool 이 None(명령)이면 둘 중 하나라도 켰으면 켠 것."""
    claude = claude_switch(top)
    codex = codex_switch(read_text(top / ".codex" / "config.toml"))
    if tool == "claude":
        return claude
    if tool == "codex":
        return codex if codex is not None else claude
    vals = [v for v in (claude, codex) if v is not None]
    return any(vals) if vals else None


def claude_switch(top: Path) -> Optional[bool]:
    for name in ("settings.local.json", "settings.json"):
        try:
            data = json.loads(read_text(top / ".claude" / name) or "{}")
        except ValueError:
            continue
        ep = data.get("enabledPlugins") if isinstance(data, dict) else None
        hit = [v for k, v in ep.items() if str(k).split("@")[0] == PLUGIN_NAME] if isinstance(ep, dict) else []
        if hit:
            return bool(hit[0])
    return None


def codex_trusts(codex_home: Path, main: Path, top: Optional[Path]) -> bool:
    """Codex 가 이 저장소를 신뢰(trust)하나: config.toml 의 [projects."<경로>"] trust_level = "trusted".
    worktree 는 메인 저장소의 신뢰를 따른다. 신뢰하지 않은 저장소의 프로젝트 설정은 Codex 도 무시하므로 훅도 일하지 않는다
    (사용자 설정에서 플러그인을 켜 둔 사람이 남의 저장소를 열어도 그 저장소 내용이 대화에 들어가지 않게)."""
    def names(p: Optional[Path]) -> set:
        return {str(p), str(p.resolve())} if p is not None else set()
    levels = codex_trust_levels(read_text(codex_home / "config.toml"))
    if any(levels.get(n) == "untrusted" for n in names(top)):
        return False                    # 그 checkout 을 따로 '안 믿음'으로 두었다
    return any(levels.get(n) == "trusted" for n in names(main) | names(top))


def codex_trust_levels(text: str) -> Dict[str, str]:
    """Codex 설정의 [projects."<경로>"] trust_level 값들."""
    try:
        import tomllib                  # type: ignore[import-not-found]
        projects = tomllib.loads(text).get("projects") or {}
        return {str(k): str(v.get("trust_level")) for k, v in projects.items() if isinstance(v, dict)}
    except ImportError:
        pass
    except Exception:
        return {}
    out: Dict[str, str] = {}
    cur: Optional[str] = None
    for line in text.splitlines():
        s = line.split("#", 1)[0].strip()
        if s.startswith("["):
            m = re.match(r'\[projects\.(["\'])(.+)\1\]$', s)
            cur = m.group(2) if m else None
        elif cur is not None:
            m = re.match(r'trust_level\s*=\s*["\'](\w+)["\']', s)
            if m:
                out[cur] = m.group(1)
    return out


def opted_in(main: Path, start: Path, tool: Optional[str] = None) -> bool:
    """플러그인 모양에서 이 저장소가 이 플러그인을 켰나. 사용자 범위로 설치해 어디서나 켜져 있어도,
    저장소의 프로젝트 설정(커밋한 것이나 개인 local 설정)이 켠 곳에서만 일한다. 세션 checkout 다음 메인 체크아웃을 본다."""
    top = checkout_top(start)
    for place in [t for t in (top, main) if t is not None]:
        v = plugin_switch(place, tool)
        if v is not None:
            return v
    return False


def find_main(script: Path) -> Path:
    """스크립트가 든 저장소의 메인 체크아웃. worktree 의 사본에서 돌아도 git 공통 폴더로 같은 곳을 찾는다.
    훅마다 불리므로 git 을 부르지 않고 .git 파일을 직접 읽는다(git 프로세스는 한 번에 약 25ms).
    모양이 다르면 git 에 묻고, 그것도 안 되면 스크립트 위치(<메인>/.claude/skills/<스킬>/scripts/)로 셈한다."""
    guess = script.parents[4]
    dotgit = guess / ".git"
    if dotgit.is_dir():
        return guess.resolve()                  # 메인 체크아웃의 정본(평소)
    common: Optional[Path] = None
    m = re.match(r"gitdir:\s*(.+)", read_text(dotgit).strip()) if dotgit.is_file() else None
    if m:                                       # worktree: "gitdir: <메인>/.git/worktrees/<이름>" + commondir
        gd = Path(m.group(1).strip())
        gd = gd if gd.is_absolute() else guess / gd
        rel = read_text(gd / "commondir").strip()
        if rel:
            common = (gd / rel).resolve()
    if common is None:
        out = git(["rev-parse", "--path-format=absolute", "--git-common-dir"], script.parent)
        common = Path(out.strip()) if out else None
    if common is not None and common.name == ".git":
        return common.parent.resolve()
    return guess


def default_paths(starts: Optional[List[str]] = None, tool: Optional[str] = None) -> Optional[Paths]:
    """개인용: 스크립트가 든 메인 체크아웃. 플러그인: starts(없으면 지금 폴더) 중 처음으로 이 플러그인을 켠 저장소의
    메인 체크아웃. 플러그인인데 어느 곳도 켜지 않았으면 None(켠 저장소 밖 세션·명령)."""
    script = Path(__file__).resolve()
    forced = os.environ.get("ISSUE_NOTES_PLUGIN_ROOT")     # 검사용: 경로면 그 플러그인, "" 면 개인용
    if forced is None:
        root = plugin_root_of(script)
    else:
        root = Path(forced).resolve() if forced else None
    forced_home = os.environ.get("ISSUE_NOTES_AGENT_HOME")       # 검사용: 사용자 폴더를 통째로 바꾼다
    agent_home = Path(forced_home or Path.home())
    claude_home = agent_home / ".claude" if forced_home else Path(os.environ.get("CLAUDE_CONFIG_DIR") or agent_home / ".claude")
    codex_home = agent_home / ".codex" if forced_home else Path(os.environ.get("CODEX_HOME") or agent_home / ".codex")
    env = os.environ.get("ISSUE_NOTES_MAIN")
    main: Optional[Path] = None
    if env:
        main = Path(env).resolve()
    elif root is None:
        main = find_main(script)
    else:
        for s in (starts if starts is not None else [safe_cwd()]):
            m = git_main(Path(s)) if s else None
            if m is not None and opted_in(m, Path(s), tool) and \
                    (tool != "codex" or codex_trusts(codex_home, m, checkout_top(Path(s)))):
                main = m
                break
        if main is None:
            return None
    models = Path(os.environ.get("ISSUE_NOTES_CODEX_MODELS") or codex_home / "models_cache.json")
    return Paths(main, agent_home, models, root, claude_home, codex_home)


def safe_cwd() -> str:
    """지금 폴더. 지워진 폴더에서 돌면 "" (os.getcwd 가 예외를 낸다)."""
    try:
        return os.getcwd()
    except OSError:
        return ""


def cloud_session() -> bool:
    """사라지는 클라우드 작업 공간인가(Claude Code 클라우드 세션·프로젝트 스레드).
    CLAUDE_CODE_REMOTE=true 와 클라우드 환경 종류(CLAUDE_CODE_REMOTE_ENVIRONMENT_TYPE)가 둘 다 있을 때만 본다
    (내 컴퓨터에서 도는 원격 조종 세션이 REMOTE 만 줄 수 있어서다).
    ISSUE_NOTES_CLOUD 가 있으면 그 값(1/0)을 따른다(검사용, 또는 다른 클라우드에서 직접 켤 때)."""
    forced = (os.environ.get("ISSUE_NOTES_CLOUD") or "").strip().lower()
    if forced:
        return forced in ("1", "true", "yes")
    return ((os.environ.get("CLAUDE_CODE_REMOTE") or "").strip().lower() in ("1", "true")
            and bool((os.environ.get("CLAUDE_CODE_REMOTE_ENVIRONMENT_TYPE") or "").strip()))


def cloud_starts(start: str, prefer: str = "") -> List[str]:
    """클라우드 세션은 저장소 위 폴더(프로젝트 스레드의 /home/claude 등)에서 시작할 수 있다. 그 폴더가 checkout 이
    아니면 바로 아래의 checkout 들을 후보에 더한다. prefer(지금 폴더)가 든 checkout 이 먼저, 나머지는 이름 순서.
    맥·로컬 세션(클라우드 아님)은 그대로 start 만 본다. 링크로 둔 폴더는 보지 않는다."""
    if not start or not cloud_session() or checkout_top(Path(start)) is not None:
        return [start]
    try:
        kids = sorted(e.path for e in os.scandir(start)
                      if e.is_dir(follow_symlinks=False) and os.path.exists(os.path.join(e.path, ".git")))
    except OSError:
        kids = []
    if prefer:
        kids.sort(key=lambda k: not is_within(Path(prefer), Path(k)))   # 안정 정렬: 지금 폴더가 든 것만 앞으로
    return [start] + kids


def need_paths() -> Paths:
    """명령용. 켠 저장소 밖에서 부르면 멈춘다. 지금 폴더 다음으로 Claude 가 준 세션 폴더도 본다."""
    cwd = safe_cwd()
    P = default_paths(cloud_starts(cwd) + cloud_starts(os.environ.get("CLAUDE_PROJECT_DIR") or "", cwd))
    if P is not None and not runtime_ok(P):
        raise SystemExit(f"실행 기록 폴더가 저장소 밖을 가리키는 링크라 쓰지 않는다: {P.runtime}")
    if P is not None:
        ensure_runtime(P)
    if P is None:
        raise SystemExit("이 플러그인을 켠 저장소(메인 체크아웃이나 그 worktree) 안에서 실행해야 한다. "
                         "저장소의 .claude/settings.json(enabledPlugins) 또는 .codex/config.toml 에서 켠다(README).")
    return P


# ---------------------------------------------------------------- 작은 도구
def today() -> str:
    return dt.date.today().isoformat()


def now_iso() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError, RuntimeError):
        return False


def git(args: List[str], cwd: Path, timeout: int = 5) -> Optional[str]:
    """읽기 전용 git 명령만 쓴다."""
    try:
        out = subprocess.run(["git"] + args, cwd=str(cwd), capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=timeout)
    except Exception:
        return None
    if out.returncode != 0:
        return None
    return out.stdout


def git_bytes(args: List[str], cwd: Path, timeout: int = 5) -> Optional[bytes]:
    """바이트 그대로 읽는 git(노트 본문을 엄격하게 UTF-8 로 풀려고)."""
    try:
        out = subprocess.run(["git"] + args, cwd=str(cwd), capture_output=True, timeout=timeout)
    except Exception:
        return None
    return out.stdout if out.returncode == 0 else None


def nfc(s: str) -> str:
    """macOS 파일 이름(분해형 NFD)과 git 경로(조합형 NFC)를 맞춘다."""
    return unicodedata.normalize("NFC", s)


def repo_info(cwd: Path) -> Tuple[Optional[Path], Optional[Path]]:
    common = git(["rev-parse", "--path-format=absolute", "--git-common-dir"], cwd)
    top = git(["rev-parse", "--show-toplevel"], cwd)
    return (Path(common.strip()).resolve() if common else None, Path(top.strip()).resolve() if top else None)


def in_repo(P: Paths, cwd: Path) -> Tuple[bool, Optional[Path]]:
    common, top = repo_info(cwd)
    return (common is not None and common == (P.main / ".git").resolve(), top)


def at_main_checkout(P: Paths, cwd: Path) -> bool:
    ok, top = in_repo(P, cwd)
    return ok and top is not None and top.resolve() == P.main.resolve()


def under_main(P: Paths, cwd: str) -> bool:
    """cwd 가 메인 체크아웃 폴더 안(그 안의 .claude/worktrees 포함)인가. git 을 부르지 않는다."""
    try:
        c, main = Path(cwd).resolve(), P.main.resolve()
    except (OSError, RuntimeError, ValueError):
        return False
    return c == main or main in c.parents


def inside_repo(P: Paths, cwd: str) -> bool:
    """cwd 가 메인 체크아웃이나 그 저장소의 worktree(메인 밖에 만든 것 포함) 안인가."""
    if under_main(P, cwd):
        return True
    c = Path(cwd)
    return c.is_dir() and in_repo(P, c)[0]


def read_text(path: Path) -> str:
    """보여 주기·비교용. 못 읽으면 "". 이 값으로 파일을 덮어쓰지 않는다(쓰기 전에는 read_strict)."""
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


class ReadError(Exception):
    """파일이 있는데 못 읽었다. 빈 내용으로 덮어쓰지 않게 쓰는 길에서 멈춘다."""


def read_strict(path: Path) -> Optional[str]:
    """쓰기 전에 읽을 때 쓴다. 파일이 없으면 None, 있는데 못 읽으면 ReadError."""
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as e:
        raise ReadError(f"{path}: {e}") from e


def blob_id(data: bytes) -> str:
    """git 이 같은 내용에 붙이는 blob id(sha1)."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def stamp() -> str:
    """같은 초에 두 번 불려도 겹치지 않는 시각 문자열(정렬하면 시간 순)."""
    return time.strftime("%Y%m%d-%H%M%S") + f"-{time.time_ns() % 1_000_000_000:09d}"


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    with contextlib.suppress(OSError):
        os.chmod(tmp, path.stat().st_mode & 0o7777 if path.exists() else 0o644)   # 원래 권한을 지킨다
    os.replace(tmp, path)


def write_if_changed(path: Path, text: str) -> bool:
    if read_text(path) == text:
        return False
    atomic_write(path, text)
    return True


def strip_comments(text: str) -> str:
    """HTML 주석(사람용 관리 메모)을 지운다. 인라인 코드(`...`) 안의 예시는 남긴다."""
    return HTML_COMMENT_RE.sub(lambda m: m.group(1) or "", text).strip()


def has_claude_md(top: Path) -> bool:
    return (top / "CLAUDE.md").exists() or (top / ".claude" / "CLAUDE.md").exists()


def agents_md_native(P: Paths) -> bool:
    """Claude 가 이 checkout 의 AGENTS.md 를 스스로 읽는가. Claude Code 내장 AGENTS.md 플러그인은 기본으로 켜져 있고
    CLAUDE.md 가 없는 곳에서 AGENTS.md 를 읽는다. 그 플러그인을 사용자가 끈 경우에만 훅이 대신 넣는다."""
    try:
        data = json.loads(read_text(P.claude_home / "settings.json") or "{}")
    except ValueError:
        return True
    if not isinstance(data, dict):
        return True
    enabled = data.get("enabledPlugins") or {}
    for key in ("cc-plugin-agents-md@builtin", "agents-md@builtin"):
        if isinstance(enabled, dict) and enabled.get(key) is False:
            return False
    return True


def symlink(link: Path, target: str) -> bool:
    """link가 없을 때만 만든다. 만들었으면 True."""
    if link.exists() or link.is_symlink():
        return False
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        link.symlink_to(target)
    except FileExistsError:          # 다른 세션이 방금 만들었다
        return False
    return True


def points_to(link: Path, target: Path) -> bool:
    return link.exists() and link.resolve() == target.resolve()


def log_error(P: Paths, where: str) -> None:
    try:
        P.runtime.mkdir(parents=True, exist_ok=True)
        if P.errors.exists() and P.errors.stat().st_size > 200_000:
            tail = P.errors.read_text(encoding="utf-8", errors="replace")[-50_000:]
            P.errors.write_text(tail, encoding="utf-8")
        with open(P.errors, "a", encoding="utf-8") as f:
            f.write(f"--- {now_iso()} {where}\n{traceback.format_exc()}\n")
    except Exception:
        pass


@contextlib.contextmanager
def file_lock(path: Path, timeout: Optional[float] = None) -> Iterator[bool]:
    """timeout=None 이면 잡을 때까지 기다린다. 숫자면 그만큼만 기다리고, 못 잡으면 False 를 준다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+") as f:
        if timeout is None:
            fcntl.flock(f, fcntl.LOCK_EX)
            yield True
            return
        deadline = time.time() + timeout
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.time() >= deadline:
                    yield False
                    return
                time.sleep(0.05)
        yield True


# ---------------------------------------------------------------- 상태 파일
def state_path(P: Paths, tool: str, sid: Optional[str]) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", sid or "unknown")
    return P.state / f"{tool}-{safe}.json"


@contextlib.contextmanager
def session_state(P: Paths, tool: str, sid: Optional[str]) -> Iterator[Dict]:
    P.state.mkdir(parents=True, exist_ok=True)
    with open(state_path(P, tool, sid), "a+", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        raw = f.read()
        try:
            st = json.loads(raw) if raw.strip() else {}
        except ValueError:
            st = {}
        yield st
        f.seek(0)
        f.truncate()
        f.write(json.dumps(st, ensure_ascii=False))
        f.flush()


def new_turn(turn_id: Optional[str], cwd: Optional[str] = None) -> Dict:
    """턴 기록. signal: 점검 신호(checkpoint 명령·기록 담당 위임·노트 쓰기·옛 표시).
    closed: Stop 이 판정을 끝냈다. 닫히지 않은 턴(턴 도중 알림, 사용자 중단, 점검 미루기)은 다음 입력으로 이어진다."""
    return {"id": turn_id or f"t{time.time_ns()}", "started": now_iso(), "cwd": cwd or "", "tools": 0,
            "edits": 0, "fails": 0, "signal": "", "prompted": False, "deferred": 0, "carried": 0,
            "closed": False}


def gc_state(P: Paths) -> None:
    if not P.state.is_dir():
        return
    cutoff = time.time() - STATE_TTL_DAYS * 86400
    for f in P.state.glob("*.json"):
        with contextlib.suppress(OSError):
            if f.stat().st_mtime < cutoff:
                f.unlink()


# ---------------------------------------------------------------- 이슈 노트 찾기
class Worktree:
    def __init__(self, path: Path, branch: Optional[str], head: str) -> None:
        self.path, self.branch, self.head = path, branch, head


def worktrees(P: Paths) -> List[Worktree]:
    out = git(["worktree", "list", "--porcelain"], P.main) or ""
    items: List[Worktree] = []
    path: Optional[Path] = None
    branch: Optional[str] = None
    head = ""
    for line in out.splitlines() + [""]:
        if line.startswith("worktree "):
            path = Path(line[len("worktree "):])
        elif line.startswith("HEAD "):
            head = line[len("HEAD "):]
        elif line.startswith("branch "):
            branch = line[len("branch "):].replace("refs/heads/", "", 1)
        elif not line.strip() and path is not None:
            items.append(Worktree(path, branch, head))
            path, branch, head = None, None, ""
    return items


def parse_note(text: str) -> Tuple[str, str]:
    title = ""
    for line in text.splitlines():
        if line.startswith("# "):
            title = line[2:].strip()
            break
    m = STATUS_RE.search(text)
    return title, (m.group(1).strip() if m else "")


def load_cache(P: Paths) -> Dict:
    try:
        data = json.loads(read_text(P.cache) or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) and data.get("v") == CACHE_VERSION else {}


def note_time(P: Paths, rev: str, rel: str, cache: Dict) -> Optional[float]:
    """rev 에서 rel 을 마지막으로 바꾼 커밋의 작성 시각(author). 브랜치 끝 커밋 시각이 아니다(무관한 커밋에 속지 않게).
    커밋 시각(committer)은 cherry-pick·rebase·amend 가 '지금'으로 바꿔서 옛 내용을 새것처럼 보이게 한다."""
    key = f"{rev}:{rel}"
    times = cache.setdefault("times", {})
    if key in times:
        return float(times[key])
    out = git(["log", "-1", "--format=%at", rev, "--", rel], P.main)
    if out is None or not out.strip().isdigit():
        return None
    times[key] = float(out.strip())
    return times[key]


def note_history(P: Paths, rev: str, rel: str, cache: Dict) -> Optional[set]:
    """rev 에서 rel 이 거쳐 온 blob id 전부. 이 안에 있는 다른 사본은 '옛 버전'이라 충돌이 아니다."""
    key = f"{rev}:{rel}"
    hist = cache.setdefault("hist", {})
    if key in hist:
        return set(hist[key])
    out = git(["log", "--format=", "--raw", "--no-abbrev", rev, "--", rel], P.main, timeout=10)
    if out is None:
        return None
    blobs = set()
    for line in out.splitlines():
        if line.startswith(":"):
            fields = line.split("\t", 1)[0].split()
            blobs.update(b for b in fields[2:4] if b.strip("0"))
    hist[key] = sorted(blobs)
    return blobs


def branch_notes(P: Paths, ref: str, sha: str, cache: Dict) -> Optional[List[Dict]]:
    """worktree 없는 브랜치의 docs/issues/*/notes.md. ref 의 sha 로 캐시한다.
    git 조회가 실패하면 캐시하지 않는다(이전 값을 쓰고 다음에 다시 읽는다)."""
    refs = cache.setdefault("refs", {})
    hit = refs.get(ref)
    previous = list(hit.get("notes") or []) if hit else None
    if hit and hit.get("sha") == sha:
        return previous
    listing = git(["ls-tree", "-r", "-z", sha, "--", NOTES_REL], P.main)
    if listing is None:
        return previous
    blobs = cache.setdefault("blobs", {})
    bad = cache.setdefault("bad_blobs", [])
    notes: List[Dict] = []
    for entry in listing.split("\0"):
        meta, _, rel = entry.partition("\t")
        parts = meta.split()
        if len(parts) != 3 or parts[1] != "blob" or not rel.endswith("/notes.md") or rel.count("/") != 3:
            continue
        blob = parts[2]
        if blob not in blobs and blob not in bad:
            raw = git_bytes(["cat-file", "blob", blob], P.main)
            if raw is None:
                return previous
            try:
                blobs[blob] = raw.decode("utf-8")
            except UnicodeDecodeError:
                bad.append(blob)            # UTF-8 이 아닌 노트: 깨진 글자로 읽어 옮기지 않게 표시만 한다
        when = note_time(P, sha, rel, cache)
        if when is None:
            return previous
        notes.append({"rel": rel, "blob": blob, "rev": sha, "time": when})
    refs[ref] = {"sha": sha, "notes": notes}
    return notes


def worktree_notes(P: Paths, w: Worktree, cache: Dict) -> List[Dict]:
    """worktree 의 노트 파일. 커밋된 그대로면 그 노트의 마지막 커밋 시각, 고쳤거나 새 파일이면 수정 시각."""
    base = w.path / NOTES_REL
    if not base.is_dir() or base.is_symlink() or not is_within(base, w.path):
        return []                       # 링크로 밖을 가리키는 노트 폴더는 읽지도 쓰지도 않는다
    out = git(["status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all", "--", NOTES_REL], w.path)
    dirty = None if out is None else {nfc(item[3:]) for item in out.split("\0") if len(item) > 3}
    notes: List[Dict] = []
    for nf in sorted(base.glob("*/notes.md")):
        if nf.is_symlink() or nf.parent.is_symlink():
            continue
        rel = nfc(f"{NOTES_REL}/{nf.parent.name}/notes.md")      # 한글 폴더: 파일 이름(NFD)을 git 경로(NFC)로
        try:
            mtime = nf.stat().st_mtime
            data = nf.read_bytes()
        except OSError:
            continue
        try:
            text, unreadable = data.decode("utf-8"), False
        except UnicodeDecodeError:
            text, unreadable = "", True
        clean = dirty is not None and rel not in dirty and bool(w.head)
        when = note_time(P, w.head, rel, cache) if clean else None
        notes.append({"rel": rel, "path": str(nf), "text": text, "blob": "" if unreadable else blob_id(data),
                      "rev": w.head, "time": when if when is not None else mtime, "dirty": not clean,
                      "unreadable": unreadable})
    return notes


def prune_cache(cache: Dict, live_refs: set, live_revs: set) -> None:
    cache["v"] = CACHE_VERSION
    cache["refs"] = {k: v for k, v in cache.get("refs", {}).items() if k in live_refs}
    used = {n["blob"] for v in cache["refs"].values() for n in v.get("notes", [])}
    cache["blobs"] = {k: v for k, v in cache.get("blobs", {}).items() if k in used}
    cache["bad_blobs"] = [b for b in cache.get("bad_blobs", []) if b in used]
    revs = live_revs | {v.get("sha") for v in cache["refs"].values()}
    for key in ("times", "hist"):
        cache[key] = {k: v for k, v in cache.get(key, {}).items() if k.split(":", 1)[0] in revs}


def collect_notes(P: Paths) -> Dict[str, List[Dict]]:
    """이슈 폴더 이름 → 사본 목록(최신 먼저). worktree 파일과 worktree 없는 브랜치를 훑는다.
    time 은 그 노트 내용이 마지막으로 바뀐 때다. diverged 는 최신 사본의 옛 버전도 아닌 '갈라진' 사본이다."""
    copies: Dict[str, List[Dict]] = {}
    cache = load_cache(P)
    wts = [w for w in worktrees(P) if w.path.is_dir()]     # 폴더를 지운(prunable) worktree 의 브랜치는 브랜치로 훑는다
    checked_out = {w.branch for w in wts if w.branch}
    live_refs: set = set()
    live_revs: set = {w.head for w in wts if w.head}
    for w in wts:
        for n in worktree_notes(P, w, cache):
            title, status = parse_note(n["text"])
            copies.setdefault(n["rel"].split("/")[2], []).append(dict(
                n, where="worktree", branch=w.branch or "(detached)", title=title,
                status="읽기 실패" if n["unreadable"] else status))
    refs = git(["for-each-ref", "--format=%(refname)\t%(objectname)", "refs/heads", "refs/remotes/origin/main"],
               P.main) or ""
    for line in refs.splitlines():
        try:
            ref, sha = line.split("\t")
        except ValueError:
            continue
        short = ref.replace("refs/heads/", "", 1).replace("refs/remotes/", "", 1)
        if short in checked_out:
            continue
        live_refs.add(ref)
        live_revs.add(sha)
        notes = branch_notes(P, ref, sha, cache) or []
        bad = set(cache.get("bad_blobs", []))
        for n in notes:
            unreadable = n["blob"] in bad
            text = "" if unreadable else cache.get("blobs", {}).get(n["blob"], "")
            title, status = parse_note(text)
            copies.setdefault(nfc(n["rel"]).split("/")[2], []).append(dict(
                n, where="branch", ref=short, branch=short, text=text, title=title,
                status="읽기 실패" if unreadable else status, dirty=False, unreadable=unreadable))
    adopted = load_adopted(P)
    for name, cs in copies.items():
        order_copies(P, cs, cache, adopted.get(name, set()))
    prune_cache(cache, live_refs, live_revs)
    with contextlib.suppress(OSError):
        write_if_changed(P.cache, json.dumps(cache, ensure_ascii=False))
    return copies


def order_copies(P: Paths, cs: List[Dict], cache: Dict, old: set) -> None:
    """최신 사본을 맨 앞에 둔다.
    1) 내용상 뒤처진 사본은 후보에서 뺀다: 다른 사본이 거쳐 온 옛 버전(cherry-pick·rebase 로 시각만 새로워진 것 포함)과
       adopt-note 때 다른 곳으로 옮겨 간 사본(old).
    2) 남은 것 중 노트가 마지막으로 바뀐 때(작성 시각, 고친 파일은 수정 시각)가 가장 늦은 것.
    diverged: 최신과 다르고 뒤처지지도 않은 사본 = 서로 따로 고친 사본."""
    cs.sort(key=lambda c: (c["time"], c["where"] == "worktree"), reverse=True)
    reps: Dict[str, Dict] = {}
    for c in cs:
        if c.get("blob"):
            reps.setdefault(c["blob"], c)          # 같은 내용은 가장 늦은 사본 하나로 본다
    hists: Dict[str, set] = {}

    def hist(blob: str) -> set:
        if blob not in hists:
            r = reps[blob]
            hists[blob] = (note_history(P, r["rev"], r["rel"], cache) if r.get("rev") else None) or set()
        return hists[blob]

    behind: set = set()
    if len(reps) > 1:
        fresh = set(reps) - old
        for b in reps:
            if (b in old and fresh) or any(o != b and b in hist(o) for o in reps):
                behind.add(b)
    for i, c in enumerate(cs):
        if c.get("blob") and c["blob"] not in behind:
            if i:
                cs.insert(0, cs.pop(i))
            break
    best = cs[0]
    for c in cs:
        c["diverged"] = bool(c is not best and c.get("blob") and best.get("blob") and c["blob"] != best["blob"]
                             and c["blob"] not in behind and c["blob"] not in old)


def load_adopted(P: Paths) -> Dict[str, set]:
    try:
        data = json.loads(read_text(P.adopted_blobs) or "{}")
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: set(v) for k, v in data.items() if isinstance(v, list)}


def remember_adopted(P: Paths, name: str, blobs: List[str]) -> None:
    """adopt-note 때 있던 사본들의 내용(blob)을 '옛 버전'으로 적어 둔다. 복사는 git 이력에 안 남기 때문이다."""
    with file_lock(P.runtime / "seen.lock"):
        data = {k: sorted(v) for k, v in load_adopted(P).items()}
        data[name] = sorted(set(data.get(name, [])) | {b for b in blobs if b})
        atomic_write(P.adopted_blobs, json.dumps(data, ensure_ascii=False))


def location(c: Dict) -> str:
    if c["where"] == "worktree":
        return f"`{c['path']}` (브랜치 `{c['branch']}`)"
    return f"`git show {c['ref']}:{c['rel']}` (worktree 없는 브랜치)"


def is_done(c: Dict) -> bool:
    return c["status"].startswith("완료")


def index_lines(P: Paths, copies: Dict[str, List[Dict]], limit: Optional[int] = None) -> List[str]:
    rows = []
    for name, cs in copies.items():
        best = cs[0]
        diverged = [c for c in cs[1:] if c.get("diverged")]
        reopened = [c for c in diverged if not is_done(c)]
        if is_done(best) and not reopened:
            continue
        if is_done(best):
            extra = f" · 주의: 다른 사본에서는 열려 있음 {location(reopened[0])}"
        elif diverged:
            extra = f" · 따로 고친 사본 {len(diverged)}개(`lint`)"
        else:
            extra = ""
        status = best["status"][:60] or "Status 줄 없음"
        title = best["title"] or name
        rows.append((best["time"], f"- {title} — {status}: {location(best)}{extra}"))
    rows.sort(reverse=True)
    lines = [r for _, r in rows]
    if limit is not None and len(lines) > limit:
        lines = lines[:limit] + [f"- … 외 {len(lines) - limit}건: `{P.tool()} index` 로 전체를 본다"]
    return lines or ["- (진행 중인 이슈 없음)"]


def render_index(P: Paths, copies: Dict[str, List[Dict]]) -> str:
    return "\n".join([INDEX_START] + index_lines(P, copies, INDEX_MAX_ROWS) + [INDEX_END])


def backup_notes(P: Paths, copies: Dict[str, List[Dict]]) -> None:
    """커밋 안 된 worktree 노트를 이슈별·내용 해시별로 남긴다. worktree 를 지워도 되살릴 수 있게."""
    for name, cs in copies.items():
        for c in cs:
            if c["where"] != "worktree" or not c.get("dirty") or not c.get("blob") or not c.get("text"):
                continue
            d = P.note_backups / name
            f = d / f"{c['blob']}.md"
            if f.exists():
                continue
            with contextlib.suppress(OSError):
                atomic_write(f, c["text"])
                for old in sorted(d.glob("*.md"), key=lambda p: p.stat().st_mtime)[:-NOTE_BACKUP_KEEP]:
                    old.unlink()


def apply_index(text: str, block: str) -> str:
    m = index_match(text)
    if m:
        return text[:m.start()] + block + text[m.end():]
    if not text.strip():
        return "## Active Issues\n\n" + block + "\n"
    if re.search(r"^## Active Issues\s*$", text, re.MULTILINE):
        return re.sub(r"^(## Active Issues\s*\n)", lambda m: m.group(1) + "\n" + block + "\n", text,
                      count=1, flags=re.MULTILINE)
    return text.rstrip("\n") + "\n\n## Active Issues\n\n" + block + "\n"


def index_match(text: str) -> Optional["re.Match[str]"]:
    """자동 인덱스 블록: 줄 맨 앞의 표시 한 쌍 중 코드 블록(```) 밖의 첫 번째. 글 속 예시는 아니다."""
    for m in INDEX_BLOCK_RE.finditer(text):
        if len(re.findall(r"^\s*```", text[:m.start()], re.MULTILINE)) % 2 == 0:
            return m
    return None


def strip_index(text: str) -> str:
    """코드 블록 밖의 자동 인덱스 블록을 모두 뺀다."""
    while True:
        m = index_match(text)
        if not m:
            return text
        text = text[:m.start()] + text[m.end():]


def write_index(P: Paths, copies: Dict[str, List[Dict]]) -> bool:
    """잠금 안에서 부른다. 개인 지침을 못 읽으면 ReadError(빈 내용으로 덮어쓰지 않는다)."""
    backup_notes(P, copies)
    if P.local_md.is_symlink() or local_md_tracked(P):
        return False                    # 링크·git 이 관리하는 파일은 사람·팀의 것이라 고치지 않는다(lint 가 알린다)
    try:
        before = P.local_md.stat()
    except FileNotFoundError:
        return False
    text = read_strict(P.local_md)
    if text is None:
        return False
    new = apply_index(text, render_index(P, copies))
    if new == text:
        return False
    if text.strip() and not index_match(text):
        backup_local(P)                 # 사람이 쓰던 파일에 처음 인덱스를 넣기 전에 백업
    now = P.local_md.stat()
    if (now.st_mtime_ns, now.st_size) != (before.st_mtime_ns, before.st_size):
        return False                    # 읽는 사이 사람이 고쳤다 → 이번에는 건너뛴다(다음 훅이 다시 만든다)
    atomic_write(P.local_md, new)
    return True


def local_md_tracked(P: Paths) -> bool:
    """개인 지침이 git 이 관리하는 파일인가(그러면 팀 파일이라 자동 인덱스를 넣지 않는다). git 을 못 부르면 아니다."""
    out = git(["ls-files", "--", P.local_md.name], P.main)
    return bool(out and out.strip())


def refresh_index(P: Paths, wait: Optional[float] = None) -> bool:
    """인덱스를 다시 만든다. wait=None 이면 잠금을 기다린다. 숫자면 그만큼만 기다리고, 못 잡으면
    '한 번 더 만들 것' 표시만 남기고 돌아간다. 잠금을 잡은 쪽이 끝난 뒤 그 표시를 보고 한 번 더 만든다."""
    if not P.local_md.is_file():
        return False
    changed = False
    with file_lock(P.lock, wait) as got:
        if not got:
            with contextlib.suppress(OSError):
                P.refresh_pending.touch()
            return False
        for _ in range(3):
            with contextlib.suppress(OSError):
                P.refresh_pending.unlink()
            try:
                changed = write_index(P, collect_notes(P)) or changed
            except ReadError:
                log_error(P, "refresh_index: AGENTS.local.md 를 못 읽어 인덱스를 고치지 않았다")
                return False
            if not P.refresh_pending.exists():
                break
    return changed


# ---------------------------------------------------------------- 기록 담당 서브에이전트
def latest_terra(P: Paths) -> Optional[str]:
    """Codex 모델 목록에서 목록에 보이는 가장 새 Terra(high 지원)를 고른다. 버전을 고정하지 않는다."""
    try:
        data = json.loads(read_text(P.codex_models) or "{}")
    except ValueError:
        return None
    models = data.get("models") if isinstance(data, dict) else data      # 목록 모양이 바뀌어도 멈추지 않는다
    if not isinstance(models, list):
        return None
    best: Optional[Tuple[Tuple[int, ...], str]] = None
    for m in models:
        if not isinstance(m, dict):
            continue
        slug = str(m.get("slug") or "")
        mm = TERRA_RE.fullmatch(slug)
        if not mm or m.get("visibility", "list") != "list":
            continue
        raw = m.get("supported_reasoning_levels")
        levels = [x.get("effort") for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []
        if levels and "high" not in levels:
            continue
        ver = tuple(int(x) for x in mm.group(1).split("."))
        if best is None or ver > best[0]:
            best = (ver, slug)
    return best[1] if best else None


def keeper_texts(P: Paths) -> Optional[Tuple[str, str, str]]:
    """기록 담당 생성 파일 두 개(Claude, Codex)와 Codex 모델. 정본의 {{SKILLS}} 는 지금 쓰는 스킬 폴더로 채운다
    (플러그인 캐시 경로는 업데이트마다 바뀌어서 세션마다 다시 맞춘다)."""
    # 플러그인: 사용자 폴더의 기록 담당 하나를 여러 저장소·두 도구가 같이 쓰므로 저장소마다 다른 절대 경로를 넣지 않는다
    skills_ref = "<메인 체크아웃>/.local/agent-context/skills" if P.plugin else str(P.skills)
    body = read_text(P.keeper_template).strip().replace(TEMPLATE_SKILLS, skills_ref)
    if not body:
        return None
    if "'''" in body:     # TOML 여러 줄 리터럴에 못 넣는다 → 이스케이프한 기본 문자열로
        instructions = "developer_instructions = " + json.dumps(body, ensure_ascii=False) + "\n"
    else:
        instructions = "developer_instructions = '''\n" + body + "\n'''\n"
    current = re.search(r'^model = "([^"]+)"', read_text(P.codex_agent), re.MULTILINE)
    model = latest_terra(P) or (current.group(1) if current else TERRA_FALLBACK)
    desc = ("개인 맥락 기록 담당(issue-notes). 메인 에이전트가 턴 끝 맥락 점검이나 정리 패스를 맡길 때 쓴다. "
            "지금 checkout 의 docs/issues 노트와 개인 지침만 고친다.")
    # 플러그인 스킬은 Claude 에서 '플러그인:스킬' 이름이다. 미리 싣기(skills)가 어느 이름을 받는지 문서에 없어서
    # 두 이름을 다 적는다(없는 이름은 건너뛴다). 본문은 스킬 파일 경로도 알려 주어서 못 실어도 읽을 수 있다.
    names = [f"{PLUGIN_NAME}:{s}" for s in SKILLS] + list(SKILLS) if P.plugin else list(SKILLS)
    where = f"저장소의 {KEEPER_REL}(PR)" if P.plugin else f"메인 체크아웃의 {SCRIPT_REL.split('/scripts/')[0]}/subagents/keeper.md"
    claude = (
        "---\n"
        f"name: {CLAUDE_KEEPER}\n"
        f"description: {desc} (Sonnet, effort high)\n"
        "model: sonnet\n"
        "effort: high\n"
        "tools: Read, Edit, Write, Grep, Glob, Bash\n"
        "skills:\n" + "".join(f"  - {n}\n" for n in names) +
        "color: cyan\n"
        "---\n\n"
        f"<!-- 자동 생성 파일. 고치려면 {where} 를 고친다. issue_notes.py 가 세션마다 맞춘다. -->\n\n"
        + body + "\n")
    codex = (
        f"# 자동 생성 파일. 고치려면 {where} 를 고친다.\n"
        "# model 은 ~/.codex/models_cache.json 의 최신 Terra 로 issue_notes.py 가 세션마다 맞춘다.\n"
        f'name = "{CODEX_KEEPER}"\n'
        f'description = "{desc} (Terra 최신, effort high)"\n'
        f'model = "{model}"\n'
        'model_reasoning_effort = "high"\n'
        + instructions)
    return claude, codex, model


def sync_agents(P: Paths) -> List[str]:
    texts = keeper_texts(P)
    if texts is None:
        return []
    claude, codex, model = texts
    done = []
    for path, text, label in ((P.claude_agent, claude, "Claude"), (P.codex_agent, codex, "Codex")):
        if path.is_file() and not is_generated_keeper(path):
            continue                    # 사람이 직접 쓴 같은 이름의 에이전트는 덮지 않는다(lint 가 알린다)
        new = not path.exists()
        if write_if_changed(path, text):
            extra = f" (model {model})" if label == "Codex" else ""
            done.append(f"{label} 기록 담당 {'새로 만듦' if new else '맞춤'} {path.name}{extra}")
    return done


# ---------------------------------------------------------------- 훅 설정
def hook_command(P: Paths, tool: str) -> str:
    """스크립트가 없거나 실패해도 exit 0 으로 끝난다. UserPromptSubmit 에서 exit 2 는 '프롬프트 차단'이라
    파일 하나가 사라져도 모든 메시지가 막히지 않게 한다. 두 도구 모두 command 를 셸로 실행한다.
    개인용: 이 사람의 스크립트 절대 경로(개인 설정 파일에만 들어간다. 모양이 그대로라 Codex 를 다시 신뢰할 필요 없다).
    플러그인 훅(plugin_hook_command)은 플러그인 폴더 기준 경로를 쓴다."""
    s = shlex.quote(str(P.script))
    return f"[ -f {s} ] && /usr/bin/python3 {s} hook {tool} || true"


def plugin_hook_command(tool: str) -> str:
    """플러그인 훅 파일(hooks/*.json)에 넣는 명령. 두 도구 모두 CLAUDE_PLUGIN_ROOT 를 준다(Codex 는 호환용으로).
    /usr/bin/python3 가 없으면 PATH 의 python3. 스크립트가 없거나 실패해도 exit 0 으로 끝난다."""
    return ('PY=/usr/bin/python3; [ -x "$PY" ] || PY=python3; '
            f'"$PY" "${{CLAUDE_PLUGIN_ROOT}}/{HOOK_IN_PLUGIN}" hook {tool} || true')


def plugin_hook_file(tool: str) -> Dict:
    """플러그인에 커밋하는 훅 파일 내용. selftest 가 저장소의 파일과 같은지 본다(손으로 고치면 어긋난다)."""
    spec = (claude_hook_spec if tool == "claude" else codex_hook_spec)(plugin_hook_command(tool))
    labels = {
        "SessionStart": "맥락 불러오기",
        "UserPromptSubmit": "요청 기록",
        "PostToolUse": "도구 사용 기록",
        "PostToolUseFailure": "도구 오류 기록",
        "Stop": "턴 끝 점검",
        "SessionEnd": "세션 종료 기록",
    }
    for event, groups in spec.items():
        status_message = f"Issue Notes · {labels[event]}"
        for group in groups:
            for hook in group["hooks"]:
                hook["statusMessage"] = status_message
    return {"description": f"{PLUGIN_NAME} context hooks ({tool}).", "hooks": spec}


def claude_hook_spec(cmd: str) -> Dict[str, List[Dict]]:
    """도구 세기(PostToolUse)는 동기로 돈다. 백그라운드면 Stop 이 마지막 도구를 못 볼 수 있다.
    무거운 인덱스 재생성만 따로 떼어 백그라운드로 돌린다(spawn_refresh)."""

    def group(timeout: int, matcher: Optional[str] = None) -> Dict:
        hook: Dict = {"type": "command", "command": cmd, "timeout": timeout}
        return {"matcher": matcher, "hooks": [hook]} if matcher is not None else {"hooks": [hook]}
    return {
        "SessionStart": [group(20)],
        "UserPromptSubmit": [group(5)],
        "PostToolUse": [group(10, "*")],
        "PostToolUseFailure": [group(10, "*")],
        "Stop": [group(10)],
        "SessionEnd": [group(5)],
    }


def codex_hook_spec(cmd: str) -> Dict[str, List[Dict]]:
    return {
        "SessionStart": [{"hooks": [{"type": "command", "command": cmd, "timeout": 20,
                                     "statusMessage": "개인 맥락 불러오는 중",
                                     "additionalContextLimit": 20000}]}],
        "UserPromptSubmit": [{"hooks": [{"type": "command", "command": cmd, "timeout": 5}]}],
        "PostToolUse": [{"hooks": [{"type": "command", "command": cmd, "timeout": 10}]}],
        "Stop": [{"hooks": [{"type": "command", "command": cmd, "timeout": 10}]}],
        "SessionEnd": [{"hooks": [{"type": "command", "command": cmd, "timeout": 3}]}],   # Codex 상한 3초
    }


def merge_hooks(existing: Dict, spec: Dict[str, List[Dict]]) -> Dict:
    """우리 훅(issue_notes.py)만 바꾸고 다른 설정과 훅은 그대로 둔다.
    같은 그룹에 다른 훅이 같이 있어도 그 훅은 남긴다. spec 에서 빠진 이벤트의 우리 훅은 지운다."""
    out = dict(existing)
    hooks = dict(out.get("hooks") or {})
    for event in sorted(set(hooks) | set(spec)):
        kept = []
        for g in hooks.get(event) or []:
            if not isinstance(g, dict) or not isinstance(g.get("hooks"), list):
                kept.append(g)
                continue
            others = [h for h in g["hooks"] if not is_our_hook(h)]
            if others:
                kept.append(dict(g, hooks=others))
            elif not g["hooks"]:
                kept.append(g)
        merged = kept + spec.get(event, [])
        if merged:
            hooks[event] = merged
        else:
            hooks.pop(event, None)
    out["hooks"] = hooks
    return out


def has_our_hooks(path: Path) -> bool:
    """설정 파일의 hooks 안에 이 플러그인 훅이 있는가(권한 규칙 등 다른 곳의 글자는 보지 않는다)."""
    try:
        data = json.loads(read_text(path) or "{}")
    except ValueError:
        return False
    return isinstance(data, dict) and is_our_hook(data.get("hooks") or {})


def is_our_hook(obj: object) -> bool:
    """개인용 사본의 훅인가: 그 스크립트 경로와 `hook claude|codex` 가 같이 있어야 한다.
    이름만 같은 다른 사람의 스크립트(예: ~/tools/issue_notes.py sync)는 우리 훅이 아니다."""
    names = "|".join(re.escape(n) for n in HOOK_SCRIPT_NAMES)
    pat = re.compile(r"(?:^|[\s\"'/=])(?:" + names + r")[\"']?\s+hook\s+(?:claude|codex)(?=$|[\s;&|)\"'])")
    return any(pat.search(s) for s in strings(obj))


def local_hook_files(P: Paths) -> List[Path]:
    """개인 설정(메인 체크아웃과 각 worktree 의 settings.local.json). 앱이 worktree 를 만들 때 복사해 간다."""
    files = [P.claude_settings_local]
    for w in worktrees(P):
        f = w.path / ".claude" / "settings.local.json"
        if f not in files:
            files.append(f)
    return files


def personal_hook_files(P: Paths, tool: str) -> List[Path]:
    """개인용 훅이 등록된(될) 파일. Claude: 메인·각 worktree 의 settings.local.json, Codex: 메인의 .codex/hooks.json."""
    return local_hook_files(P) if tool == "claude" else [P.codex_hooks]


CODEX_EVENT_KEYS = {"session_start": "SessionStart", "user_prompt_submit": "UserPromptSubmit",
                    "post_tool_use": "PostToolUse", "stop": "Stop", "session_end": "SessionEnd"}


def codex_trusted_events(P: Paths) -> set:
    """Codex 가 이 플러그인 훅 중 신뢰(trust)해서 켜 둔 이벤트. Codex 는 훅마다 따로 신뢰하고 끌 수 있다.
    ~/.codex/config.toml 의 [hooks.state."<플러그인>@<목록>:hooks/hooks.codex.json:<이벤트>:i:j"] 를 읽는 어림값."""
    head = re.compile(r'\[hooks\.state\."' + re.escape(PLUGIN_NAME) + r'@[^:"]+:[^"]*hooks\.codex\.json:([a-z_]+):\d+:\d+"\]$')
    info: Dict[str, List[bool]] = {}
    cur: Optional[str] = None
    for line in read_text(P.codex_home / "config.toml").splitlines():
        s = line.strip()
        if s.startswith("["):
            m = head.match(s)
            cur = m.group(1) if m else None
            if cur:
                info.setdefault(cur, [False, False])            # [신뢰함, 끔]
        elif cur and re.match(r"trusted_hash\s*=", s):
            info[cur][0] = True
        elif cur and re.match(r"enabled\s*=\s*false\b", s):
            info[cur][1] = True
    return {CODEX_EVENT_KEYS[k] for k, (ok, off) in info.items() if k in CODEX_EVENT_KEYS and ok and not off}


def plugin_fingerprint(root: Path) -> str:
    """플러그인 판 구별 값: 폴더 + 훅 파일·스크립트의 크기·시각. Codex 는 훅 정의나 플러그인 내용이 바뀌면
    그 훅을 다시 신뢰(trust)받기 전에는 조용히 건너뛴다(config.toml 의 옛 신뢰 기록은 남는다). 그래서 신뢰 기록이 아니라
    '이 판으로 실제로 돌았나'를 본다."""
    root = root.resolve()
    h = hashlib.sha256(str(root).encode())
    for f in sorted(root.rglob("*")):   # 플러그인 폴더 전체(Codex 는 어느 파일이 바뀌어도 다시 신뢰받게 한다)
        if "__pycache__" in f.parts or f.name == ".DS_Store" or not f.is_file():
            continue
        try:
            h.update(str(f.relative_to(root)).encode() + b"\0" + f.read_bytes() + b"\0")
        except OSError:
            h.update(str(f.relative_to(root)).encode() + b"\0-\0")
    return h.hexdigest()[:24]


def record_codex_seen(P: Paths, event: str) -> None:
    """Codex 플러그인 훅이 이 판으로 돌았다고 적는다(이벤트별). 바뀐 것이 없으면 쓰지 않는다."""
    if not P.plugin or P.plugin_root is None or event not in CODEX_EVENT_KEYS.values():
        return
    fp = plugin_fingerprint(P.plugin_root)
    with file_lock(P.runtime / "codex-seen.lock", 2.0) as got:   # 동시 이벤트가 서로의 기록을 덮지 않게
        if not got:
            return
        try:
            data = json.loads(read_text(P.codex_seen) or "{}")
        except ValueError:
            data = {}
        if not isinstance(data, dict) or data.get(event) == fp:
            return
        data[event] = fp
        with contextlib.suppress(OSError):
            atomic_write(P.codex_seen, json.dumps(data, ensure_ascii=False))


def installed_codex_root(P: Paths) -> Optional[Path]:
    """Codex 에 설치된 이 플러그인 폴더(<CODEX_HOME>/plugins/cache/<목록>/<플러그인>/<판>). 여럿이면 가장 새 것."""
    roots = [d for d in (P.codex_home / "plugins" / "cache").glob(f"*/{PLUGIN_NAME}/*")
             if (d / ".codex-plugin" / "plugin.json").is_file()]
    return max(roots, key=lambda d: d.stat().st_mtime) if roots else None


def codex_hooks_not_current(P: Paths) -> Tuple[List[str], List[str]]:
    """(지금 설치된 판으로 아직 안 돈 이벤트 중 예전 판으로는 돈 것, 한 번도 안 돈 것)."""
    root = installed_codex_root(P)
    if root is None:
        return [], []
    fp = plugin_fingerprint(root)
    try:
        seen = json.loads(read_text(P.codex_seen) or "{}")
    except ValueError:
        seen = {}
    seen = seen if isinstance(seen, dict) else {}
    events = list(CODEX_EVENT_KEYS.values())
    stale = [e for e in events if seen.get(e) and seen.get(e) != fp]
    never = [e for e in events if not seen.get(e)]
    return stale, never


def codex_disabled_events(P: Paths) -> List[str]:
    """Codex `/hooks` 에서 꺼 둔(enabled = false) 이 플러그인 훅의 이벤트."""
    head = re.compile(r'\[hooks\.state\."' + re.escape(PLUGIN_NAME) + r'@[^:"]+:[^"]*hooks\.codex\.json:([a-z_]+):\d+:\d+"\]$')
    off: List[str] = []
    cur: Optional[str] = None
    for line in read_text(P.codex_home / "config.toml").splitlines():
        s = line.strip()
        if s.startswith("["):
            m = head.match(s)
            cur = m.group(1) if m else None
        elif cur and re.match(r"enabled\s*=\s*false\b", s) and CODEX_EVENT_KEYS.get(cur) not in off:
            off.append(CODEX_EVENT_KEYS.get(cur, cur))
    return off


def drop_our_hooks(existing: Dict, events: Optional[set] = None) -> Dict:
    """우리 훅만 뺀다(다른 훅·설정은 둔다). events 가 있으면 그 이벤트에서만 뺀다."""
    if events is None:
        return merge_hooks(existing, {})
    out = dict(existing)
    hooks = dict(out.get("hooks") or {})
    for ev in [e for e in list(hooks) if e in events]:
        kept = merge_hooks({"hooks": {ev: hooks[ev]}}, {})["hooks"]
        if ev in kept:
            hooks[ev] = kept[ev]
        else:
            hooks.pop(ev)
    out["hooks"] = hooks
    return out


def clean_personal_hooks(P: Paths, tools: Tuple[str, ...], codex_events: Optional[set] = None) -> List[str]:
    """플러그인 모양: 개인 설정에 남은 이 플러그인 훅을 지운다(플러그인 훅과 두 번 돌지 않게). 다른 훅·설정은 둔다.
    codex_events 가 있으면 Codex 는 그 이벤트(플러그인 훅을 신뢰해 켠 것)만 지운다. 나머지는 개인 훅이 계속 돈다."""
    done = []
    for tool in tools:
        events = codex_events if tool == "codex" else None
        for f in personal_hook_files(P, tool):
            if not has_our_hooks(f):
                continue
            if f.is_symlink():          # 사람이 링크로 둔 설정(dotfiles 등): 링크를 파일로 바꾸지 않는다
                done.append(f"링크인 개인 설정이라 훅을 직접 지워야 한다: {f}")
                continue
            try:
                before = f.stat()
                raw = read_strict(f) or ""
                existing = json.loads(raw or "{}")
            except (OSError, ReadError, ValueError):
                continue
            if not isinstance(existing, dict):
                continue
            new_text = json.dumps(drop_our_hooks(existing, events), ensure_ascii=False, indent=2) + "\n"
            if raw == new_text:
                continue
            keep = private_dir(P.backups / "hook-configs") / f"{stamp()}-{re.sub(r'[^A-Za-z0-9_.-]', '_', str(f))}"
            keep.write_text(raw, encoding="utf-8")      # 지우기 전에 원본 설정을 남긴다
            with contextlib.suppress(OSError):
                os.chmod(keep, 0o600)
            try:
                now = f.stat()
            except OSError:
                continue
            if (now.st_mtime_ns, now.st_size) != (before.st_mtime_ns, before.st_size):
                done.append(f"개인 설정이 그새 바뀌어 이번에는 훅을 안 지웠다(다음 세션에 다시): {f}")
                continue                # 다른 세션이 방금 고쳤다(권한 규칙 등) → 덮지 않는다
            if write_if_changed(f, new_text):
                what = "" if events is None else "(" + ", ".join(sorted(events)) + ")"
                done.append(f"개인 설정의 이 플러그인 훅 지움{what}(플러그인 훅이 대신) {f}")
    return done


def write_hook_configs(P: Paths) -> List[str]:
    """개인용 모양의 훅 등록. 플러그인 모양은 플러그인이 훅을 주므로 아무것도 쓰지 않는다."""
    if P.plugin:
        return []
    done = []
    targets = [(P.claude_settings, claude_hook_spec(hook_command(P, "claude")), {}),
               (P.codex_hooks, codex_hook_spec(hook_command(P, "codex")), {"description": HOOK_DESC})]
    for path, spec, extra in targets:
        try:
            existing = json.loads(read_strict(path) or "{}")
        except ReadError as e:
            raise SystemExit(f"설정 파일을 못 읽어서 손대지 않았다(손으로 확인한 뒤 다시): {e}")
        except ValueError:
            raise SystemExit(f"JSON을 못 읽는다(손으로 고친 뒤 다시): {path}")
        if not isinstance(existing, dict):
            raise SystemExit(f"설정 파일이 JSON 객체가 아니다(손으로 고친 뒤 다시): {path}")
        base = dict(extra, **existing)
        merged = merge_hooks(base, spec)
        if write_if_changed(path, json.dumps(merged, ensure_ascii=False, indent=2) + "\n"):
            done.append(f"훅 등록 {path}")
    return done


# ---------------------------------------------------------------- 자동 복구·설치
def exclude_patterns(P: Paths) -> Tuple[str, ...]:
    if not P.plugin:
        return EXCLUDE_PATTERNS
    return PLUGIN_EXCLUDE_PATTERNS + (("/CLAUDE.md",) if P.claude_md.is_symlink() else ())


def fill_template(P: Paths, text: str) -> str:
    return text.replace(TEMPLATE_MAIN, str(P.main)).replace(TEMPLATE_TOOL, P.tool())


def point_link(P: Paths, link: Path, target: Path, only_missing: bool = False) -> List[str]:
    """link 를 target 으로 맞춘다. 사람이 둔 실제 파일·폴더는 건드리지 않는다. 바꿔치기는 한 번에 한다
    (다른 세션이 읽는 중이어도 깨지지 않게). 없거나 끊긴 링크를 고쳤을 때만 알린다. 멀쩡한 링크를 다른 설치본으로
    옮기는 것(Claude·Codex 캐시를 번갈아, 플러그인 업데이트)은 조용히 한다. only_missing 이면 멀쩡한 링크는 두다."""
    if link.is_symlink():
        with contextlib.suppress(OSError):
            if os.readlink(link) == str(target):
                return []
        if only_missing and link.exists():
            return []
    elif link.exists():
        return []
    broken = not link.exists()
    link.parent.mkdir(parents=True, exist_ok=True)
    tmp = link.with_name(f".{link.name}.{os.getpid()}.{time.time_ns()}")
    tmp.symlink_to(target)
    os.replace(tmp, link)
    return [f"링크 {link.relative_to(P.main)} → {target}"] if broken else []


def add_excludes(P: Paths) -> List[str]:
    """이 도구가 만드는 개인 파일을 .git/info/exclude 에 넣는다(개인용, 모든 worktree 가 같이 쓴다)."""
    return add_exclude_lines(P, list(exclude_patterns(P)))


def add_exclude_lines(P: Paths, patterns: List[str]) -> List[str]:
    """.git/info/exclude 에 줄을 더한다(없는 것만). .git/info 가 없으면(템플릿 없이 만든 저장소) 만든다."""
    if not P.exclude.parent.is_dir():
        if not (P.main / ".git").is_dir():
            return []
        P.exclude.parent.mkdir(parents=True, exist_ok=True)
    lines = read_text(P.exclude).splitlines()
    missing = [p for p in patterns if p not in lines]
    if not missing:
        return []
    add = ([""] if lines and lines[-1].strip() else []) + ([EXCLUDE_HEADER] if EXCLUDE_HEADER not in lines else []) + missing
    with open(P.exclude, "a", encoding="utf-8") as f:
        f.write("\n".join(add) + "\n")
    return [".git/info/exclude 에 " + ", ".join(missing)]


def private_dir(path: Path) -> Path:
    """나만 읽는 폴더(0700). 백업에는 개인 설정·지침이 들어간다."""
    path.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(path, 0o700)
    return path


def runtime_ok(P: Paths) -> bool:
    """실행 기록 폴더(.local/agent-context)가 저장소 안에 있나. 링크로 밖을 가리키면 쓰지 않는다."""
    with contextlib.suppress(OSError, RuntimeError):
        for d in (P.main / ".local", P.runtime):
            if d.exists() or d.is_symlink():
                if not is_within(d, P.main):
                    return False
        return True
    return False


def ensure_runtime(P: Paths) -> None:
    """실행 기록 폴더(.local/agent-context)를 처음 만들기 전에 git 제외 목록부터 넣는다(커밋에 섞이지 않게)."""
    if P.runtime.exists():
        return
    with contextlib.suppress(OSError):
        add_excludes(P)
        P.runtime.mkdir(parents=True, exist_ok=True)


def ensure_tool_link(P: Paths, only_missing: bool = False) -> List[str]:
    """스킬의 `T=` 줄이 부르는 고정 링크(와 플러그인이면 스킬 폴더 링크)를 지금 설치본으로 맞춘다."""
    target = P.script
    if not target.is_file():
        return []
    if not os.access(target, os.X_OK):          # 플러그인 캐시로 복사하며 실행 비트를 잃으면 `"$T" 명령` 이 안 된다
        with contextlib.suppress(OSError):
            os.chmod(target, target.stat().st_mode | 0o111)
    done = point_link(P, P.tool_link, target, only_missing)
    if P.plugin:
        done += point_link(P, P.skills_link, P.skills, only_missing)
    return done


def plugin_installed(P: Paths, tool: str) -> bool:
    """이 사람이 그 도구에 이 플러그인을 설치했는가(설치 기록 파일을 읽는 어림값)."""
    if tool == "claude":
        return f'"{PLUGIN_NAME}@' in read_text(P.claude_home / "plugins" / "installed_plugins.json")
    return f'[plugins."{PLUGIN_NAME}@' in read_text(P.codex_home / "config.toml")


def is_generated_keeper(path: Path) -> bool:
    return path.is_file() and "자동 생성 파일" in read_text(path)


def personal_leftovers(P: Paths) -> List[Path]:
    """플러그인 모양에서 남은 개인용 설치(`retire-personal` 이 치운다): 개인 훅이 든 설정, 스킬 사본·링크,
    프로젝트에 만든 기록 담당. 같은 이름의 프로젝트 기록 담당은 사용자 폴더의 것보다 먼저 쓰여서 옛 정의가 돈다."""
    out: List[Path] = [f for t in ("claude", "codex") for f in personal_hook_files(P, t) if has_our_hooks(f)]
    out += [P.agents_skills / n for n in SKILLS
            if (P.agents_skills / n).is_symlink() and not is_tracked(P.main, P.agents_skills / n)]
    for top in checkout_tops(P):
        cands = [top / ".claude" / "skills" / n for n in SKILLS
                 if (top / ".claude" / "skills" / n).exists() or (top / ".claude" / "skills" / n).is_symlink()]
        cands += [f for f in (top / ".claude" / "agents" / f"{CLAUDE_KEEPER}.md",) if is_generated_keeper(f)]
        if cands:                           # git 이 관리하는 사본(retire 가 건드리지 않는 것)은 남은 설치가 아니다
            tracked = tracked_paths(top, [".claude/skills", ".claude/agents"])
            out += [c for c in cands if tracked is not None and not
                    any(c == top / t or c in (top / t).parents for t in tracked)]
    out += [f for f in (P.project_codex_agent,) if is_generated_keeper(f)]
    return out


def tracked_paths(top: Path, rels: List[str]) -> Optional[List[str]]:
    """top 에서 git 이 관리하는 파일(rels 아래). git 을 못 부르면 None(모두 관리하는 것으로 본다)."""
    out = git(["ls-files", "--"] + rels, top)
    return None if out is None else [ln for ln in out.splitlines() if ln]


def checkout_tops(P: Paths) -> List[Path]:
    tops = [P.main]
    for w in worktrees(P):
        if w.path.is_dir() and w.path.resolve() != P.main.resolve():
            tops.append(w.path)
    return tops


def personal_needles(P: Paths) -> List[str]:
    """올릴 파일에 있으면 안 되는 글자: 이 사람의 메인 체크아웃·홈 경로, auto memory 프로젝트 이름."""
    vals = {str(P.main), str(P.main.resolve()), str(P.agent_home), re.sub(r"[^A-Za-z0-9]", "-", str(P.main))}
    return sorted(v for v in vals if len(v) > 1)


def shareable_files(P: Paths) -> List[Path]:
    """팀에 올리는 파일(스킬 정본). 사람마다 다른 경로가 없어야 한다. 기록 담당 생성 파일은 사람마다 만들어서 뺀다."""
    files: List[Path] = []
    for name in SKILLS:
        d = P.skills / name
        if d.is_dir() and not d.is_symlink():
            files += [f for f in sorted(d.rglob("*")) if f.is_file() and "__pycache__" not in f.parts]
    return files


def portability_problems(P: Paths) -> List[str]:
    # 경로 조각 경계에서만 잡는다(예: 메인이 `/repo` 여도 `issue_notes.py` 는 아니다)
    needles = [re.compile(re.escape(n) + r"(?![\w.-])") for n in personal_needles(P)]
    out = []
    for f in shareable_files(P):
        text = read_text(f)
        if any(n.search(text) for n in needles):
            out.append(str(f.relative_to(P.main)) if is_within(f, P.main) else str(f))
    return out


def repair(P: Paths, tool: Optional[str] = None) -> List[str]:
    """되풀이해도 안전한 개인 파일 복구만 한다(git 제외 파일과 링크). 고친 것의 목록을 돌려준다.
    플러그인 모양에서 그 도구(tool)의 훅이 부른 것이면, 같은 도구의 개인용 훅·Codex 스킬 링크를 치운다
    (플러그인이 대신 주므로 두 번 돌지 않게). 다른 도구 쪽은 그 도구에 플러그인이 없을 수 있어 두고, lint 가 알린다."""
    done: List[str] = []
    P.state.mkdir(parents=True, exist_ok=True)
    # 훅이 부르면 링크를 지금 설치본으로 옮긴다. 명령(install 등)은 없거나 끊긴 링크만 고친다
    # (저장소 사본을 시험으로 돌려도 지금 쓰는 설치본을 가리키는 링크가 그대로).
    done += ensure_tool_link(P, only_missing=tool is None)
    # 개인 지침: 있으면 절대 덮어쓰지 않는다. 없으면 빈 파일로 시작한다(템플릿은 참고만).
    if not P.local_md.exists() and not P.local_md.is_symlink():
        try:
            os.close(os.open(str(P.local_md), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644))   # 이미 있으면 실패(덮지 않음)
            done.append(f"AGENTS.local.md 를 빈 파일로 만듦(참고 템플릿: {P.local_template})")
        except FileExistsError:
            pass
    # CLAUDE.local.md 가 이미 있으면(직접 쓰는 파일이든 링크든) 그대로 둔다. 없을 때만 링크를 만든다.
    if P.local_md.is_file() and symlink(P.claude_local, "AGENTS.local.md"):
        done.append("CLAUDE.local.md → AGENTS.local.md 링크")
    if P.agents_md.is_file() and symlink(P.claude_md, "AGENTS.md"):
        done.append("CLAUDE.md → AGENTS.md 링크(로컬)")
    done += add_excludes(P)
    for name, target in P.external_skills.items():
        if target.is_dir() and symlink(P.project_skills / name, str(target)):
            done.append(f".claude/skills/{name} 링크")
    if P.project_skills.is_dir() and not P.plugin:     # 개인용만: Codex 가 읽게 .agents/skills 에 링크(플러그인은 플러그인이 준다)
        for entry in sorted(P.project_skills.iterdir()):
            if (entry / "SKILL.md").is_file() and symlink(P.agents_skills / entry.name,
                                                          f"../../.claude/skills/{entry.name}"):
                done.append(f".agents/skills/{entry.name} 링크")
    if not cloud_session():             # 클라우드는 사용자 폴더가 세션마다 사라져 기록 담당을 부를 수 없다(만들지 않는다)
        done += sync_agents(P)
    if P.plugin and tool in ("claude", "codex"):
        # Claude 플러그인 훅은 신뢰 단계 없이 돈다 → 지금 도는 것이 곧 켜진 것이라 개인 Claude 훅을 치운다.
        # Codex 는 훅마다 신뢰가 필요하고 플러그인이 바뀌면 조용히 꺼질 수 있어서, 개인 Codex 훅은 자동으로 지우지 않는다
        # (retire-personal 이 '지금 판으로 다섯 훅이 다 돌았나'를 확인한 뒤에 지운다).
        if tool == "claude":
            done += clean_personal_hooks(P, ("claude",))
        if tool == "codex":
            for name in SKILLS:
                link = P.agents_skills / name
                if link.is_symlink() and not is_tracked(P.main, link):
                    link.unlink()
                    done.append(f".agents/skills/{name} 링크 지움(Codex 플러그인 스킬과 겹침)")
    return done


def ensure_worktree_links(P: Paths, top: Path) -> Dict[str, bool]:
    """worktree(메인 체크아웃이 아닌 곳)에 로컬 링크를 만든다. 그 worktree 안에만 쓴다."""
    made = {"claude_md": False, "claude_local": False}
    if top.resolve() == P.main.resolve():
        return made
    if (top / "AGENTS.md").is_file() and not has_claude_md(top):
        made["claude_md"] = symlink(top / "CLAUDE.md", "AGENTS.md")
        if made["claude_md"]:
            add_exclude_lines(P, ["/CLAUDE.md"])     # worktree 에 만든 링크도 커밋에 섞이지 않게
    # 메인 체크아웃 아래 worktree는 상위 폴더의 CLAUDE.local.md를 자동으로 읽는다(2026-11-30 실험).
    if not is_within(top, P.main) and P.local_md.is_file():
        made["claude_local"] = symlink(top / "CLAUDE.local.md", str(P.local_md))
    return made


def install(P: Paths) -> List[str]:
    done = repair(P)
    done += write_hook_configs(P)
    if refresh_index(P):
        done.append("Active Issues 인덱스")
    if not P.last_review.exists():
        P.runtime.mkdir(parents=True, exist_ok=True)
        P.last_review.write_text(today() + "\n", encoding="utf-8")
        done.append("정리 날짜 시작값")
    return done


# ---------------------------------------------------------------- 점검(lint)
class Problem:
    def __init__(self, level: str, msg: str) -> None:
        self.level = level      # error | warn | info
        self.msg = msg

    def __repr__(self) -> str:
        return f"{self.level}: {self.msg}"


def lint(P: Paths, cwd: Optional[Path] = None, copies: Optional[Dict[str, List[Dict]]] = None) -> List[Problem]:
    probs: List[Problem] = []
    err = lambda m: probs.append(Problem("error", m))      # noqa: E731
    warn = lambda m: probs.append(Problem("warn", m))      # noqa: E731
    info = lambda m: probs.append(Problem("info", m))      # noqa: E731
    fix = "→ `install`."

    # 1) 설치 상태
    if P.local_md.is_symlink():
        info(f"개인 지침 {P.local_md} 가 링크다. 사람의 설정이라 그대로 두고, 자동 인덱스는 넣지 않는다.")
    elif not P.local_md.is_file():
        err(f"개인 지침이 없다: {P.local_md} {fix}")
    if P.claude_local.exists() and not points_to(P.claude_local, P.local_md):
        info("직접 쓰는 CLAUDE.local.md 가 있어 그대로 둔다. 개인 지침(AGENTS.local.md)은 Claude 세션 시작 때 훅이 넣는다.")
    elif not P.claude_local.exists():
        warn(f"CLAUDE.local.md 가 없다(AGENTS.local.md 링크를 만든다) {fix}")
    if P.agents_md.is_file() and not P.claude_md.exists():
        warn(f"메인 체크아웃에 CLAUDE.md 링크가 없다 {fix}")
    excl = read_text(P.exclude).splitlines()
    missing = [p for p in exclude_patterns(P) if p not in excl]
    if missing:
        err(".git/info/exclude 에 빠진 줄: " + ", ".join(missing) + f" {fix}")
    if not P.tool_link.exists():            # 다른 설치본(Claude·Codex 캐시)을 가리키는 것은 괜찮다
        warn(f"도구 링크가 없거나 끊겼다: {P.tool_link} → 새 세션을 열거나 `install`.")
    if P.plugin and not P.skills_link.exists():
        warn(f"스킬 폴더 링크가 없거나 끊겼다: {P.skills_link} → 새 세션을 열거나 `install`.")
    if P.plugin and plugin_installed(P, "codex"):
        stale, never = codex_hooks_not_current(P)
        if stale:
            warn("Codex 플러그인이 바뀐 뒤 이 훅이 아직 안 돌았다: " + ", ".join(stale)
                 + ". Codex 는 바뀐 플러그인 훅을 다시 신뢰(trust)받기 전에는 조용히 건너뛴다. "
                   "Codex 에서 `/hooks` 를 열어 다시 신뢰한다.")
        elif never:
            info("Codex 에서 이 플러그인 훅이 아직 한 번도 안 돌았다: " + ", ".join(never)
                 + ". 처음 쓰기 전이면 괜찮다. 안 돌면 Codex `/hooks` 에서 신뢰했는지 본다.")
    for name in SKILLS:
        if not (P.skills / name / "SKILL.md").is_file():
            err(f"스킬이 없다: {P.skills / name}/SKILL.md")
        elif not P.plugin and not (P.agents_skills / name / "SKILL.md").is_file():
            warn(f"Codex 미러 링크가 없다: .agents/skills/{name} {fix}")
    for name, target in P.external_skills.items():
        if target.is_dir() and not (P.project_skills / name / "SKILL.md").is_file():
            warn(f"워크스페이스 스킬 링크가 없다: .claude/skills/{name} → {target} {fix}")
        elif target.is_dir() and not (P.agents_skills / name / "SKILL.md").is_file():
            warn(f"Codex 미러 링크가 없다: .agents/skills/{name} {fix}")
    if P.plugin:
        left = personal_leftovers(P)
        if left:
            both = plugin_installed(P, "claude") and plugin_installed(P, "codex")
            msg = ("예전 개인용 설치가 남아 플러그인과 겹친다(훅이 두 번 돌거나 스킬·기록 담당이 둘): "
                   + ", ".join(str(f) for f in left[:4]) + (f" 외 {len(left) - 4}개" if len(left) > 4 else "")
                   + ". Claude·Codex 둘 다 플러그인을 설치했으면 `retire-personal`.")
            (warn if both else info)(msg)
        if has_our_hooks(P.main / ".claude" / "settings.json"):
            warn("커밋하는 .claude/settings.json 에 이 플러그인 훅이 있어 플러그인 훅과 두 번 돈다. 그쪽 훅을 지운다(팀 파일이라 PR).")
    else:
        if not has_our_hooks(P.claude_settings):
            err(f"Claude 훅이 등록되지 않았다: {P.claude_settings} {fix}")
        if has_our_hooks(P.main / ".claude" / "settings.json"):
            warn("개인용인데 커밋하는 .claude/settings.json 에도 이 플러그인 훅이 있어 두 번 돈다. 그쪽 훅을 지운다(팀 파일이면 PR).")
        try:
            codex = json.loads(read_text(P.codex_hooks) or "{}")
            if "issue_notes.py" not in json.dumps(codex):
                warn(f"Codex 훅이 등록되지 않았다: {P.codex_hooks} {fix}")
        except ValueError:
            err(f"{P.codex_hooks} 가 올바른 JSON이 아니다.")
    leaks = portability_problems(P)
    if leaks:
        warn("팀에 올릴 파일에 이 사람의 경로가 있다: " + ", ".join(leaks[:5])
             + f". 도구는 `{TOOL_DEF}`, 파일은 저장소·메인 체크아웃 기준 상대 경로로 쓴다.")
    try:
        texts = keeper_texts(P)
    except ValueError as e:
        texts = None
        err(str(e))
    if texts is None:
        err(f"기록 담당 정본이 없다: {P.keeper_template}")
    elif cloud_session():
        info("클라우드 세션이라 기록 담당(keeper)을 만들지 않는다. 노트는 issue-notes 절차대로 직접 쓴다.")
    else:
        for path, text, label in ((P.claude_agent, texts[0], "Claude"), (P.codex_agent, texts[1], "Codex")):
            if path.is_file() and not is_generated_keeper(path):
                info(f"{label} 기록 담당 자리에 사람이 쓴 같은 이름 파일이 있어 그대로 둔다: {path}")
            elif read_text(path) != text:
                what = "정본·최신 Terra" if label == "Codex" else "정본"
                warn(f"{label} 기록 담당이 {what} 와 다르다: {path} → `sync-agents`.")
        if latest_terra(P) is None:
            info(f"Codex 모델 목록에서 Terra 를 못 찾았다({P.codex_models}). 마지막 값을 쓴다.")

    # 2) 지금 체크아웃
    if cwd is not None:
        ok, top = in_repo(P, cwd)
        if ok and top is not None:
            if not P.plugin and git(["ls-files", ".claude/skills"], top):
                warn(f"{top} 에 git으로 관리되는 .claude/skills 가 있다. worktree에서 개인 스킬이 가려질 수 있다.")
            if not has_claude_md(top):
                info(f"{top} 에 CLAUDE.md 가 없다. SessionStart 훅이 링크를 만들고 AGENTS.md를 보충한다.")

    # 3) 크기
    local_lines = len(read_text(P.local_md).splitlines())
    if local_lines > LOCAL_MAX_LINES:
        err(f"AGENTS.local.md 가 {local_lines}줄이다(상한 {LOCAL_MAX_LINES}). 정리 패스로 덜어낸다.")
    elif local_lines > LOCAL_WARN_LINES:
        warn(f"AGENTS.local.md 가 {local_lines}줄이다(목표 100, 경고 {LOCAL_WARN_LINES}). 정리 패스로 덜어낸다.")
    if len(read_text(P.agents_md).splitlines()) > TEAM_WARN_LINES:
        info("팀 AGENTS.md 가 200줄을 넘는다. 줄이려면 PR이 필요하다.")
    if len(read_text(P.memory_index).splitlines()) > MEMORY_WARN_LINES:
        warn("auto memory MEMORY.md 가 150줄을 넘는다(200줄 넘으면 잘린다). 합치거나 옮긴다.")

    # 4) 이슈 노트
    if copies is None:
        copies = collect_notes(P)
    if not index_match(read_text(P.local_md)):
        warn("AGENTS.local.md 에 자동 인덱스 블록이 없다 → `index`.")
    for name, cs in copies.items():
        best = cs[0]
        for c in cs:
            if c.get("unreadable"):
                err(f"{name}: 노트를 못 읽는다(UTF-8 아님 또는 권한): {location(c)}. 손으로 확인한다.")
        diverged = [c for c in cs[1:] if c.get("diverged")]
        if is_done(best):
            reopened = [c for c in diverged if not is_done(c)]
            if reopened:
                warn(f"{name}: 최신 사본은 완료인데 {location(reopened[0])} 에서는 열려 있다. 어느 쪽이 맞는지 정한다.")
            continue
        if not best["status"]:
            warn(f"{name}: `> Status:` 줄이 없다. 인덱스에 상태가 안 나온다.")
        if diverged:
            places = ", ".join(c.get("path") or f"{c['ref']}" for c in diverged)
            warn(f"{name}: 따로 고친 사본이 {len(diverged) + 1}개다(옛 버전 사본은 세지 않음). 최신은 {location(best)}. "
                 f"한 곳에서만 고치고 나머지({places})는 병합 때 합친다.")
        age = (time.time() - best["time"]) / 86400
        if age > STALE_DAYS:
            warn(f"{name}: {int(age)}일 동안 안 바뀌었다. 상태를 갱신하거나 닫는다.")
    if P.note_backups.is_dir():
        for d in sorted(P.note_backups.iterdir()):
            files = sorted(d.glob("*.md"), key=lambda p: p.stat().st_mtime) if d.is_dir() else []
            if files and d.name not in copies:
                warn(f"{d.name}: 노트가 어느 worktree·브랜치에도 없고 백업만 남았다(커밋 전에 worktree 를 지움?). "
                     f"최근 백업: {files[-1]} → 살리려면 지금 checkout 의 {NOTES_REL}/{d.name}/notes.md 로 복사한다. "
                     f"필요 없으면 {d} 폴더를 지운다.")
    for w in worktrees(P):
        base = w.path / NOTES_REL
        if base.is_symlink() or (base.exists() and not is_within(base, w.path)):
            warn(f"{base} 가 링크다. 훅은 링크된 노트 폴더를 읽지도 쓰지도 않는다. 실제 폴더로 바꾼다.")
        for wrong in (w.path / ".local" / "issues", w.path / "Documentation" / "issues"):
            if wrong.is_dir() and any(wrong.rglob("*.md")):
                warn(f"이슈 노트가 엉뚱한 곳에 있다: {wrong} → 그 checkout 의 {NOTES_REL}/ 로 옮긴다.")
    return probs


def format_problems(P: Paths, probs: List[Problem], limit: int) -> str:
    label = {"error": "오류", "warn": "경고", "info": "참고"}
    shown = probs[:limit]
    more = len(probs) - len(shown)
    who = ("직접 고치고" if cloud_session()          # 클라우드에는 기록 담당이 없다
           else f"기록 담당(Claude `{CLAUDE_KEEPER}`, Codex `{CODEX_KEEPER}`)에게 맡기고")
    lines = [f"[이슈 노트 점검] 고칠 것 {len(probs)}개. 주 작업을 먼저 하세요. 노트 문제는 {who}, "
             "설치 문제는 `install` 로 고칩니다. 읽기 전용 요청이면 보고만 하세요."]
    lines += [f"- ({label.get(p.level, p.level)}) {p.msg}" for p in shown]
    if more > 0:
        lines.append(f"- … {more}개 더: `{P.tool()} lint`")
    return "\n".join(lines)


def review_due(P: Paths) -> Optional[int]:
    raw = read_text(P.last_review).strip()
    try:
        last = dt.date.fromisoformat(raw)
    except ValueError:
        return None
    days = (dt.date.today() - last).days
    return days if days >= REVIEW_DAYS else None


# ---------------------------------------------------------------- 보충 지침 문구
def personal_context(P: Paths, tool: str) -> str:
    body = strip_comments(read_text(P.local_md))
    if not body:
        return ""
    skills = ", ".join(f"`{P.skills / s / 'SKILL.md'}`" for s in SKILLS[:2])
    if tool == "codex":
        head = (f"[개인 지침] Codex는 `{P.local_md}`(개인, git 제외)를 직접 읽지 않아서 훅이 넣습니다. "
                f"절차가 필요하면 이 스킬 파일을 읽으세요: {skills}. "
                + ("기록은 직접 씁니다(클라우드에는 기록 담당이 없습니다)." if cloud_session()
                   else f"기록은 사용자 지정 에이전트 `{CODEX_KEEPER}`에게 맡깁니다."))
    else:
        head = (f"[개인 지침] Claude 가 이 checkout 에서 개인 지침을 스스로 읽지 않아서 훅이 넣습니다. "
                f"정본: `{P.local_md}`.")
    return head + "\n\n" + body


def agents_bridge(top: Path) -> str:
    body = strip_comments(read_text(top / "AGENTS.md"))
    if not body:
        return ""
    return ("[팀 지침 보충] 이 세션은 시작할 때 `CLAUDE.md`(→ `AGENTS.md` 링크)가 없어서 "
            "팀 규칙을 못 읽었습니다. 링크는 훅이 만들었고 다음 세션부터 자동으로 읽힙니다. "
            f"아래는 `{top / 'AGENTS.md'}` 내용입니다.\n\n" + body)


COMPACT_NOTE = ("[이슈 노트] 컨텍스트가 압축됐습니다. 진행 중인 이슈가 있으면 이슈 노트를 다시 읽고 이어가세요. "
                "압축 전에 알게 된 사실이 노트에 없으면 기록 담당에게 맡겨 남기세요.")


CLOUD_NOTE = ("[이슈 노트] 클라우드 세션입니다. 작업 공간이 끝나면 사라지므로 docs/issues 노트는 작업 브랜치에 같이 커밋·푸시해야 "
              "남습니다. 기록 담당(keeper)은 없으니 노트는 issue-notes 절차대로 직접 씁니다. "
              "AGENTS.local.md·.local/agent-context(후보·점검 기록 포함)는 이 세션에만 있으니, 다음에 볼 것은 노트에 씁니다.")
COMPACT_NOTE_CLOUD = ("[이슈 노트] 컨텍스트가 압축됐습니다. 진행 중인 이슈가 있으면 이슈 노트를 다시 읽고 이어가세요. "
                      "압축 전에 알게 된 사실이 노트에 없으면 직접 노트에 남기세요.")
CLOUD_STOP_NOTE = "클라우드라 기록 담당 없이 직접 쓰고, 노트는 작업 브랜치에 커밋·푸시해야 남습니다."


def review_note(days: int) -> str:
    who = "직접 context-maintainer의 '정리 패스'를 하세요" if cloud_session() \
        else "기록 담당에게 context-maintainer의 '정리 패스'를 맡기세요"
    return (f"[이슈 노트] 맥락 정리 시기입니다(마지막 정리 {days}일 전). 사용자의 주 작업을 먼저 끝내고, "
            f"끝에 {who}. 읽기 전용 요청이면 건너뛰세요.")


# ---------------------------------------------------------------- 훅 처리
def ignored_tool(name: str) -> bool:
    return name in IGNORED_TOOLS or name.startswith(IGNORED_PREFIXES)


def tool_blob(tool_input: object) -> str:
    return tool_input if isinstance(tool_input, str) else json.dumps(tool_input, ensure_ascii=False)


def strings(obj: object) -> Iterator[str]:
    """도구 입력 안의 문자열 값 전부(중첩 포함)."""
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from strings(v)


def command_text(tool_input: object) -> str:
    if isinstance(tool_input, dict):
        for key in ("command", "cmd"):
            v = tool_input.get(key)
            if isinstance(v, str):
                return v
            if isinstance(v, list):
                return " ".join(str(x) for x in v)
    return "\n".join(strings(tool_input))


def edited_paths(name: str, tool_input: object) -> List[str]:
    """편집 도구가 고친 파일. Claude 는 file_path, Codex apply_patch 는 패치 머리줄(*** Update File: ...)."""
    if name not in EDIT_TOOLS:
        return []
    paths: List[str] = []
    if isinstance(tool_input, dict):
        paths += [v for k in ("file_path", "notebook_path") for v in [tool_input.get(k)] if isinstance(v, str)]
    for s in strings(tool_input):
        paths += [m.group(1) or m.group(2) for m in PATCH_FILE_RE.finditer(s)]
    return [p.replace("\\", "/") for p in paths]


def is_context_file(P: Paths, path: str, cwd: str = "") -> bool:
    """맥락 기록으로 치는 파일: 그 저장소 worktree 의 이슈 노트, 그 저장소의 auto memory. 다른 저장소의 노트는 아니다."""
    p = Path(path) if os.path.isabs(path) else Path(cwd or os.getcwd()) / path
    if NOTE_FILE_RE.search(p.as_posix()):
        return any(is_within(p, w.path) for w in worktrees(P) if w.path.is_dir())
    return is_within(p, P.memory_index.parent)


def only_context_files(P: Paths, name: str, tool_input: object, cwd: str = "") -> bool:
    """편집 호출이 맥락 파일(이슈 노트·memory)만 고쳤는지. 기록 담당의 노트 기록은 '작업'으로 세지 않으려고."""
    paths = edited_paths(name, tool_input)
    return bool(paths) and all(is_context_file(P, p, cwd) for p in paths)


def script_calls(cmd: str) -> List[Tuple[str, str]]:
    """셸 명령에서 이 도구를 부른 곳을 모두 찾아 (하위 명령, 다음 인자) 목록으로 돌려준다."""
    return [(sub, args[0] if args else "") for sub, args in script_calls_full(cmd)]


def script_calls_full(cmd: str) -> List[Tuple[str, List[str]]]:
    """셸 명령에서 이 도구를 부른 곳을 모두 찾아 (하위 명령, 그 뒤 인자들) 목록으로 돌려준다.
    따옴표 속 글자(grep 패턴, echo 문자열)는 아니다. `…/issue_notes.py <명령>` 과 문서대로 쓴
    `T=…/issue_notes.py; $T <명령>` 을 모두 알아본다. 한 명령에서 여러 번 불러도 다 본다.
    heredoc 본문과 주석(#…) 속 글자는 명령이 아니라서 보지 않는다."""
    cmd = HEREDOC_RE.sub("<<HEREDOC", cmd)
    try:
        lex = shlex.shlex(cmd, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        tokens = list(lex)              # 주석은 shlex 가 뺀다
    except ValueError:                  # 따옴표가 안 닫힌 명령: 단순한 모양만 본다
        return [(m.group(1), [m.group(2)] if m.group(2) else [])
                for m in re.finditer(r"issue_notes\.py\S*\s+([a-z-]+)(?:\s+(\S+))?", cmd)]
    named = any("issue_notes.py" in t for t in tokens)
    calls: List[Tuple[str, List[str]]] = []
    for i, tok in enumerate(tokens[:-1]):
        if re.match(r"[A-Za-z_]\w*=", tok):
            continue                    # T=…/issue_notes.py 는 정의일 뿐이다
        if tok.endswith("issue_notes.py") or (named and re.fullmatch(r"\$\{?[A-Za-z_]\w*\}?", tok)):
            nxt = tokens[i + 1]
            if nxt and nxt[0] not in ";&|()<>":
                args: List[str] = []
                for a in tokens[i + 2:]:
                    if a and a[0] in ";&|()<>":
                        break
                    args.append(a)
                calls.append((nxt, args))
    return calls


def response_text(resp: object) -> Optional[str]:
    """도구 결과를 글자로. Codex 는 셸 결과를 글자로, Claude 는 객체로 준다. 결과가 없으면 None."""
    if resp is None:
        return None
    return resp if isinstance(resp, str) else json.dumps(resp, ensure_ascii=False)


def deferred_checkpoint(name: str, tool_input: object, resp: object) -> Optional[Tuple[str, str]]:
    """checkpoint 명령이 쓰기를 못 해(Codex 샌드박스 등) '점검 기록 대기' 를 냈으면 (종류, 요약). 훅이 대신 적는다."""
    text = response_text(resp)
    if name not in SHELL_TOOLS or text is None or CHECKPOINT_DEFERRED not in text:
        return None
    if not any(sub == "checkpoint" for sub, _ in script_calls_full(command_text(tool_input))):
        return None                     # checkpoint 를 부른 호출이 아니면(저장한 출력을 cat 등) 기록하지 않는다
    m = re.search(re.escape(CHECKPOINT_DEFERRED) + r" (\w+)(?: — (.*?))? \(훅이 대신 남긴다\)", text.replace("\\n", "\n"))
    if m and m.group(1) in CHECKPOINT_KINDS:
        return m.group(1), (m.group(2) or "").strip()      # CLI 가 받은 실제 인자(셸 변수도 풀린 값)
    for sub, args in script_calls_full(command_text(tool_input)):
        if sub == "checkpoint" and args and args[0] in CHECKPOINT_KINDS:
            return args[0], " ".join(args[1:]).strip()
    return None


def is_keeper_spawn(tool_input: object) -> bool:
    """기록 담당을 부른 호출인지. Claude 는 subagent_type 만 본다(프롬프트에 이름이 들어 있어도 아니다)."""
    if isinstance(tool_input, dict):
        if "subagent_type" in tool_input:
            return bool(KEEPER_RE.fullmatch(str(tool_input.get("subagent_type") or "")))
        ids = [v for k in AGENT_ID_KEYS for v in [tool_input.get(k)] if isinstance(v, str)]
        return any(KEEPER_RE.fullmatch(v) for v in ids)     # 메시지 글자에 이름만 있는 일반 하위 에이전트는 아니다
    return bool(KEEPER_RE.search(tool_blob(tool_input)))


def tool_signal(P: Paths, name: str, tool_input: object, cwd: str = "", resp: object = None) -> str:
    """성공한 도구 호출 하나가 점검 신호인지: checkpoint 명령, 기록 담당 위임, 이슈 노트·memory·개인 지침 쓰기.
    읽기만 한 호출(예: 기록 담당 정의 파일 읽기, checkpoint 글자를 찾는 grep)은 신호가 아니다."""
    if name in AGENT_TOOLS or name.endswith("spawn_agent"):
        return "delegated" if is_keeper_spawn(tool_input) else ""
    if name in SHELL_TOOLS:
        # 결과 글자가 있으면 성공 표시가 있을 때만 신호로 친다(Codex 는 실패해도 종료 코드를 주지 않는다).
        text = response_text(resp)
        calls = script_calls(command_text(tool_input))
        for sub, arg in calls:
            if sub == "checkpoint" and arg in CHECKPOINT_KINDS:
                if text is None or CHECKPOINT_OK in text or CHECKPOINT_DEFERRED in text:
                    return arg
        ok = [sub for sub, _ in calls if sub in SCRIPT_WRITE_SUBCOMMANDS
              and (text is None or DONE_MARK.format(sub) in text)]
        return "updated" if ok else ""
    return "updated" if any(is_context_file(P, p, cwd) for p in edited_paths(name, tool_input)) else ""


def touches_notes(name: str, tool_input: object) -> bool:
    """노트나 브랜치가 바뀌었을 수 있는 호출. 이때 인덱스를 다시 만든다(읽기만 하는 호출은 뺀다)."""
    if any("docs/issues/" in p for p in edited_paths(name, tool_input)):
        return True
    if name not in SHELL_TOOLS:
        return False
    cmd = command_text(tool_input)
    if any(sub in SCRIPT_WRITE_SUBCOMMANDS for sub, _ in script_calls(cmd)) or GIT_MOVES_RE.search(cmd):
        return True
    return "docs/issues" in cmd and re.search(r"\b(mv|cp|rm|mkdir|tee|touch|sed\s+-i|perl\s+-pi)\b|>", cmd) is not None


def spawn_refresh(P: Paths) -> None:
    """인덱스 재생성은 git 을 여러 번 불러 무겁다. 도구 훅을 붙잡지 않게 따로 떼어 돌린다."""
    if os.environ.get("ISSUE_NOTES_INLINE_REFRESH"):
        refresh_index(P)
        return
    try:
        subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "index", "--quiet"], cwd=str(P.main),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True, env=dict(os.environ, ISSUE_NOTES_MAIN=str(P.main)))
    except OSError:
        log_error(P, "spawn_refresh")


def tool_failed(data: Dict) -> bool:
    resp = data.get("tool_response")
    if isinstance(resp, dict):
        code = resp.get("exit_code", resp.get("exitCode"))
        return isinstance(code, int) and code != 0
    return False


def load_seen(P: Paths) -> Dict:
    try:
        data = json.loads(read_text(P.seen) or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def unseen_tail(P: Paths, path: Path, key: str) -> str:
    """path 에서 지난번 세션 시작 알림 뒤에 새로 붙은 부분. 보여 준 위치를 갱신한다(한 번만 보여 준다)."""
    if not path.is_file():
        return ""
    with file_lock(P.runtime / "seen.lock"):
        seen = load_seen(P)
        size = path.stat().st_size
        start = int(seen.get(key, 0) or 0)
        if start > size:
            start = 0                   # 파일을 새로 시작했다(돌림)
        if start == size:
            return ""
        with open(path, "rb") as f:
            f.seek(start)
            chunk = f.read(size - start).decode("utf-8", "replace")
        seen[key] = size
        atomic_write(P.seen, json.dumps(seen))
    return chunk


def candidates_note(P: Paths) -> str:
    """읽기 전용 턴에서 남기지 못한 후보(checkpoint candidate)를 다음 세션에 한 번 보여 준다."""
    items = []
    for line in unseen_tail(P, P.checkpoints, "checkpoints").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("kind") in ("candidate", "unchecked") and rec.get("summary"):
            items.append(rec)
    if not items:
        return ""
    shown = items[-CANDIDATE_SHOW:]
    lines = [f"[이슈 노트] 지난 세션에서 남기지 못한 맥락 {len(items)}건입니다(읽기 전용 턴의 후보, 점검 없이 끝난 세션). "
             "주 작업을 먼저 하세요. 이어서 하는 작업이면 그 노트가 최신인지 확인하고, 남길 만한 것만 "
             + ("직접 노트에 남기세요. " if cloud_session() else "기록 담당에게 맡기세요. ")
             + "이미 반영됐거나 필요 없으면 넘어가세요."]
    label = {"candidate": "후보", "unchecked": "점검 없이 끝남"}
    lines += [f"- {str(r.get('at', ''))[:16]} [{label[r['kind']]}] `{r.get('cwd', '')}`: {r['summary']}"
              for r in shown]
    if len(items) > len(shown):
        lines.append(f"- … {len(items) - len(shown)}개 더: `{P.checkpoints}`")
    return "\n".join(lines)


def errors_note(P: Paths) -> str:
    chunk = unseen_tail(P, P.errors, "errors")
    count = sum(1 for line in chunk.splitlines() if line.startswith("--- "))
    if not count:
        return ""
    return (f"[이슈 노트] 훅 오류가 {count}건 새로 쌓였습니다. 주 작업을 먼저 하고, 시간이 나면 "
            f"`{P.errors}` 끝부분을 보고 원인을 사용자에게 한 줄로 알리세요.")


def update_index(P: Paths, copies: Dict[str, List[Dict]]) -> bool:
    """세션 시작용. 다른 프로세스가 인덱스를 만드는 중이면 오래 기다리지 않고 건너뛴다(그쪽이 만든다).
    오래 기다리다 훅 제한 시간을 넘기면 개인 지침 주입까지 통째로 버려진다."""
    with file_lock(P.lock, INDEX_LOCK_WAIT) as got:
        changed = write_index(P, copies) if got else False
    flush_pending(P)
    return changed


def flush_pending(P: Paths) -> None:
    """index.lock 을 잡은 동안 다른 쪽이 남긴 '한 번 더 만들기' 표시를 처리한다(잠금을 놓은 뒤에 부른다)."""
    if P.refresh_pending.exists():
        spawn_refresh(P)


def claude_reads_local(P: Paths, top: Path) -> bool:
    """Claude 가 이 checkout 에서 개인 지침(AGENTS.local.md)을 스스로 읽나: checkout 이나(메인 아래 worktree 면) 메인의
    CLAUDE.local.md 가 그 파일을 가리킬 때. 직접 쓰는 CLAUDE.local.md 만 있으면 못 읽어서 훅이 넣는다."""
    places = [top / "CLAUDE.local.md"] + ([P.claude_local] if is_within(top, P.main) else [])
    return any(points_to(f, P.local_md) for f in places)


def on_session_start(P: Paths, tool: str, data: Dict) -> Optional[Dict]:
    cwd = Path(data.get("cwd") or os.getcwd())
    ok, top = in_repo(P, cwd)
    project = os.environ.get("CLAUDE_PROJECT_DIR") or ""
    # 세션이 저장소 위 폴더에서 시작했나(지금 cd 로 저장소 안에 있어도). 그러면 Claude 는 저장소 지침을 스스로 못 읽었다
    above = tool == "claude" and cloud_session() and bool(project) and checkout_top(Path(project)) is None
    if not ok and cloud_session():      # 저장소 위 폴더에서 시작한 클라우드 세션: 찾은 메인 체크아웃에서 시작한 것으로 본다
        cwd = P.main
        ok, top = in_repo(P, cwd)
        above = True                    # Claude 는 저장소의 CLAUDE.md·CLAUDE.local.md 를 스스로 읽지 않았다
    if not ok:
        return None
    parts: List[str] = []
    failed: List[str] = []

    def step(name: str, fn, default=None):  # type: ignore[no-untyped-def]
        """한 단계가 실패해도 나머지(특히 개인 지침 주입)는 돈다. 실패는 오류 로그와 알림으로 남긴다."""
        try:
            return fn()
        except Exception:
            log_error(P, f"SessionStart {tool} {name}")
            failed.append(name)
            return default

    had_claude_md = top is not None and not above and has_claude_md(top)
    had_local = top is not None and not above and claude_reads_local(P, top)
    personal = ""
    fixed = step("repair", lambda: repair(P, tool), []) or []
    label = "Claude" if tool == "claude" else "Codex"
    if any(f.startswith(f"{label} 기록 담당 새로 만듦") for f in fixed):
        with session_state(P, tool, data.get("session_id")) as st:
            st["keeper_fresh"] = True       # 에이전트 목록은 이 훅보다 먼저 만들어져서 이번 세션에서는 못 부른다
    copies = step("notes", lambda: collect_notes(P))
    if copies is not None:
        step("index", lambda: update_index(P, copies))
    if tool == "claude" and top is not None:
        step("links", lambda: ensure_worktree_links(P, top))
        if not had_claude_md and not agents_md_native(P):
            parts.append(step("team", lambda: agents_bridge(top), "") or "")
        if not had_local:
            personal = step("personal", lambda: personal_context(P, "claude"), "") or ""
    elif tool == "codex":
        personal = step("personal", lambda: personal_context(P, "codex"), "") or ""
    if fixed:
        parts.append("[이슈 노트] 훅이 설정을 자동으로 맞췄습니다: " + "; ".join(fixed))
    if data.get("source") == "compact":
        parts.append(COMPACT_NOTE_CLOUD if cloud_session() else COMPACT_NOTE)
    if cloud_session():
        parts.append(CLOUD_NOTE)
    if copies is not None:
        shown = step("lint", lambda: [p for p in lint(P, cwd, copies) if p.level in ("error", "warn")], []) or []
        if shown:
            parts.append(format_problems(P, shown, SESSION_PROBLEM_LIMIT))
    parts.append(step("candidates", lambda: candidates_note(P), "") or "")
    days = step("review", lambda: review_due(P))
    if days is not None:
        parts.append(review_note(days))
    step("gc", lambda: gc_state(P))
    if failed:
        parts.append(f"[이슈 노트] 세션 시작 훅 일부가 실패했습니다({', '.join(failed)}). 주 작업을 먼저 하고, "
                     f"`{P.tool()} lint` 와 오류 로그 `{P.errors}` 로 원인을 확인하세요.")
    else:
        parts.append(step("errors", lambda: errors_note(P), "") or "")
    parts.append(personal)               # 알림·점검 결과 뒤에(문맥 한도에 걸리면 지침 끝이 잘리게)
    out = "\n\n".join(p for p in parts if p)
    if not out:
        return None
    return {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": out}}


def on_prompt(P: Paths, tool: str, data: Dict) -> Optional[Dict]:
    """새 입력. 닫힌 턴이나 이미 점검 신호가 있는 턴이면 새로 시작한다(신호를 다음 작업에 넘기지 않는다).
    신호 없이 닫히지 않은 턴(턴 도중 백그라운드 알림, 사용자 중단, 점검 미루기)은 지우지 않고 이어서 센다.
    turn_id 가 같은 입력(Codex 가 Stop 되돌림으로 만든 연속 프롬프트 등)은 같은 턴이라 아무것도 안 바꾼다."""
    if data.get("agent_id"):
        return None                     # 하위 에이전트의 입력(Codex 는 부모 session_id 로 보낸다): 메인 턴을 건드리지 않는다
    tid = data.get("turn_id")
    with session_state(P, tool, data.get("session_id")) as st:
        turn = st.get("turn")
        if turn and not turn.get("closed") and tid and turn.get("id") == tid:
            return None
        if not turn or turn.get("closed") or turn.get("signal") or not turn.get("tools"):
            turn = new_turn(tid, data.get("cwd"))
        else:
            turn["carried"] = turn.get("carried", 0) + 1
            turn["prompted"] = False        # 이어진 턴에서 한 번 더 물을 수 있다
            if tid:
                turn["id"] = tid
        bg_edits = sum(int(v.get("edits", 0)) for v in (st.get("bg") or {}).values() if isinstance(v, dict))
        if bg_edits:                        # 메인이 닫힌 뒤 하위 에이전트가 고친 파일: 이번 턴 점검에 한 번 넣는다
            turn["edits"] = turn.get("edits", 0) + bg_edits
            turn["bg_edits"] = turn.get("bg_edits", 0) + bg_edits
        st["bg"] = {}
        st["turn"] = turn
    return None


def on_tool(P: Paths, tool: str, data: Dict, failed: bool) -> Optional[Dict]:
    """도구 호출 하나를 센다(동기 훅이라 Stop 전에 반영된다).
    - 점검 신호는 메인 에이전트가 지금 턴에 성공한 호출에서만 받는다. Claude 하위 에이전트(agent_id)와 Codex 의
      다른 turn_id(하위 에이전트, 늦게 온 이벤트)는 '남의 호출'이라 신호를 못 준다. Codex 의 남의 호출 신호는
      turn_id 별로 적어 두었다가, 그 turn_id 의 Stop 이 오면 쓴다(입력 훅 없이 turn_id 가 바뀐 경우).
    - 메인 턴이 닫힌 뒤의 남의 호출은 메인 턴을 다시 열지 않고 bg 칸에 센다. 그중 파일 수정(노트·memory 제외)만
      다음 메인 턴 점검에 넣는다. 읽기만 한 것은 넣지 않는다.
    - 닫힌 턴과 같은 turn_id 의 메인 호출은 같은 턴이 이어진 것(다른 Stop 훅이 막음)이라 새로 세어 점검한다."""
    name = str(data.get("tool_name") or "")
    if ignored_tool(name):
        return None
    tool_input = data.get("tool_input")
    failed = failed or tool_failed(data)
    tid = str(data.get("turn_id") or "")
    sub = bool(data.get("agent_id"))
    cwd = str(data.get("cwd") or "")
    if not KEEPER_RE.fullmatch(str(data.get("agent_type") or "")):   # 기록 담당 자신의 도구 호출은 세지 않는다
        resp = data.get("tool_response")
        signal = "" if failed else tool_signal(P, name, tool_input, cwd, resp)
        late = None if failed or sub else deferred_checkpoint(name, tool_input, resp)
        if late:                        # 명령이 못 쓴 점검 기록을 훅(샌드박스 밖)이 대신 남긴다
            record_checkpoint(P, {"at": now_iso(), "session": str(data.get("session_id") or ""), "cwd": cwd,
                                  "kind": late[0], "summary": late[1], "by": "hook"})
        with session_state(P, tool, data.get("session_id")) as st:
            turn = st.get("turn")
            closed = not turn or bool(turn.get("closed"))
            foreign = sub or bool(tid and turn and turn.get("id") and turn["id"] != tid)
            if foreign and signal and tid:
                sigs = st.setdefault("tid_signals", {})
                sigs[tid] = signal
                for k in list(sigs)[:-20]:
                    del sigs[k]
            if closed and foreign:
                bg = st.setdefault("bg", {}).setdefault(tid, {"tools": 0, "edits": 0})
                bg["tools"] += 1
                if not failed and name in EDIT_TOOLS and not only_context_files(P, name, tool_input, cwd):
                    bg["edits"] += 1
            else:
                if closed:                  # 새로 센다. 닫힌 턴과 turn_id 가 같으면 다른 Stop 훅 때문에 같은 턴이 이어진 것이다
                    turn = new_turn(tid or None, cwd)
                turn["tools"] = turn.get("tools", 0) + 1
                if failed:
                    turn["fails"] = turn.get("fails", 0) + 1
                elif name in EDIT_TOOLS:
                    turn["edits"] = turn.get("edits", 0) + 1
                if signal and not foreign and not turn.get("signal"):
                    turn["signal"] = signal
                    turn["signal_at"] = now_iso()
                st["turn"] = turn
    if not failed and touches_notes(name, tool_input):
        spawn_refresh(P)                    # 노트·브랜치가 바뀌었을 수 있다 → 인덱스를 따로 다시 만든다
    return None


def on_stop(P: Paths, tool: str, data: Dict) -> Optional[Dict]:
    """작업한 턴에 점검 신호가 없으면 한 번 되돌린다. 이미 물었거나 Stop 훅 때문에 이어지는 중이면
    (stop_hook_active) 또 막지 않고 턴을 열어 둔다 → 다음 입력으로 이어져 다음 Stop 에서 다시 묻는다.
    Codex 는 되돌림을 새 프롬프트로 만들기 때문에 stop_hook_active 를 안 보면 끝없이 되돌릴 수 있다.
    점검 없이 세션이 끝나면 SessionEnd 가 기록해 두고 다음 세션 시작 때 알린다."""
    tid = str(data.get("turn_id") or "")
    with session_state(P, tool, data.get("session_id")) as st:
        turn = st.get("turn") or new_turn(tid or None, data.get("cwd"))
        if tid and turn.get("id") != tid:   # Codex: 입력 훅 없이 turn_id 가 바뀌었다
            if turn.get("closed"):          # 우리가 시작을 못 본 턴: bg 에 센 그 turn_id 의 호출이 이 턴의 일이다
                b = st.setdefault("bg", {}).pop(tid, None) or {}
                turn = new_turn(tid, data.get("cwd"))
                turn["tools"], turn["edits"] = int(b.get("tools", 0)), int(b.get("edits", 0))
            turn["id"] = tid
            sig = (st.get("tid_signals") or {}).get(tid)
            if sig and not turn.get("signal"):
                turn["signal"] = sig
        substantive = turn.get("edits", 0) > 0 or turn.get("tools", 0) >= TOOL_THRESHOLD
        need = False
        if turn.get("signal") or not substantive:
            turn["closed"] = True
        elif turn.get("prompted") or data.get("stop_hook_active") or \
                (tool == "codex" and (turn.get("asked_tools") == turn.get("tools")
                                      or turn.get("asks", 0) >= CODEX_MAX_ASKS)):
            # 이미 물었다 → 또 막지 않는다. Codex 는 되돌림을 새 프롬프트로 만들어서, 그 뒤 새 작업이 없거나
            # 같은 작업 묶음에 이미 여러 번 물었으면 (stop_hook_active 가 안 와도) 다시 묻지 않는다.
            # 그래야 끝없이 되돌리지 않는다. 끝까지 점검이 없으면 SessionEnd 가 기록한다.
            turn["deferred"] = turn.get("deferred", 0) + 1
        else:
            turn["prompted"] = True
            turn["asked_tools"] = turn.get("tools", 0)
            turn["asks"] = turn.get("asks", 0) + 1
            need = True
        st["turn"] = turn
    if not need:
        return None
    if P.plugin:                            # 알려 줄 도구 링크가 있게(세션 시작 훅이 실패했어도)
        with contextlib.suppress(Exception):
            ensure_tool_link(P, only_missing=True)
    reason = f"[이슈 노트 점검] `{P.skill_dir / 'SKILL.md'}`의 ‘턴 끝 맥락 점검’ 절차를 따르세요."
    if cloud_session():
        reason += " " + CLOUD_STOP_NOTE
    elif st.get("keeper_fresh"):
        reason += " 기록 담당은 다음 세션부터 쓸 수 있습니다."
    if tool == "claude":
        return {"hookSpecificOutput": {"hookEventName": "Stop", "additionalContext": reason}}
    return {"decision": "block", "reason": reason}


def on_session_end(P: Paths, tool: str, data: Dict) -> Optional[Dict]:
    """세션이 끝날 때 점검 안 된 작업이 남았으면 기록해 둔다. 다음 세션 시작 때 한 번 알린다.
    메인 턴의 작업, 그리고 메인 턴이 끝난 뒤 하위 에이전트가 고친 파일(bg)을 센다. 읽기만 한 것은 세지 않는다."""
    with session_state(P, tool, data.get("session_id")) as st:
        turn = st.get("turn")
        bg_edits = sum(int(v.get("edits", 0)) for v in (st.get("bg") or {}).values() if isinstance(v, dict))
        main = bool(turn and not turn.get("closed") and not turn.get("signal")
                    and (turn.get("edits", 0) > 0 or turn.get("tools", 0) >= TOOL_THRESHOLD))
        if not main and not bg_edits:
            return None
        if main:
            turn["closed"] = True
            turn["ended_unchecked"] = True
            st["turn"] = turn
        st["bg"] = {}
    parts = []
    if main:
        parts.append(f"도구 {turn.get('tools', 0)}회, 파일 수정 {turn.get('edits', 0)}회, {turn.get('started', '')}부터")
    if bg_edits:
        parts.append(f"메인 턴이 끝난 뒤 하위 에이전트가 고친 파일 {bg_edits}개")
    record_checkpoint(P, {"at": now_iso(), "session": str(data.get("session_id") or ""),
                          "cwd": (turn or {}).get("cwd") or str(data.get("cwd") or ""), "kind": "unchecked",
                          "summary": "점검 없이 끝난 세션의 작업(" + "; ".join(parts) + ")"})
    return None


def hook_in_scope(P: Paths, tool: str, data: Dict) -> bool:
    """켠 저장소(메인 체크아웃·worktree)에서 시작한 세션만 다룬다. 훅 설정을 그 저장소에서 읽은 프로세스가 켠 저장소 밖 세션을
    함께 띄우기도 한다(Codex 기억 정리 세션: 세션 ID 가 따로고 cwd 가 ~/.codex/memories). 그런 세션은 건드리지
    않는다. 켠 저장소에서 시작해 도중에 다른 폴더로 옮긴 세션은 계속 센다(상태 파일이 이미 있다)."""
    if P.plugin:
        return True                     # 세션 폴더(Claude 시작 폴더·Codex 훅 프로세스 폴더)로 이미 켠 저장소를 골랐다
    cwd = str(data.get("cwd") or "")
    return (not cwd or under_main(P, cwd)
            or state_path(P, tool, data.get("session_id")).is_file()
            or inside_repo(P, cwd))


def handle_hook(P: Paths, tool: str, data: Dict) -> Optional[Dict]:
    event = str(data.get("hook_event_name") or "")
    if not hook_in_scope(P, tool, data):
        return None
    out = dispatch_hook(P, tool, event, data)
    if tool == "codex":                 # 처리를 마친 뒤에 '이 판으로 돌았다'를 적는다
        with contextlib.suppress(Exception):
            record_codex_seen(P, event)
    return out


def dispatch_hook(P: Paths, tool: str, event: str, data: Dict) -> Optional[Dict]:
    if event == "SessionStart":
        return on_session_start(P, tool, data)
    if event == "UserPromptSubmit":
        return on_prompt(P, tool, data)
    if event in ("PostToolUse", "PostToolUseFailure"):
        return on_tool(P, tool, data, failed=(event == "PostToolUseFailure"))
    if event == "Stop":
        return on_stop(P, tool, data)
    if event == "SessionEnd":
        return on_session_end(P, tool, data)
    return None


def cloud_pin_file(sid: object) -> Optional[Path]:
    """클라우드 세션이 저장소 위 폴더에서 시작했을 때 처음 고른 저장소를 적어 두는 파일(세션마다 하나).
    사용자 폴더 아래라 컨테이너와 같이 사라진다."""
    if not sid:
        return None
    home = Path(os.environ.get("ISSUE_NOTES_AGENT_HOME") or Path.home())
    return home / ".cache" / "issue-notes" / "cloud-sessions" / re.sub(r"[^A-Za-z0-9_.-]", "_", str(sid))


def hook_starts(tool: str, data: Dict) -> List[str]:
    """플러그인 모양에서 메인 체크아웃을 찾을 폴더 순서. 세션이 시작한 저장소에 묶는다.
    Claude 는 세션을 시작한 폴더(CLAUDE_PROJECT_DIR)만 본다. 켠 저장소에서 시작한 세션만 다루고(도중에 cd 로 켠 저장소 밖에
    가도 계속 센다), 켠 저장소 밖에서 시작해 cd 로 들어온 세션은 다루지 않는다(그 세션은 SessionStart 를 안 거쳤다).
    Codex 는 훅 프로세스 폴더가 세션 폴더다(실제 실행으로 확인). 도구 훅 입력의 cwd 는 그 명령의 작업 폴더라
    다른 저장소일 수 있어서 보지 않는다.
    클라우드 세션이 저장소 위 폴더에서 시작했으면 바로 아래의 checkout 들도 본다(cloud_starts)."""
    project = os.environ.get("CLAUDE_PROJECT_DIR") or ""
    if tool == "claude":
        starts = cloud_starts(project or safe_cwd(), safe_cwd())
        pin = cloud_pin_file(data.get("session_id")) if len(starts) > 1 else None
        stored = read_text(pin).strip() if pin is not None else ""
        if stored and stored in starts:
            return [stored]             # 세션 도중 cd 로 다른 켠 저장소에 들어가도 처음 고른 저장소에 묶는다
        return starts
    return cloud_starts(safe_cwd())     # 도구 훅 입력의 cwd 는 명령의 작업 폴더(다른 저장소일 수 있다)라 쓰지 않는다


def run_hook(tool: str) -> int:
    P: Optional[Paths] = None
    event = ""
    out: Optional[Dict] = None
    try:
        buf = getattr(sys.stdin, "buffer", None)          # 로캘과 상관없이 UTF-8 로 읽는다(검사용 StringIO 는 그대로)
        raw = buf.read().decode("utf-8", "replace") if buf is not None else sys.stdin.read()
        data = json.loads(raw) if raw.strip() else {}
        if not isinstance(data, dict):
            data = {}
        event = str(data.get("hook_event_name") or "")
        starts = hook_starts(tool, data)
        P = default_paths(starts, tool)
        if P is not None and not runtime_ok(P):
            P = None                    # 실행 기록 폴더가 저장소 밖을 가리킨다: 아무것도 쓰지 않는다(고정하지도 않는다)
        if P is not None and len(starts) > 1 and tool == "claude":
            pin = cloud_pin_file(data.get("session_id"))
            if pin is not None and not pin.exists():
                with contextlib.suppress(OSError):
                    pin.parent.mkdir(parents=True, exist_ok=True)
                    pin.write_text(next((s for s in starts[1:] if git_main(Path(s)) == P.main), str(P.main)),
                                   encoding="utf-8")
        if P is not None:
            ensure_runtime(P)
        out = handle_hook(P, tool, data) if P is not None else None   # 플러그인인데 켠 저장소 밖: 아무것도 안 한다
    except Exception:
        with contextlib.suppress(Exception):
            P = P or default_paths(hook_starts(tool, {}), tool)
        if P is not None:
            log_error(P, f"hook {tool} {event}")
        out = None
    if out is None and tool == "codex" and event == "Stop":
        out = {}     # Codex Stop은 exit 0일 때 JSON을 기대한다
    if out is not None:
        text = json.dumps(out, ensure_ascii=False)
        obuf = getattr(sys.stdout, "buffer", None)
        if obuf is not None:
            sys.stdout.flush()
            obuf.write(text.encode("utf-8"))
            obuf.flush()
        else:
            sys.stdout.write(text)
    return 0


# ---------------------------------------------------------------- 명령
def slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s or "issue"


def current_top(P: Paths) -> Path:
    ok, top = in_repo(P, Path(os.getcwd()))
    if not ok or top is None:
        raise SystemExit(f"켠 저장소(또는 그 worktree) 안에서 실행해야 한다: {P.main}")
    return top


def safe_notes_dir(top: Path) -> Path:
    """이 checkout 안의 docs/issues. 링크로 checkout 밖을 가리키면 멈춘다(밖의 파일을 고치지 않게)."""
    base = top / NOTES_REL
    anchor = base if (base.exists() or base.is_symlink()) else base.parent
    if base.is_symlink() or (anchor.exists() and not is_within(anchor, top)):
        raise SystemExit(f"{base} 가 링크로 checkout 밖을 가리킨다. 노트는 실제 폴더에만 쓴다.")
    return base


def backup_local(P: Paths) -> None:
    if not P.local_md.is_file():
        return
    dst = private_dir(P.backups) / f"AGENTS.local.md.{stamp()}"
    shutil.copy2(P.local_md, dst)
    with contextlib.suppress(OSError):
        os.chmod(dst, 0o600)
    for old in sorted(P.backups.glob("AGENTS.local.md.*"))[:-BACKUP_KEEP]:
        with contextlib.suppress(OSError):
            old.unlink()


def safe_refresh(P: Paths) -> None:
    """인덱스를 다시 만든다. 쓰기가 막히면(Codex worktree 세션의 샌드박스) 건너뛴다. 다음 훅이 샌드박스 밖에서 만든다."""
    try:
        refresh_index(P)
    except OSError:
        print("참고: 개인 인덱스는 지금 못 썼다(쓰기 막힘). 다음 훅이 갱신한다.")


def cmd_new_issue(args: argparse.Namespace) -> int:
    P = need_paths()
    top = current_top(P)
    date = args.date or today()
    dt.date.fromisoformat(date)
    d = safe_notes_dir(top) / f"{date}-{slugify(args.slug)}"
    if d.exists():
        raise SystemExit(f"이미 있다: {d}")
    d.mkdir(parents=True)
    note = d / "notes.md"
    note.write_text(NOTE_TEMPLATE.format(date=date, title=args.title, status=args.status,
                                         today=today()), encoding="utf-8")
    safe_refresh(P)
    branch = (git(["branch", "--show-current"], top) or "").strip() or "(detached)"
    print(f"만들었다: {note}\n브랜치: {branch} — 작업과 같이 커밋해도 된다. 인덱스는 자동으로 갱신됐다.")
    return 0


def cmd_close_issue(args: argparse.Namespace) -> int:
    P = need_paths()
    top = current_top(P)
    base = safe_notes_dir(top)
    cands = [d for d in base.iterdir() if d.is_dir() and not d.is_symlink()
             and (d.name == args.target or d.name.endswith("-" + args.target))] if base.is_dir() else []
    if len(cands) != 1:
        where = collect_notes(P).get(args.target) or [v[0] for k, v in collect_notes(P).items()
                                                       if k.endswith("-" + args.target)]
        hint = f" 최신 사본: {location(where[0])}" if where else ""
        raise SystemExit(f"이 checkout({top})에서 이슈를 하나로 못 찾았다: {args.target}.{hint}")
    note = cands[0] / "notes.md"
    if note.is_symlink():
        raise SystemExit(f"링크로 된 노트는 고치지 않는다: {note}")
    try:
        text = read_strict(note) or ""
    except ReadError as e:
        raise SystemExit(f"노트를 못 읽어서 손대지 않았다: {e}")
    if not text.strip():
        raise SystemExit(f"노트가 없거나 비어 있어서 손대지 않았다: {note}")
    status = f"> Status: 완료 ({today()}, {args.evidence})"
    if STATUS_RE.search(text):
        text = STATUS_RE.sub(lambda _m: status, text, count=1)
    else:
        first, _, rest = text.partition("\n")
        text = first + "\n\n" + status + "\n" + rest
    atomic_write(note, text)
    safe_refresh(P)
    print(f"닫았다: {note}\n확인: 오래 갈 교훈을 옮겼나? 개인 → AGENTS.local.md(`add-rule`)·스킬·auto memory, "
          "팀 → Documentation/ 또는 AGENTS.md(PR, 먼저 묻기).")
    return 0


def find_copies(P: Paths, target: str) -> Tuple[str, List[Dict]]:
    copies = collect_notes(P)
    names = [n for n in copies if n == target or n.endswith("-" + target)]
    if len(names) != 1:
        raise SystemExit(f"이슈를 하나로 못 찾았다: {target} (후보: {', '.join(names) or '없음'})")
    return names[0], copies[names[0]]


def retire_source(P: Paths, src: Path, text: str, name: str) -> str:
    """커밋 안 된 원래 사본을 백업 폴더로 옮겨 사본 하나만 남긴다. 확실하지 않으면 그대로 둔다."""
    src_top = Path((git(["rev-parse", "--show-toplevel"], src.parent) or "").strip() or src.parent)
    listed = git(["ls-files", "--", str(src)], src_top)
    if listed is None:
        return f" (원래 사본 {src} 는 Git 확인이 안 돼 그대로 뒀다. 두 곳 중 한 곳에서만 고친다)"
    if listed.strip():
        return ""                       # 커밋된 사본은 원래 브랜치에 남긴다(그쪽에서는 더 고치지 않는다)
    try:
        now = read_strict(src)
    except ReadError:
        now = None
    if now != text:
        return f" (원래 사본 {src} 가 그새 바뀌어 옮기지 않았다. 두 사본을 비교해 합친다)"
    P.adopted.mkdir(parents=True, exist_ok=True)
    kept = P.adopted / f"{name}-{stamp()}.md"
    shutil.move(str(src), str(kept))
    with contextlib.suppress(OSError):
        src.parent.rmdir()
    return f" (원래 사본은 커밋 전이라 {kept} 로 옮겼다)"


def require_main_writable(P: Paths) -> None:
    """메인 체크아웃의 실행 기록 폴더에 쓸 수 있는지 미리 본다. Codex worktree 세션은 샌드박스가 막을 수 있어서,
    반만 하고 멈추지 않도록 시작 전에 확인한다."""
    try:
        P.runtime.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".write-test.", dir=str(P.runtime))
        os.close(fd)
        os.unlink(tmp)
    except OSError as e:
        raise PermissionError(f"메인 체크아웃({P.runtime})에 쓸 수 없다: {e}") from e


def cmd_adopt_note(args: argparse.Namespace) -> int:
    """다른 곳의 최신 노트를 지금 checkout 으로 가져와 여기서 이어 쓴다. 사본이 하나만 남게 한다."""
    P = need_paths()
    require_main_writable(P)
    top = current_top(P)
    name, cs = find_copies(P, args.target)
    best = cs[0]
    text = best.get("text") or ""
    if best.get("unreadable") or not text.strip():
        raise SystemExit(f"최신 사본을 못 읽었거나 비어 있어서 멈췄다: {location(best)}. 손으로 확인한다.")
    dest = safe_notes_dir(top) / name / "notes.md"
    if best["where"] == "worktree" and Path(best["path"]).resolve() == dest.resolve():
        print(f"이미 여기 있다: {dest}")
        return 0
    if dest.is_symlink() or dest.parent.is_symlink():
        raise SystemExit(f"링크로 된 노트 자리에는 쓰지 않는다: {dest}")
    try:
        current = read_strict(dest)
    except ReadError as e:
        raise SystemExit(f"여기 있는 사본을 못 읽어서 멈췄다: {e}")
    if current is not None and current != text:
        P.adopted.mkdir(parents=True, exist_ok=True)
        backup = P.adopted / f"{name}-before-adopt-{stamp()}.md"     # 팀 저장소 폴더 밖(커밋에 섞이지 않게)
        shutil.copy2(dest, backup)
        print(f"여기 있던 옛 사본은 {backup} 로 남겼다. 합친 뒤 지운다.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(dest, text)
    # 가져온 내용과 여기서 덮어쓴 옛 내용만 '옛 버전'으로 적는다. 따로 고친 사본은 적지 않는다(계속 경고되게).
    remember_adopted(P, name, [best.get("blob", ""), blob_id(current.encode("utf-8")) if current is not None else ""])
    diverged = [c for c in cs[1:] if c.get("diverged")]
    if diverged:
        print("주의: 따로 고친 사본이 더 있다. 그 내용은 가져오지 않았다. 비교해서 합친다: "
              + ", ".join(location(c) for c in diverged))
    try:
        moved = retire_source(P, Path(best["path"]), text, name) if best["where"] == "worktree" else ""
    except OSError as e:                # 다른 worktree 쓰기가 막힘(Codex 샌드박스 등): 가져오기는 끝났고 원래 사본만 남는다
        moved = f"\n주의: 원래 사본을 옮기지 못했다({e}). {best['path']} 를 직접 지우거나 다른 세션에서 정리한다."
    safe_refresh(P)
    print(f"가져왔다: {dest}{moved}\n원래 브랜치({best['branch']})에서는 이 노트를 더 고치지 않는다. "
          "병합 때 충돌하면 최신(이쪽) 내용을 남긴다.")
    return 0


def read_local_locked(P: Paths) -> str:
    """잠금 안에서 개인 지침을 읽는다. 못 읽으면 멈춘다(빈 내용으로 덮어쓰지 않게)."""
    if P.local_md.is_symlink():
        raise SystemExit(f"개인 지침이 다른 곳을 가리키는 링크라 고치지 않는다: {P.local_md} → 링크가 가리키는 파일을 직접 고친다.")
    if local_md_tracked(P):
        raise SystemExit(f"개인 지침이 git 이 관리하는 파일이라 고치지 않는다(팀 파일): {P.local_md}")
    try:
        text = read_strict(P.local_md)
    except ReadError as e:
        raise SystemExit(f"개인 지침을 못 읽어서 손대지 않았다: {e}")
    if text is None:
        raise SystemExit(f"개인 지침이 없다: {P.local_md} → `install`.")
    return text


def cmd_add_rule(args: argparse.Namespace) -> int:
    """읽기·고치기·백업·쓰기를 한 잠금 안에서 한다. 두 세션이 동시에 넣어도 둘 다 남는다."""
    P = need_paths()
    require_main_writable(P)
    bullet = "- " + args.text.strip().lstrip("- ").strip()
    head = f"## {args.section.strip()}"
    with file_lock(P.lock):
        lines = read_local_locked(P).splitlines()
        if bullet in lines:
            print("이미 있다.")
            return 0
        if head in lines:
            i = lines.index(head) + 1
            while i < len(lines) and not lines[i].startswith("## "):
                i += 1
            while i > 0 and not lines[i - 1].strip():
                i -= 1
            lines.insert(i, bullet)
        else:
            at = lines.index("## Active Issues") if "## Active Issues" in lines else len(lines)
            lines[at:at] = [head, "", bullet, ""]
        backup_local(P)
        atomic_write(P.local_md, "\n".join(lines).rstrip("\n") + "\n")
    flush_pending(P)
    print(f"추가했다: {head} ← {bullet}")
    return 0


def cmd_local_write(args: argparse.Namespace) -> int:
    """정리 패스용: 초안으로 개인 규칙 부분을 바꾼다. 자동 인덱스는 그대로 다시 넣는다."""
    P = need_paths()
    require_main_writable(P)
    draft = read_text(Path(args.draft))
    if not draft.strip():
        raise SystemExit(f"초안을 못 읽었다: {args.draft}")
    if len(draft.splitlines()) > LOCAL_MAX_LINES:
        raise SystemExit(f"초안이 {LOCAL_MAX_LINES}줄을 넘는다.")
    if not args.expect and not getattr(args, "force", False):
        raise SystemExit("`--expect <local-hash 값>` 이 필요하다(그새 다른 세션이 넣은 줄을 덮지 않게). 초안을 만들기 전에 "
                         "`local-hash` 를 본다. 일부러 통째로 덮어쓸 때만 --force 를 붙인다.")
    with file_lock(P.lock):
        current = read_local_locked(P)
        if args.expect and local_hash(current) != args.expect:
            raise SystemExit("그새 개인 지침이 바뀌었다(다른 세션의 add-rule 등). 지금 내용을 다시 읽고 초안에 합친 뒤, "
                             "새 `local-hash` 값으로 다시 쓴다.")
        backup_local(P)
        new = apply_index(strip_index(draft).rstrip("\n") + "\n",
                          render_index(P, collect_notes(P)))
        new = re.sub(r"\n{3,}", "\n\n", new)
        atomic_write(P.local_md, new)
    flush_pending(P)
    unchecked ="" if args.expect else " (--force: 그새 바뀐 줄이 있었는지는 확인하지 않았다)"
    print(f"바꿨다: {P.local_md} (백업: {P.backups}){unchecked}")
    return 0


def local_hash(text: str) -> str:
    """개인 지침에서 자동 인덱스를 뺀 부분의 해시. local-write --expect 로 '그새 바뀜'을 잡는다."""
    return hashlib.sha256(strip_index(text).encode("utf-8")).hexdigest()[:12]


def cmd_local_hash(_args: argparse.Namespace) -> int:
    P = need_paths()
    with file_lock(P.lock):
        print(local_hash(read_local_locked(P)))
    flush_pending(P)
    return 0


def cmd_index(args: argparse.Namespace) -> int:
    P = need_paths()
    quiet = getattr(args, "quiet", False)
    changed = refresh_index(P, wait=0 if quiet else None)   # 훅이 띄운 것은 겹치면 '한 번 더' 표시만 남긴다
    if quiet:
        return 0
    print("인덱스: " + ("갱신함" if changed else "바뀐 것 없음"))
    for line in index_lines(P, collect_notes(P)):
        print(line)
    return 0


def record_checkpoint(P: Paths, rec: Dict) -> None:
    P.runtime.mkdir(parents=True, exist_ok=True)
    with file_lock(P.runtime / "seen.lock"):
        if P.checkpoints.is_file() and P.checkpoints.stat().st_size > CHECKPOINT_LOG_MAX:
            os.replace(P.checkpoints, P.checkpoints.with_name("checkpoints.log.1"))
        with open(P.checkpoints, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def cmd_checkpoint(args: argparse.Namespace) -> int:
    """턴 끝 맥락 점검 결과를 남긴다. 답 본문의 표시(HTML 주석) 대신 쓴다.
    턴을 닫는 것은 메인 에이전트의 도구 훅(PostToolUse)이 이 명령을 보고 한다. 이 명령은 세션 상태에 직접 쓰지 않는다.
    그래야 하위 에이전트나 자식 프로세스(같은 세션 ID 를 물려받은 codex exec 등)가 메인 턴의 점검을 대신 닫지 못한다."""
    P = need_paths()
    summary = " ".join(args.summary or []).strip()
    if args.kind == "candidate" and not summary:
        raise SystemExit('candidate 는 한 줄 요약이 필요하다: checkpoint candidate "<요약>"')
    try:
        record_checkpoint(P, {"at": now_iso(), "session": os.environ.get("CLAUDE_CODE_SESSION_ID") or "",
                              "cwd": safe_cwd(), "kind": args.kind, "summary": summary})
    except OSError:
        # Codex worktree 세션은 샌드박스가 메인 체크아웃 쓰기를 막는다. 도구 훅(샌드박스 밖)이 이 출력을 보고 대신 적는다.
        print(f"{CHECKPOINT_DEFERRED} {args.kind}" + (f" — {summary}" if summary else "") + " (훅이 대신 남긴다)")
        return 0
    print(f"{CHECKPOINT_OK} {args.kind}" + (f" — {summary}" if summary else ""))
    return 0


def cmd_lint(args: argparse.Namespace) -> int:
    P = need_paths()
    probs = lint(P, Path(args.cwd or os.getcwd()))
    if args.json:
        print(json.dumps([p.__dict__ for p in probs], ensure_ascii=False, indent=2))
    elif not probs:
        print("이슈 노트 점검: 문제 없음")
    else:
        for p in probs:
            print(f"[{p.level}] {p.msg}")
    return 1 if any(p.level == "error" for p in probs) else 0


def cmd_install(args: argparse.Namespace) -> int:
    P = need_paths()
    if not at_main_checkout(P, Path(os.getcwd())) and not args.allow_main:
        raise SystemExit(f"메인 체크아웃({P.main})에서 실행하거나, 사용자가 허락했으면 --allow-main 을 붙인다.")
    done = install(P)
    print("한 것: " + ("; ".join(done) if done else "없음(이미 설치됨)"))
    if P.plugin:
        print("훅은 플러그인이 준다. Codex 는 `/hooks` 에서 플러그인 훅을 한 번 신뢰(trust)해야 돈다.")
    else:
        print("Codex: 새 훅은 Codex에서 `/hooks`를 열어 한 번 신뢰(trust)해야 돈다.")
    return cmd_lint(argparse.Namespace(cwd=None, json=False))


def is_tracked(top: Path, path: Path) -> bool:
    """git 이 관리하는 파일인가. git 을 못 부르면(깨진 worktree 등) 관리하는 것으로 보고 건드리지 않는다."""
    out = git(["ls-files", "--", str(path.relative_to(top))], top)
    return out is None or bool(out.strip())


def retire_personal(P: Paths, force: bool = False, legacy_skills: Tuple[str, ...] = (),
                    legacy_scripts: Tuple[str, ...] = (), legacy_keepers: Tuple[str, ...] = (),
                    legacy_index: Tuple[str, ...] = ()) -> List[str]:
    """예전 개인용 설치(저장소 .claude/skills 에 둔 사본과 개인 설정의 훅)를 플러그인 모양으로 옮긴다.
    지우지 않고 백업 폴더로 옮긴다(되돌릴 수 있게). git 이 관리하는 파일은 건드리지 않는다.
    - 개인 훅(두 도구), Codex 스킬 링크, 메인·worktree 의 스킬 사본, 프로젝트에 만든 기록 담당을 치운다.
    - 개인 지침의 옛 도구 경로는 고정 링크로, 옛 기록 담당 이름·인덱스 표시는 새 이름으로 바꾼다(바꾸기 전에 백업).
    - legacy_*: 이름이 다른 예전 설치(스킬 폴더, 훅 스크립트, 기록 담당, 인덱스 표시 앞글자)도 같이 옮긴다.
    두 도구 모두 플러그인을 설치하고, Codex 훅 다섯 개가 지금 판으로 실제로 돈 뒤에만 한다(아니면 그 도구는 훅이
    하나도 안 남을 수 있다). Codex 는 플러그인이 바뀌면 다시 신뢰받기 전까지 훅을 조용히 건너뛰기 때문이다.
    한 도구만 쓰면 force."""
    if not P.plugin:
        raise SystemExit("플러그인으로 설치한 도구에서 돌린다(예: `$T retire-personal`, T 는 스킬의 `T=` 줄).")
    for name in legacy_scripts:
        if name not in HOOK_SCRIPT_NAMES:
            HOOK_SCRIPT_NAMES.append(name)          # 옛 훅도 '우리 훅'으로 알아보게
    if not force:
        missing = [t for t in ("claude", "codex") if not plugin_installed(P, t)
                   or (t == "codex" and installed_codex_root(P) is None)]   # 설정 줄만 남고 설치본이 없으면 설치 안 된 것
        stale, never = codex_hooks_not_current(P) if "codex" not in missing else ([], [])
        off = codex_disabled_events(P) if "codex" not in missing else []
        if missing or stale or never or off:
            raise SystemExit("아직 옮기지 않는다. 개인용 훅을 지우면 그 도구에서 훅이 하나도 안 남을 수 있다.\n"
                             + (f"- 플러그인을 설치하지 않은 도구: {', '.join(missing)}\n" if missing else "")
                             + (f"- Codex 에서 지금 판으로 아직 안 돈 플러그인 훅: {', '.join(stale + never)}"
                                " → Codex `/hooks` 에서 신뢰하고, Codex 세션을 한 번 끝까지(시작·도구·턴 끝·종료) 쓴다.\n"
                                if stale or never else "")
                             + (f"- Codex `/hooks` 에서 꺼 둔 플러그인 훅: {', '.join(off)} → 켠다.\n" if off else "")
                             + "다 한 뒤 다시 돌린다. 한 도구만 쓰면 --force.")
    # --legacy-skill OLD=NEW: 옛 폴더 OLD 를 옮기고, 개인 지침의 OLD 이름을 NEW 로 바꾼다. =NEW 가 없으면 옮기기만.
    renames = [tuple(s.split("=", 1)) for s in legacy_skills if "=" in s]
    legacy_dirs = tuple(s.split("=", 1)[0] for s in legacy_skills)
    skills = tuple(SKILLS) + tuple(n for n in legacy_dirs if n not in SKILLS)
    backup = P.backups / f"personal-{stamp()}"
    for f in [f for t in ("claude", "codex") for f in personal_hook_files(P, t) if has_our_hooks(f)]:
        dst = backup / "hook-configs" / re.sub(r"[^A-Za-z0-9_.-]", "_", str(f))
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, dst)            # 지우기 전에 원본 설정을 남긴다
    done = clean_personal_hooks(P, ("claude", "codex"))
    for name in skills:
        link = P.agents_skills / name
        if link.is_symlink() and not is_tracked(P.main, link):
            link.unlink()
            done.append(f".agents/skills/{name} 링크 지움")

    def move(src: Path, label: str) -> None:
        dst = backup / label
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        done.append(f"{src} → {dst}")

    keepers = (CLAUDE_KEEPER,) + tuple(k for k in legacy_keepers if k != CLAUDE_KEEPER)
    old_tools = [str(P.project_skills / s / "scripts" / Path(n).name) for s in skills for n in HOOK_SCRIPT_NAMES]
    for i, top in enumerate(checkout_tops(P)):
        label = "main" if i == 0 else f"worktree-{i}-{top.name}"
        for name in skills:
            d = top / ".claude" / "skills" / name
            if d.is_symlink() and not is_tracked(top, d):
                d.unlink()
                done.append(f"{d} 링크 지움")
            elif d.exists() and not is_tracked(top, d):
                move(d, f"{label}/skills/{name}")
        for k in keepers:
            agent = top / ".claude" / "agents" / f"{k}.md"
            if is_generated_keeper(agent) and not is_tracked(top, agent):
                move(agent, f"{label}/agents/{agent.name}")
    for k in keepers:
        cx = P.main / ".codex" / "agents" / f"{k.replace('-', '_')}.toml"
        if is_generated_keeper(cx):
            move(cx, f"main/codex-agents/{cx.name}")
    if P.local_md.is_symlink():
        done.append(f"개인 지침 {P.local_md} 가 링크라 내용은 고치지 않았다(옛 이름이 있으면 직접 고친다)")
    else:
        with file_lock(P.lock):
            try:
                text = read_strict(P.local_md)
            except ReadError as e:
                raise SystemExit(f"개인 지침을 못 읽어서 내용은 손대지 않았다(나머지는 옮겼다): {e}")
            new = text or ""
            for old in old_tools:
                new = new.replace(old, P.tool())
            for k in legacy_keepers:
                new = new.replace(k, CLAUDE_KEEPER).replace(k.replace("-", "_"), CODEX_KEEPER)
            for old_name, new_name in sorted(renames, key=lambda r: -len(r[0])):
                new = re.sub(r"(?<![\w-])" + re.escape(old_name) + r"(?![\w-])", lambda _m, n=new_name: n, new)
            legacy_marks = [f"<!-- {prefix}:index:" for prefix in legacy_index if f"<!-- {prefix}:index:start" in new]
            if legacy_marks:            # 플러그인이 먼저 붙인 새 인덱스 블록은 지우고 옛 블록을 새 이름으로 쓴다
                new = strip_index(new)
                for mark in legacy_marks:
                    new = new.replace(mark, "<!-- issue-notes:index:")
                new = drop_empty_duplicate_heading(new, "## Active Issues")
            left = [d for d in legacy_dirs if d in new and d not in dict(renames)]
            if left:
                done.append("개인 지침에 옛 스킬 이름이 남았다(그 폴더는 옮김): " + ", ".join(left)
                            + " → 다음에 --legacy-skill 옛이름=새이름 으로 바꾸거나 직접 고친다")
            if text and new != text:
                backup_local(P)
                atomic_write(P.local_md, new)
                done.append("AGENTS.local.md 의 옛 도구 경로·이름을 새 것으로 바꿈(백업 남김)")
    done += repair(P)
    with contextlib.suppress(OSError):
        if refresh_index(P):            # 옮긴 인덱스 블록을 지금 노트로 다시 만든다
            done.append("Active Issues 인덱스 다시 만듦")
    return done


def drop_empty_duplicate_heading(text: str, heading: str) -> str:
    """같은 제목이 둘 이상이면, 내용이 비어 있는 쪽(다음 제목이나 파일 끝까지 빈 줄뿐)만 지운다."""
    lines = text.split("\n")
    idx = [i for i, ln in enumerate(lines) if ln.strip() == heading]
    if len(idx) < 2:
        return text
    drop = set()
    for i in idx:
        j = i + 1
        while j < len(lines) and not lines[j].startswith("## ") and not lines[j].strip():
            j += 1
        if j >= len(lines) or lines[j].startswith("## "):
            drop.update(range(i, j))
        if len(idx) - len({k for k in idx if k in drop}) <= 1:
            break
    return "\n".join(ln for k, ln in enumerate(lines) if k not in drop).rstrip("\n") + "\n"


def cmd_retire_personal(args: argparse.Namespace) -> int:
    P = need_paths()
    done = retire_personal(P, force=args.force, legacy_skills=tuple(args.legacy_skill or ()),
                           legacy_scripts=tuple(args.legacy_script or ()), legacy_keepers=tuple(args.legacy_keeper or ()),
                           legacy_index=tuple(args.legacy_index or ()))
    print("한 것:\n- " + ("\n- ".join(done) if done else "없음(남은 개인용 설치가 없다)"))
    print("다음: 새 세션을 연다.")
    return cmd_lint(argparse.Namespace(cwd=None, json=False))


def cmd_sync_agents(_args: argparse.Namespace) -> int:
    P = need_paths()
    done = sync_agents(P)
    print("맞춘 것: " + ("; ".join(done) if done else "없음") + f" (Codex Terra: {latest_terra(P) or '목록 없음'})")
    return 0


def cmd_mark_reviewed(_args: argparse.Namespace) -> int:
    P = need_paths()
    P.runtime.mkdir(parents=True, exist_ok=True)
    P.last_review.write_text(today() + "\n", encoding="utf-8")
    print(f"정리 날짜 기록: {today()}")
    return 0


def cmd_status(_args: argparse.Namespace) -> int:
    P = need_paths()
    copies = collect_notes(P)
    active = [n for n, cs in copies.items() if not cs[0]["status"].startswith("완료")]
    shape = f"플러그인 {PLUGIN_NAME} ({P.plugin_root})" if P.plugin else "개인용(메인 체크아웃 .claude/skills)"
    print(f"설치 모양: {shape}\n도구: {P.tool()}\n"
          f"메인 체크아웃: {P.main}\n개인 지침: {P.local_md} ({len(read_text(P.local_md).splitlines())}줄)\n"
          f"이슈 노트: 진행 {len(active)}, 전체 {len(copies)} (각 checkout 의 {NOTES_REL}/)\n"
          f"기록 담당: Claude {P.claude_agent} (sonnet, high) / Codex {P.codex_agent} "
          f"({latest_terra(P) or '?'}, high)\n"
          f"마지막 정리: {read_text(P.last_review).strip() or '기록 없음'}")
    kinds: Dict[str, int] = {}
    for line in read_text(P.checkpoints).splitlines():
        with contextlib.suppress(ValueError, AttributeError):
            k = json.loads(line).get("kind", "?")
            kinds[k] = kinds.get(k, 0) + 1
    print("턴 끝 점검 기록: " + (", ".join(f"{k} {v}" for k, v in sorted(kinds.items())) or "없음")
          + f" ({P.checkpoints})")
    return cmd_lint(argparse.Namespace(cwd=None, json=False))


# ---------------------------------------------------------------- 자체 검사
def cmd_selftest(_args: argparse.Namespace) -> int:
    results: List[Tuple[bool, str]] = []

    def check(cond: object, name: str) -> None:
        results.append((bool(cond), name))

    tmp = Path(tempfile.mkdtemp(prefix="issue-notes-selftest-")).resolve()
    keys = ("ISSUE_NOTES_MAIN", "ISSUE_NOTES_AGENT_HOME", "ISSUE_NOTES_CODEX_MODELS",
            "ISSUE_NOTES_INLINE_REFRESH", "CLAUDE_CODE_SESSION_ID", "ISSUE_NOTES_PLUGIN_ROOT",
            "CLAUDE_PROJECT_DIR", "ISSUE_NOTES_CLOUD")
    saved = {k: os.environ.get(k) for k in keys}
    old_cwd = os.getcwd()
    os.environ["ISSUE_NOTES_CLOUD"] = "0"   # 기본 검사는 로컬 동작으로 본다(클라우드에서 돌려도 같다). 클라우드 동작은 따로 본다
    try:
        main, home, models = tmp / "repo", tmp / "home", tmp / "models.json"
        main.mkdir(parents=True)
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
                   GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")

        def run(*a: str, cwd: Path = main, at: Optional[float] = None) -> None:
            e = env if at is None else dict(env, GIT_AUTHOR_DATE=f"@{int(at)} +0000",
                                            GIT_COMMITTER_DATE=f"@{int(at)} +0000")
            subprocess.run(list(a), cwd=str(cwd), env=e, check=True, capture_output=True)

        run("git", "init", "-q", "-b", "main")
        (main / "AGENTS.md").write_text("# 팀 규칙\n- TEAM_RULE_MARK\n", encoding="utf-8")
        run("git", "add", "AGENTS.md")
        run("git", "commit", "-qm", "init")
        sd = main / ".claude" / "skills"
        for name in SKILLS[:2]:
            (sd / name).mkdir(parents=True)
            (sd / name / "SKILL.md").write_text("---\nname: x\n---\n")
        (sd / "context-maintainer" / "subagents").mkdir()
        (sd / "context-maintainer" / "subagents" / "keeper.md").write_text("너는 KEEPER_MARK 다.\n")
        (sd / "context-maintainer" / "templates").mkdir()
        (sd / "context-maintainer" / "templates" / "AGENTS.local.template.md").write_text(
            "# 개인\n\n<!-- 관리 메모 -->\n- PERSONAL_MARK\n- 메인 {{MAIN}}, 도구 {{TOOL}}\n\n## Active Issues\n\n",
            encoding="utf-8")
        (sd / "personal-agent-regression").mkdir()
        (sd / "personal-agent-regression" / "SKILL.md").write_text("---\nname: x\n---\n")
        models.write_text(json.dumps({"models": [
            {"slug": "gpt-5.6-terra", "visibility": "list", "supported_reasoning_levels": [{"effort": "high"}]},
            {"slug": "gpt-6.1-terra", "visibility": "list",
             "supported_reasoning_levels": [{"effort": "low"}, {"effort": "high"}]},
            {"slug": "gpt-9-terra", "visibility": "hide", "supported_reasoning_levels": [{"effort": "high"}]},
            {"slug": "gpt-6.2-sol", "visibility": "list"}]}), encoding="utf-8")
        os.environ.update({"ISSUE_NOTES_MAIN": str(main), "ISSUE_NOTES_AGENT_HOME": str(home),
                           "ISSUE_NOTES_CODEX_MODELS": str(models), "ISSUE_NOTES_INLINE_REFRESH": "1",
                           "ISSUE_NOTES_PLUGIN_ROOT": ""})   # 아래 검사는 개인용 모양. 플러그인 모양은 따로 본다
        os.environ.pop("CLAUDE_PROJECT_DIR", None)
        os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
        P = default_paths()

        # 설치
        check(latest_terra(P) == "gpt-6.1-terra", "Terra: 숨긴 모델 빼고 가장 새 버전")
        done = install(P)
        lm0 = read_text(P.local_md)
        check(P.local_md.is_file() and not P.local_md.is_symlink() and "PERSONAL_MARK" not in lm0
              and INDEX_START in lm0 and lm0.replace(render_index(P, collect_notes(P)), "").strip() == "## Active Issues"
              and any("빈 파일" in d and str(P.local_template) in d for d in done),
              "install: AGENTS.local.md 가 없으면 빈 파일로 시작(템플릿은 참고 경로만 알림), 자동 인덱스만 붙음")
        user_text = "# 개인\n\n<!-- 관리 메모 -->\n- PERSONAL_MARK\n- 사람이 쓴 줄\n"
        P.local_md.write_text(user_text, encoding="utf-8")       # 이미 쓰던 개인 지침(인덱스 없음)
        n_backup = len(list(P.backups.glob("AGENTS.local.md.*"))) if P.backups.is_dir() else 0
        install(P)
        lm1 = read_text(P.local_md)
        check(lm1.startswith(user_text.rstrip("\n")) and INDEX_START in lm1
              and len(list(P.backups.glob("AGENTS.local.md.*"))) == n_backup + 1,
              "install: 이미 있는 개인 지침은 덮어쓰지 않고 끝에 자동 인덱스만 붙임(처음 붙이기 전에 백업)")
        check(points_to(P.claude_local, P.local_md) and P.claude_md.is_symlink(), "install: CLAUDE.local.md·CLAUDE.md 링크")
        check(all(p in read_text(P.exclude).splitlines() for p in EXCLUDE_PATTERNS), "install: info/exclude")
        check((P.agents_skills / SKILLS[1] / "SKILL.md").is_file(), "install: Codex 스킬 링크")
        ca, xa = read_text(P.claude_agent), read_text(P.codex_agent)
        check("model: sonnet" in ca and "effort: high" in ca and "KEEPER_MARK" in ca, "Claude 기록 담당: sonnet + high")
        check('model = "gpt-6.1-terra"' in xa and 'model_reasoning_effort = "high"' in xa
              and f'name = "{CODEX_KEEPER}"' in xa, "Codex 기록 담당: 최신 Terra + high")
        cs = json.loads(read_text(P.claude_settings))
        post = cs["hooks"]["PostToolUse"][0]["hooks"][0]
        check(set(cs["hooks"]) == {"SessionStart", "UserPromptSubmit", "PostToolUse", "PostToolUseFailure", "Stop",
                                   "SessionEnd"}
              and not post.get("async") and post["command"].startswith("[ -f ") and post["command"].endswith("|| true"),
              "install: Claude 훅 6개(도구 훅은 동기, 스크립트가 없으면 그냥 통과)")
        xs = json.loads(read_text(P.codex_hooks))
        check(set(xs["hooks"]) == {"SessionStart", "UserPromptSubmit", "PostToolUse", "Stop", "SessionEnd"}
              and "hook codex" in json.dumps(xs) and "async" not in json.dumps(xs), "install: Codex 훅 5개(동기)")
        P.claude_settings.write_text(json.dumps({"permissions": {"allow": ["Bash(ls)"]}, "hooks": {"Stop": [
            {"hooks": [{"type": "command", "command": "other"}]},
            {"hooks": [{"type": "command", "command": "other2"},
                       {"type": "command", "command": "/old/.claude/skills/context-maintainer/scripts/issue_notes.py hook claude"}]}]}}))
        write_hook_configs(P)
        cs = json.loads(read_text(P.claude_settings))
        stop_cmds = [h["command"] for g in cs["hooks"]["Stop"] for h in g["hooks"]]
        check(cs["permissions"]["allow"] == ["Bash(ls)"] and "other" in stop_cmds and "other2" in stop_cmds
              and sum("issue_notes.py" in c for c in stop_cmds) == 1,
              "훅 합치기: 다른 설정과 같은 그룹의 다른 훅은 그대로, 우리 훅만 바꿈")
        good_settings = read_text(P.claude_settings)
        P.claude_settings.write_bytes(b'{"hooks": \xff}')
        try:
            write_hook_configs(P)
            stopped = False
        except SystemExit:
            stopped = True
        check(stopped and P.claude_settings.read_bytes() == b'{"hooks": \xff}', "install: 못 읽는 설정 파일은 덮어쓰지 않음")
        P.claude_settings.write_text(good_settings)
        res = subprocess.run(["/bin/sh", "-c", hook_command(P, "claude")], input="{}", capture_output=True, text=True)
        check(res.returncode == 0, "훅 명령: 스크립트 파일이 없어도 exit 0(메시지를 막지 않음)")
        spaced = Paths(tmp / "with space" / "repo", home, models)
        spaced.script.parent.mkdir(parents=True)
        spaced.script.write_text("import sys\nprint('RAN', sys.argv[1:])\nsys.exit(2)\n")
        res = subprocess.run(["/bin/sh", "-c", hook_command(spaced, "codex")], input="{}", capture_output=True, text=True)
        check(res.returncode == 0 and "RAN ['hook', 'codex']" in res.stdout,
              "훅 명령: 공백 경로도 실행하고, 스크립트가 exit 2 여도 막지 않음")
        check(install(P) == [], "install: 두 번째는 할 일 없음")
        personal = ["AGENTS.local.md", "CLAUDE.local.md", "CLAUDE.md", ".claude/skills/issue-notes/SKILL.md",
                    ".claude/agents/issue-notes-keeper.md", ".agents/skills/issue-notes",
                    ".codex/hooks.json", ".codex/agents/issue_notes_keeper.toml"]
        ignored = (git(["check-ignore", "--no-index"] + personal, main) or "").split()
        check(sorted(ignored) == sorted(personal), "git이 개인 파일을 모두 무시")
        check(not [p for p in lint(P, main) if p.level == "error"], "lint: 깨끗한 설치에 오류 없음")

        # 경로 일반화: 올릴 파일에는 사람마다 다른 경로가 없다
        check(not portability_problems(P) and f"{CLAUDE_KEEPER}" in read_text(P.claude_agent)
              and "메인 체크아웃의 .claude/skills/context-maintainer/subagents/keeper.md" in read_text(P.claude_agent)
              and str(P.keeper_template) not in read_text(P.codex_agent),
              "경로: 기록 담당 생성 파일에 절대 경로 없음(정본 위치는 상대 경로)")
        lnk = tmp / "linked-local.md"
        lnk.write_text("남의 파일\n", encoding="utf-8")
        saved_local = read_text(P.local_md)
        P.local_md.unlink()
        P.local_md.symlink_to(lnk)
        refresh_index(P)
        kept_link = P.local_md.is_symlink() and read_text(lnk) == "남의 파일\n"
        P.local_md.unlink()
        P.local_md.write_text(saved_local, encoding="utf-8")
        check(kept_link, "개인 지침이 다른 곳을 가리키는 링크면 고치지 않음(링크를 파일로 바꾸지 않음)")
        leak = P.skills / SKILLS[0] / "leak.md"
        leak.write_text(f"T={P.script}\n", encoding="utf-8")
        check(any("이 사람의 경로" in p.msg and "leak.md" in p.msg for p in lint(P, main)),
              "lint: 스킬 파일에 절대 경로가 들어오면 경고")
        leak.unlink()

        # 플러그인 모양: 스킬·훅은 플러그인, 메인 체크아웃은 세션 폴더로 찾는다(메인 밖 worktree 포함).
        # 사용자 범위로 설치해 어디서나 켜져 있어도, 저장소 설정이 켠 곳에서만 일한다.
        home2 = tmp / "home2"
        plug = tmp / "plugin cache" / PLUGIN_NAME / "abc123"                                   # Claude 캐시 모양
        plug2 = home2 / ".codex" / "plugins" / "cache" / "agent-plugins" / PLUGIN_NAME / "0.1.0"   # Codex 캐시 모양
        for root in (plug, plug2):
            shutil.copytree(sd, root / "skills", symlinks=True, ignore=shutil.ignore_patterns("personal-agent-regression"))
            for m in PLUGIN_MANIFESTS:
                (root / m).parent.mkdir(parents=True, exist_ok=True)
                (root / m).write_text(json.dumps({"name": PLUGIN_NAME}))
            (root / "hooks").mkdir()
            (root / "hooks" / "hooks.codex.json").write_text("{}")
            (root / SCRIPT_IN_PLUGIN).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(Path(__file__).resolve(), root / SCRIPT_IN_PLUGIN)   # 실행 비트 없이(캐시가 잃어도 돌아야 한다)
            if (Path(__file__).resolve().parent / "hook.py").is_file():
                shutil.copyfile(Path(__file__).resolve().parent / "hook.py", root / HOOK_IN_PLUGIN)
            (root / "skills" / "context-maintainer" / "subagents" / "keeper.md").write_text(
                "너는 PLUGIN_KEEPER 다. 규칙: {{SKILLS}}/issue-notes/SKILL.md\n", encoding="utf-8")
        pscript, pscript2 = plug / SCRIPT_IN_PLUGIN, plug2 / SCRIPT_IN_PLUGIN
        pm = tmp / "plugin space" / "repo"
        pm.mkdir(parents=True)
        run("git", "init", "-q", "-b", "main", cwd=pm)
        (pm / "AGENTS.md").write_text("# 팀\n", encoding="utf-8")
        (pm / ".claude").mkdir()
        (pm / ".claude" / "settings.json").write_text(json.dumps({"enabledPlugins": {f"{PLUGIN_NAME}@agent-plugins": True}}))
        (pm / ".codex").mkdir()
        (pm / ".codex" / "config.toml").write_text(f'[plugins."{PLUGIN_NAME}@agent-plugins"]\nenabled = true\n')
        run("git", "add", "AGENTS.md", ".claude/settings.json", ".codex/config.toml", cwd=pm)
        run("git", "commit", "-qm", "init", cwd=pm)          # 저장소가 켠다(커밋한 프로젝트 설정)
        # 예전 개인용 설치가 남은 상태: 스킬 사본·Codex 링크·개인 훅·프로젝트 기록 담당
        shutil.copytree(sd, pm / ".claude" / "skills", symlinks=True)
        (pm / ".agents" / "skills").mkdir(parents=True)
        (pm / ".agents" / "skills" / SKILLS[0]).symlink_to(f"../../.claude/skills/{SKILLS[0]}")
        old_local = {"permissions": {"allow": ["Bash(python3 x/issue_notes.py lint)"]}, "hooks": {"Stop": [{"hooks": [
            {"type": "command", "command": "other"},
            {"type": "command", "command": "/old/.claude/skills/context-maintainer/scripts/issue_notes.py hook claude"}]}]}}
        mine_hook = {"type": "command", "command": "python3 ~/my-tools/issue_notes.py sync-jira"}
        (pm / ".claude" / "settings.local.json").write_text(json.dumps(dict(old_local, hooks=dict(
            old_local["hooks"], PostToolUse=[{"hooks": [mine_hook]}]))))
        (pm / ".codex" / "hooks.json").write_text(json.dumps({"description": HOOK_DESC, "hooks": {"Stop": [
            {"hooks": [{"type": "command", "command": "/old/.claude/skills/context-maintainer/scripts/issue_notes.py hook codex"}]}]}}))
        (pm / ".claude" / "agents").mkdir()
        (pm / ".claude" / "agents" / f"{CLAUDE_KEEPER}.md").write_text("<!-- 자동 생성 파일. 옛 정의 -->\n")
        (pm / ".git" / "info").mkdir(exist_ok=True)
        (pm / ".git" / "info" / "exclude").write_text("\n".join((EXCLUDE_HEADER, "/.claude/skills/")) + "\n")
        pwt = tmp / "codex worktrees" / "e7e2" / "repo"       # 메인 밖 worktree(Codex 앱 모양)
        pwt.parent.mkdir(parents=True)
        run("git", "worktree", "add", "-q", "-b", "pw", str(pwt), cwd=pm)
        shutil.copytree(sd / SKILLS[0], pwt / ".claude" / "skills" / SKILLS[0])
        (pwt / ".claude" / "settings.local.json").write_text(json.dumps(old_local))
        other = tmp / "other repo"                              # 이 플러그인을 켜지 않은 저장소
        other.mkdir()
        run("git", "init", "-q", "-b", "main", cwd=other)

        # 켜기 판정: Claude 는 local 이 프로젝트 설정보다 먼저, Codex 는 .codex/config.toml, 명령은 둘 중 하나
        sw = {}
        for name, files in (("claude", {".claude/settings.json": {"enabledPlugins": {f"{PLUGIN_NAME}@m": True}}}),
                            ("claude_off", {".claude/settings.json": {"enabledPlugins": {f"{PLUGIN_NAME}@m": True}},
                                            ".claude/settings.local.json": {"enabledPlugins": {f"{PLUGIN_NAME}@m": False}}}),
                            ("codex", {".codex/config.toml": f'[plugins."{PLUGIN_NAME}@m"]\nenabled = true\n'}),
                            ("codex_off", {".codex/config.toml": f'[plugins."{PLUGIN_NAME}@m"]\nenabled = false\n'}),
                            ("claude_but_codex_off", {".claude/settings.json": {"enabledPlugins": {f"{PLUGIN_NAME}@m": True}},
                                                      ".codex/config.toml": f'[plugins."{PLUGIN_NAME}@m"]\nenabled = false\n'}),
                            ("other_plugin", {".claude/settings.json": {"enabledPlugins": {"x@m": True}}}),
                            ("none", {})):
            d = tmp / "switch" / name
            (d / ".git").mkdir(parents=True)
            for rel, body in files.items():
                (d / rel).parent.mkdir(parents=True, exist_ok=True)
                (d / rel).write_text(body if isinstance(body, str) else json.dumps(body))
            sw[name] = (opted_in(d, d, "claude"), opted_in(d, d, "codex"), opted_in(d, d / "깊은 폴더", None))
        check(sw == {"claude": (True, True, True), "claude_off": (False, False, False), "codex": (False, True, True),
                     "codex_off": (False, False, False), "claude_but_codex_off": (True, False, True),
                     "other_plugin": (False, False, False), "none": (False, False, False)}
              and opted_in(pm, pwt, "claude") and opted_in(pm, pwt, "codex"),
              "켜기 판정: Claude 설정(enabledPlugins)은 두 도구 공용 표시, Codex 설정이 말하면 그것이 먼저, local 이 먼저, "
              "worktree 는 커밋한 설정을 따름")
        forms = [f'[plugins."{PLUGIN_NAME}@m"] # 주석\nenabled = true\n',
                 f'plugins."{PLUGIN_NAME}@m".enabled = true\n',
                 f'[plugins]\n"{PLUGIN_NAME}@m" = {{ enabled = true }}\n',
                 f"[plugins.'{PLUGIN_NAME}@m']\nenabled = true\n",
                 f'[plugins]\n"{PLUGIN_NAME}@m".enabled = false\n']
        check([codex_switch(x) for x in forms] == [True, True, True, True, False] and codex_switch("x = 1\n") is None,
              "Codex 켜기 설정: 표·점 이름·인라인 표·작은따옴표 모양을 모두 읽음")

        os.environ["ISSUE_NOTES_PLUGIN_ROOT"] = str(plug)
        os.environ.pop("ISSUE_NOTES_MAIN", None)
        try:
            found = default_paths([str(pwt / "없는 폴더"), str(other)])
            outside = default_paths([str(other), str(tmp), ""])
        finally:
            os.environ["ISSUE_NOTES_MAIN"] = str(main)
            os.environ["ISSUE_NOTES_PLUGIN_ROOT"] = ""
        check(found is not None and found.plugin and found.main == pm.resolve() and found.skills == plug / "skills"
              and outside is None and git_main(pwt) == pm.resolve() and git_main(tmp) is None,
              "플러그인: 메인 밖 worktree 에서도 메인 체크아웃을 찾고, 켜지 않은 저장소·폴더는 None")
        PL = Paths(pm.resolve(), home2, models, plug)
        trust_pm = f'[projects."{pm.resolve()}"]\ntrust_level = "trusted"\n'     # Codex 가 이 저장소를 신뢰
        (home2 / ".codex").mkdir(parents=True, exist_ok=True)
        (home2 / ".codex" / "config.toml").write_text(trust_pm)
        penv = {k: v for k, v in os.environ.items()
                if not k.startswith("ISSUE_NOTES_") and k not in ("CLAUDE_PROJECT_DIR", "CLAUDE_CONFIG_DIR", "CODEX_HOME")}
        penv.update(ISSUE_NOTES_AGENT_HOME=str(home2), ISSUE_NOTES_CODEX_MODELS=str(models),
                    ISSUE_NOTES_INLINE_REFRESH="1", ISSUE_NOTES_CLOUD="0")

        def phook(tool: str, payload: Dict, **extra: str) -> subprocess.CompletedProcess:
            script = pscript if tool == "claude" else pscript2
            where = "/" if tool == "claude" else str(payload.get("cwd") or "/")    # Codex 훅 프로세스 폴더 = 세션 폴더
            return subprocess.run([sys.executable, str(script), "hook", tool], cwd=where, input=json.dumps(payload),
                                  capture_output=True, text=True, env=dict(penv, **extra), timeout=120)

        def ctx_of(r: subprocess.CompletedProcess) -> str:
            with contextlib.suppress(ValueError):
                return str((json.loads(r.stdout or "{}").get("hookSpecificOutput") or {}).get("additionalContext") or "")
            return ""

        r = phook("claude", {"hook_event_name": "SessionStart", "session_id": "pc1", "cwd": str(pwt), "source": "startup"},
                  CLAUDE_PROJECT_DIR=str(pwt))
        c1 = ctx_of(r)
        ca2 = read_text(PL.claude_agent)
        lm = read_text(PL.local_md)
        locs = [json.loads(read_text(f)) for f in (pm / ".claude" / "settings.local.json",
                                                    pwt / ".claude" / "settings.local.json")]
        check(r.returncode == 0 and "[개인 지침]" in c1 and "빈 파일" in c1 and str(PL.local_template) in c1
              and PL.local_md.is_file() and "PERSONAL_MARK" not in lm and INDEX_START in lm
              and PL.tool_link.is_symlink() and points_to(PL.tool_link, pscript) and os.access(pscript, os.X_OK),
              "플러그인 훅(Claude SessionStart, 메인 밖 worktree): 개인 지침을 빈 파일로 시작(템플릿은 알림만), "
              "고정 도구 링크(실행 가능)")
        check(PL.claude_agent == home2 / ".claude" / "agents" / f"{CLAUDE_KEEPER}.md" and "PLUGIN_KEEPER" in ca2
              and "<메인 체크아웃>/.local/agent-context/skills/issue-notes/SKILL.md" in ca2 and str(pm) not in ca2
              and points_to(PL.skills_link, plug / "skills")
              and f"  - {PLUGIN_NAME}:{SKILLS[0]}" in ca2
              and (home2 / ".codex" / "agents" / f"{CODEX_KEEPER}.toml").is_file(),
              "플러그인: 기록 담당은 사용자 폴더에, {{SKILLS}} 는 저장소마다 같은 상대 위치로(절대 경로 없음), 플러그인 스킬 이름도 미리 싣기")
        check("sync-jira" in json.dumps(locs[0]) and any((PL.backups / "hook-configs").glob("*settings.local.json")),
              "플러그인 Claude 훅: 이름만 같은 사람의 스크립트 훅(issue_notes.py sync-jira)은 안 지우고, 고치기 전 원본을 백업")
        check(all(not has_our_hooks(f) for f in personal_hook_files(PL, "claude"))
              and all(lc["permissions"] == old_local["permissions"] and "other" in json.dumps(lc["hooks"]) for lc in locs)
              and has_our_hooks(PL.codex_hooks) and (PL.agents_skills / SKILLS[0]).is_symlink(),
              "플러그인 Claude 훅: 메인·worktree 개인 설정의 Claude 훅만 지움(권한·다른 훅·Codex 쪽은 둠)")
        for i in range(4):
            phook("claude", {"hook_event_name": "PostToolUse", "session_id": "pc1", "cwd": str(pwt),
                             "tool_name": "Bash", "tool_input": {"command": f"ls {i}"}}, CLAUDE_PROJECT_DIR=str(pwt))
        r = phook("claude", {"hook_event_name": "Stop", "session_id": "pc1", "cwd": str(pwt)}, CLAUDE_PROJECT_DIR=str(pwt))
        first_reason = ctx_of(r)
        check(str(PL.skill_dir / "SKILL.md") in first_reason and len(first_reason.splitlines()) == 1
              and first_reason.endswith("기록 담당은 다음 세션부터 쓸 수 있습니다."),
              "첫 세션: 한 줄 안내에 기록 담당을 이번 세션에 쓸 수 없음을 표시")
        r = phook("codex", {"hook_event_name": "SessionStart", "session_id": "px1", "cwd": str(pwt)})
        xctx = ctx_of(r)
        check(r.returncode == 0 and "[개인 지침]" in xctx and str(plug2 / "skills") in xctx
              and has_our_hooks(PL.codex_hooks) and not (PL.agents_skills / SKILLS[0]).is_symlink(),
              "플러그인 Codex 훅(메인 밖 worktree): 개인 지침을 넣고 .agents 스킬 링크를 치움. 개인 Codex 훅은 자동으로 안 지움")
        trust = "".join(f'[hooks.state."{PLUGIN_NAME}@agent-plugins:hooks/hooks.codex.json:{k}:0:0"]\n'
                        f'trusted_hash = "sha256:x"\n' + ("enabled = false\n" if k == "stop" else "")
                        for k in CODEX_EVENT_KEYS)
        (home2 / ".codex" / "config.toml").write_text(trust + trust_pm)
        check(codex_trusted_events(PL) == set(CODEX_EVENT_KEYS.values()) - {"Stop"},
              "Codex 신뢰 기록 읽기: 꺼 둔 훅(enabled = false)은 신뢰로 안 침")
        trust = trust.replace("enabled = false\n", "")        # 이후로는 다섯 훅 모두 켠 상태
        (home2 / ".codex" / "config.toml").write_text(trust + trust_pm)
        phook("codex", {"hook_event_name": "UserPromptSubmit", "session_id": "px1", "cwd": str(pwt), "turn_id": "u1"})
        phook("codex", {"hook_event_name": "PostToolUse", "session_id": "px1", "cwd": str(pwt), "turn_id": "u1",
                        "tool_name": "Bash", "tool_input": {"command": "ls"}})
        phook("codex", {"hook_event_name": "UserPromptSubmit", "session_id": "px1", "cwd": str(pwt), "turn_id": "s9",
                        "agent_id": "a1", "agent_type": "worker"})          # 하위 에이전트 입력(부모 session_id)
        st = json.loads(read_text(state_path(PL, "codex", "px1")) or "{}")
        check((st.get("turn") or {}).get("tools") == 1 and (st.get("turn") or {}).get("id") == "u1",
              "플러그인 Codex 훅: 메인 밖 worktree 의 도구를 세고, 하위 에이전트의 입력은 메인 턴을 안 건드림")
        phook("codex", {"hook_event_name": "Stop", "session_id": "px1", "cwd": str(pwt), "turn_id": "u1"})
        phook("codex", {"hook_event_name": "SessionEnd", "session_id": "px1", "cwd": str(pwt)})
        check(codex_hooks_not_current(PL) == ([], []), "Codex 다섯 훅이 지금 판으로 돈 것을 기록")
        before_agents = (read_text(PL.claude_agent), read_text(PL.codex_agent))
        flip = repair(Paths(pm.resolve(), home2, models, plug2), "codex")
        on_codex = points_to(PL.tool_link, pscript2) and points_to(PL.skills_link, plug2 / "skills")
        flip += repair(PL, "claude")
        check(not flip and on_codex and points_to(PL.tool_link, pscript)
              and (read_text(PL.claude_agent), read_text(PL.codex_agent)) == before_agents,
              "플러그인: Claude·Codex 설치본을 번갈아 써도 링크만 조용히 옮기고 기록 담당 파일은 그대로")
        PL.tool_link.unlink()
        PL.tool_link.symlink_to(tmp / "지워진 캐시" / "issue_notes.py")
        healed = ensure_tool_link(PL, only_missing=True)
        kept = ensure_tool_link(Paths(pm.resolve(), home2, models, plug2), only_missing=True)
        check(healed and points_to(PL.tool_link, pscript) and not kept and points_to(PL.tool_link, pscript),
              "도구 링크: 끊긴 링크는 고치고 알림, only_missing 이면 멀쩡한 링크는 다른 설치본으로 안 옮김")
        before_state = sorted(p.name for p in PL.state.iterdir())
        r1 = phook("claude", {"hook_event_name": "SessionStart", "session_id": "po1", "cwd": str(other)},
                   CLAUDE_PROJECT_DIR=str(other))
        r2 = phook("codex", {"hook_event_name": "Stop", "session_id": "po2", "cwd": str(other)})
        r3 = phook("claude", {"hook_event_name": "UserPromptSubmit", "session_id": "po3", "cwd": str(pwt)},
                   CLAUDE_PROJECT_DIR=str(other))    # 켜지 않은 저장소에서 시작해 cd 로 켠 저장소에 들어온 Claude 세션
        check(r1.returncode == 0 and r1.stdout == "" and r2.returncode == 0 and r2.stdout.strip() == "{}"
              and r3.returncode == 0 and not state_path(PL, "claude", "po3").exists()
              and not (other / ".local").exists() and not (other / "AGENTS.local.md").exists()
              and sorted(p.name for p in PL.state.iterdir()) == before_state,
              "플러그인 훅: 켜지 않은 저장소에서 시작한 세션은 아무것도 안 함(cd 로 들어와도, Codex Stop 은 빈 JSON)")
        cmdc = plugin_hook_command("claude")
        rc = subprocess.run(["/bin/sh", "-c", cmdc], cwd=str(pwt), capture_output=True, text=True,
                            input=json.dumps({"hook_event_name": "UserPromptSubmit", "session_id": "pc2", "cwd": str(pwt)}),
                            env=dict(penv, CLAUDE_PLUGIN_ROOT=str(plug), CLAUDE_PROJECT_DIR=str(pwt)))
        rb = subprocess.run(["/bin/sh", "-c", cmdc], cwd=str(tmp), input="{}", capture_output=True, text=True,
                            env=dict(penv, CLAUDE_PLUGIN_ROOT=str(tmp / "없음")))
        check(rc.returncode == 0 and state_path(PL, "claude", "pc2").is_file() and rb.returncode == 0,
              "플러그인 훅 명령: CLAUDE_PLUGIN_ROOT 로 스크립트를 찾고(공백 경로), 스크립트가 없어도 exit 0")
        excl = read_text(PL.exclude).splitlines()
        ign = (git(["check-ignore", "--no-index", "AGENTS.local.md", ".local/agent-context/x", ".agents/skills/x",
                    ".codex/config.toml", "plugins/x/SKILL.md"], pm) or "").split()
        check(all(p in excl for p in PLUGIN_EXCLUDE_PATTERNS) and "/CLAUDE.md" in excl and PL.claude_md.is_symlink()
              and sorted(ign) == [".local/agent-context/x", "AGENTS.local.md"],
              "플러그인: exclude 에는 이 플러그인이 만든 개인 파일만(CLAUDE.md 는 링크를 만들었을 때만)")
        # Codex 호출이 쓰기를 못 하면(샌드박스) 훅이 대신 점검을 남기고, 성공 표시 없는 기록 명령은 신호가 아님
        t_cmd = f'{PL.tool()} checkpoint candidate "$SUMMARY"'      # 셸 변수: 실제 요약은 CLI 출력에서 읽는다
        n_log = len(read_text(PL.checkpoints).splitlines())
        phook("codex", {"hook_event_name": "UserPromptSubmit", "session_id": "px2", "cwd": str(pwt), "turn_id": "v1"})
        for i in range(4):
            phook("codex", {"hook_event_name": "PostToolUse", "session_id": "px2", "cwd": str(pwt), "turn_id": "v1",
                            "tool_name": "Bash", "tool_input": {"command": f"ls {i}"}, "tool_response": ""})
        phook("codex", {"hook_event_name": "PostToolUse", "session_id": "px2", "cwd": str(pwt), "turn_id": "v1",
                        "tool_name": "Bash", "tool_input": {"command": f"{PL.tool()} add-rule 절 줄"},
                        "tool_response": "PermissionError: [Errno 1] Operation not permitted"})
        mid = json.loads(read_text(state_path(PL, "codex", "px2")) or "{}").get("turn") or {}
        phook("codex", {"hook_event_name": "PostToolUse", "session_id": "px2", "cwd": str(pwt), "turn_id": "v1",
                        "tool_name": "Bash", "tool_input": {"command": t_cmd},
                        "tool_response": f"{CHECKPOINT_DEFERRED} candidate — 샌드박스 후보 (훅이 대신 남긴다)"})
        logs = read_text(PL.checkpoints).splitlines()[n_log:]
        r = phook("codex", {"hook_event_name": "Stop", "session_id": "px2", "cwd": str(pwt), "turn_id": "v1"})
        check(not mid.get("signal") and any('"샌드박스 후보"' in ln and '"by": "hook"' in ln for ln in logs)
              and r.stdout.strip() == "{}",
              "Codex: 막힌 기록 명령(성공 표시 없음)은 신호가 아니고, 막힌 checkpoint 는 훅이 대신 남겨 턴이 닫힘")
        check(tool_signal(PL, "Bash", {"command": f"{PL.tool()} new-issue a b"}, "", "만들었다: x\n" + DONE_MARK.format("new-issue"))
              == "updated" and tool_signal(PL, "Bash", {"command": f"{PL.tool()} new-issue a b"}, "", "Traceback ...") == ""
              and tool_signal(PL, "collaboration.spawn_agent", {"agent_type": CODEX_KEEPER}) == "delegated"
              and tool_signal(PL, "spawn_agent", {"message": f"{CODEX_KEEPER} 처럼 정리해 줘"}) == "",
              "신호: 기록 명령은 성공 표시가 있어야, 이름공간이 붙은 spawn_agent 도 위임으로 보되 메시지 글자만으로는 아님")
        conly = tmp / "claude only repo"                  # Claude 만 켠 저장소: Codex 훅은 아무것도 안 해야 한다
        (conly / ".claude").mkdir(parents=True)
        run("git", "init", "-q", "-b", "main", cwd=conly)
        (conly / ".claude" / "settings.json").write_text(json.dumps({"enabledPlugins": {f"{PLUGIN_NAME}@m": True}}))
        rx = subprocess.run([sys.executable, str(pscript2), "hook", "codex"], cwd=str(conly), capture_output=True, text=True,
                            input=json.dumps({"hook_event_name": "SessionStart", "session_id": "pz", "cwd": str(conly)}),
                            env=penv, timeout=120)
        rpc = subprocess.run([sys.executable, str(pscript2), "hook", "codex"], cwd=str(pwt), capture_output=True, text=True,
                             input=json.dumps({"hook_event_name": "PostToolUse", "session_id": "pq", "cwd": str(conly),
                                               "tool_name": "Bash", "tool_input": {"command": "ls"}}), env=penv, timeout=120)
        saved_cfg0 = read_text(home2 / ".codex" / "config.toml")
        (home2 / ".codex" / "config.toml").write_text(saved_cfg0 + f'[projects."{conly.resolve()}"]\ntrust_level = "trusted"\n')
        rx2 = subprocess.run([sys.executable, str(pscript2), "hook", "codex"], cwd=str(conly), capture_output=True, text=True,
                             input=json.dumps({"hook_event_name": "SessionStart", "session_id": "pz2", "cwd": str(conly)}),
                             env=penv, timeout=120)
        (home2 / ".codex" / "config.toml").write_text(saved_cfg0)
        check(rx.returncode == 0 and rx.stdout == "" and "[개인 지침]" in rx2.stdout and (conly / "AGENTS.local.md").exists()
              and state_path(PL, "codex", "pq").is_file(),
              "Codex 훅: 저장소가 Claude 설정으로만 켜도 Codex 가 신뢰하면 일함(신뢰 전에는 아님), "
              "명령의 작업 폴더가 아니라 세션 폴더 저장소에 셈")
        mixed = [p for p in lint(PL, pwt) if "예전 개인용 설치" in p.msg]
        left0 = personal_leftovers(PL)
        try:
            retire_personal(PL)
            refused = False
        except SystemExit:
            refused = True
        check(left0 and mixed and mixed[0].level == "info" and refused and personal_leftovers(PL) == left0,
              "플러그인 lint: 한쪽 도구만 플러그인이면 남은 개인용 설치는 참고로만, retire-personal 은 거절하고 아무것도 안 옮김")
        (home2 / ".claude" / "plugins").mkdir(parents=True, exist_ok=True)
        (home2 / ".claude" / "plugins" / "installed_plugins.json").write_text(
            json.dumps({"plugins": {f"{PLUGIN_NAME}@agent-plugins": []}}))
        (home2 / ".codex" / "config.toml").write_text(f'[plugins."{PLUGIN_NAME}@agent-plugins"]\nenabled = true\n' + trust + trust_pm)
        mixed = [p for p in lint(PL, pwt) if "예전 개인용 설치" in p.msg]
        check(mixed and mixed[0].level == "warn" and "retire-personal" in mixed[0].msg,
              "플러그인 lint: 두 도구 다 플러그인이면 남은 개인용 설치를 경고(retire-personal)")
        hidden = tmp / "codex 설치본 숨김"
        plug2.rename(hidden)                    # 설정 줄만 남고 Codex 설치본이 없는 상태
        try:
            retire_personal(PL)
            refused0 = False
        except SystemExit as e:
            refused0 = "codex" in str(e)
        hidden.rename(plug2)
        mine = PL.claude_agent.read_text(encoding="utf-8")
        PL.claude_agent.write_text("---\nname: issue-notes-keeper\n---\n내가 쓴 기록 담당\n", encoding="utf-8")
        kept_mine = not sync_agents(PL) or "내가 쓴" in read_text(PL.claude_agent)
        mine_info = [p for p in lint(PL, pwt) if "사람이 쓴 같은 이름" in p.msg]
        PL.claude_agent.write_text(mine, encoding="utf-8")
        check(refused0, "retire-personal: Codex 설정 줄만 있고 설치본이 없으면 거절")
        check(kept_mine and "내가 쓴" not in read_text(PL.claude_agent) and mine_info and mine_info[0].level == "info",
              "사람이 쓴 같은 이름 기록 담당은 덮지 않고 lint 는 참고로만")
        with open(pscript2, "a", encoding="utf-8") as f:
            f.write("\n# 갱신\n")             # Codex 플러그인 내용이 바뀜(같은 판으로 내용 갱신)
        stale_lint = [p for p in lint(PL, pwt) if "Codex 플러그인이 바뀐 뒤" in p.msg]
        try:
            retire_personal(PL)
            refused2 = False
        except SystemExit as e:
            refused2 = "아직 안 돈" in str(e)
        check(stale_lint and stale_lint[0].level == "warn" and refused2 and has_our_hooks(PL.codex_hooks),
              "Codex 플러그인이 바뀐 뒤 훅이 아직 안 돌았으면 lint 경고, retire-personal 거절(옛 신뢰 기록은 믿지 않음)")
        for ev_name in ("SessionStart", "UserPromptSubmit", "PostToolUse", "Stop", "SessionEnd"):
            phook("codex", {"hook_event_name": ev_name, "session_id": "px3", "cwd": str(pwt), "turn_id": "w1",
                            "tool_name": "Bash", "tool_input": {"command": "ls"}})
        # 이름이 다른 예전 설치(legacy)도 같이 옮긴다
        legacy = pm / ".claude" / "skills" / "old-notes"
        (legacy / "scripts").mkdir(parents=True)
        (legacy / "SKILL.md").write_text("---\nname: old\n---\n")
        (PL.agents_skills / "old-notes").symlink_to("../../.claude/skills/old-notes")
        (pm / ".claude" / "agents" / "old-keeper.md").write_text("<!-- 자동 생성 파일 -->\n")
        (pm / ".codex" / "agents").mkdir(parents=True, exist_ok=True)
        (pm / ".codex" / "agents" / "old_keeper.toml").write_text("# 자동 생성 파일\n")
        loc = json.loads(read_text(pm / ".claude" / "settings.local.json"))
        loc.setdefault("hooks", {}).setdefault("Stop", []).append(
            {"hooks": [{"type": "command", "command": "/x/legacy_tool.py hook claude"}]})
        (pm / ".claude" / "settings.local.json").write_text(json.dumps(loc))
        old_tool = PL.project_skills / "old-notes" / "scripts" / "legacy_tool.py"
        cur = read_text(PL.local_md)              # 플러그인이 붙인 새 블록: 기존 제목 아래
        cur = INDEX_BLOCK_RE.sub("", cur).replace("## Active Issues", "").strip()
        atomic_write(PL.local_md, "# 개인\n\n## 규칙\n\n- `old-notes` 스킬을 쓴다\n\n## Active Issues\n\n"
                     + render_index(PL, collect_notes(PL)) + "\n<!-- oldctx:index:start 옛 -->\n- 옛 목록\n<!-- oldctx:index:end -->\n"
                     + cur + f"\n- 옛 도구 {old_tool}, `old-keeper`, `old_keeper`, {PL.personal_script}\n")
        retire_personal(PL, legacy_skills=("old-notes=issue-notes",), legacy_scripts=("legacy_tool.py",),
                        legacy_keepers=("old-keeper",), legacy_index=("oldctx",))
        bk = sorted(PL.backups.glob("personal-*"))
        lm = read_text(PL.local_md)
        lp = [p for p in lint(PL, pwt) if p.level in ("error", "warn")]
        parts_ok = {"left": not personal_leftovers(PL), "bk": bool(bk) and (bk[-1] / "main" / "skills" / SKILLS[1] / "SKILL.md").is_file(),
                    "legacy_bk": bool(bk) and (bk[-1] / "main" / "skills" / "old-notes" / "SKILL.md").is_file(),
                    "heading": lm.count("## Active Issues") == 1, "rename": "old-notes" not in lm, "lint": not lp,
                    "tools": str(old_tool) not in lm and str(PL.personal_script) not in lm, "oldrows": "옛 목록" not in lm}
        if not all(parts_ok.values()):
            print("retire 검사 세부:", parts_ok, [p.msg for p in lp][:3])
        check(not personal_leftovers(PL) and bk and (bk[-1] / "main" / "skills" / SKILLS[1] / "SKILL.md").is_file()
              and (bk[-1] / "main" / "skills" / "old-notes" / "SKILL.md").is_file()
              and not (PL.agents_skills / "old-notes").is_symlink() and not (pm / ".codex" / "agents" / "old_keeper.toml").exists()
              and not has_our_hooks(pm / ".claude" / "settings.local.json") and not has_our_hooks(PL.codex_hooks)
              and str(PL.personal_script) not in lm and str(old_tool) not in lm and f"옛 도구 {PL.tool_link}" in lm
              and f"`{CLAUDE_KEEPER}`, `{CODEX_KEEPER}`" in lm and "oldctx" not in lm and lm.count(INDEX_START.split(" 훅")[0]) == 1
              and lm.count("## Active Issues") == 1 and lm.index("## Active Issues") < lm.index(INDEX_START.split(" 훅")[0])
              and "`issue-notes` 스킬을 쓴다" in lm and "old-notes" not in lm and "옛 목록" not in lm
              and not (pwt / ".claude" / "skills" / SKILLS[0]).exists()
              and json.loads(read_text(pm / ".claude" / "settings.local.json"))["permissions"] == old_local["permissions"]
              and not lp,
              "retire-personal: 사본·링크·옛 기록 담당·개인 훅(옛 이름 포함)을 백업으로 옮기고, 개인 지침의 옛 도구 경로·"
              "기록 담당 이름·인덱스 표시를 새 것으로(인덱스 블록은 하나), lint 깨끗")
        HOOK_SCRIPT_NAMES[:] = ["context-maintainer/scripts/issue_notes.py"]
        check(retire_personal(PL) == [], "retire-personal: 두 번째는 할 일 없음")
        tracked_copy = pwt / ".claude" / "skills" / SKILLS[0] / "SKILL.md"
        tracked_copy.parent.mkdir(parents=True)
        tracked_copy.write_text("---\nname: x\n---\n")
        run("git", "add", "-f", str(tracked_copy), cwd=pwt)
        run("git", "commit", "-qm", "tracked copy", cwd=pwt)
        check(not personal_leftovers(PL) and retire_personal(PL) == [] and tracked_copy.is_file(),
              "retire-personal·lint: git 이 관리하는 스킬 사본은 남은 설치로 안 세고 옮기지도 않음")
        rt = subprocess.run(["/bin/sh", "-c", TOOL_DEF + '; printf %s "$T"'], cwd=str(pwt), capture_output=True, text=True)
        rs = subprocess.run(["/bin/sh", "-c", TOOL_DEF + '; "$T" status'], cwd=str(pwt), capture_output=True, text=True,
                            env=penv)
        ro = subprocess.run([sys.executable, str(pscript), "status"], cwd=str(other), capture_output=True, text=True,
                            env=penv)
        check(os.path.normpath(rt.stdout.strip()) == str(PL.tool_link) and "설치 모양: 플러그인" in rs.stdout
              and ro.returncode != 0 and "켠 저장소" in ro.stderr,
              "도구 정의(T=): worktree 에서 고정 링크로 플러그인 스크립트를 부르고, 켜지 않은 저장소에서 명령은 멈춤")
        fresh = tmp / "fresh repo"                       # 처음 켠 저장소에서 명령부터 돌려도 .local 이 커밋에 안 섞임
        (fresh / ".claude").mkdir(parents=True)
        run("git", "init", "-q", "-b", "main", cwd=fresh)
        (fresh / ".claude" / "settings.json").write_text(json.dumps({"enabledPlugins": {f"{PLUGIN_NAME}@m": True}}))
        subprocess.run([sys.executable, str(pscript), "status"], cwd=str(fresh), capture_output=True, text=True, env=penv)
        st_out = git(["status", "--porcelain", "--untracked-files=all"], fresh) or ""
        check((fresh / ".local" / "agent-context").is_dir() and ".local" not in st_out
              and "/.local/agent-context/" in read_text(fresh / ".git" / "info" / "exclude"),
              "실행 기록 폴더: 처음 만들기 전에 git 제외 목록부터 넣음(명령만 돌려도 커밋에 안 섞임)")
        pycache = (plug2 / SCRIPT_IN_PLUGIN).with_name("__pycache__")
        shutil.rmtree(pycache, ignore_errors=True)       # 앞 검사가 켠 저장소에서 불러 만든 캐시는 지운다
        rh = subprocess.run(["/bin/sh", "-c", plugin_hook_command("codex")], cwd=str(other), capture_output=True, text=True,
                            input=json.dumps({"hook_event_name": "Stop", "session_id": "ph"}),
                            env=dict(penv, CLAUDE_PLUGIN_ROOT=str(plug2)))
        rh_loaded = pycache.exists()                     # 켜지 않은 저장소: 큰 스크립트를 불러오지 않았다(캐시 없음)
        rk = subprocess.run(["/bin/sh", "-c", plugin_hook_command("codex")], cwd=str(pwt), capture_output=True, text=True,
                            input=json.dumps({"hook_event_name": "UserPromptSubmit", "session_id": "pk", "turn_id": "k1"}),
                            env=dict(penv, CLAUDE_PLUGIN_ROOT=str(plug2)))
        check(rh.returncode == 0 and rh.stdout.strip() == "{}" and not rh_loaded
              and rk.returncode == 0 and state_path(PL, "codex", "pk").is_file(),
              "훅 입구(hook.py): 켜지 않은 저장소에서는 큰 스크립트를 안 읽고 끝냄(Codex Stop 은 {}), 켠 저장소에서는 처리")
        # 클라우드 세션(프로젝트 스레드): 저장소 위 폴더(/home/claude 모양)에서 시작해도 아래의 켠 저장소를 찾는다.
        # 기록 담당은 만들지 않고(사용자 폴더가 사라진다), 노트를 커밋·푸시하라고 알린다. 로컬(클라우드 아님)은 예전대로 안 일한다.
        cpar = tmp / "cloud home"
        cm = cpar / "repo"
        cm.mkdir(parents=True)
        (cpar / "aaa not enabled").mkdir()
        run("git", "init", "-q", "-b", "main", cwd=cpar / "aaa not enabled")
        run("git", "init", "-q", "-b", "main", cwd=cm)
        (cm / ".claude").mkdir()
        (cm / ".claude" / "settings.json").write_text(json.dumps({"enabledPlugins": {f"{PLUGIN_NAME}@agent-plugins": True}}))
        run("git", "add", ".claude/settings.json", cwd=cm)
        run("git", "commit", "-qm", "init", cwd=cm)
        home3 = tmp / "home3"
        cenv = dict(penv, ISSUE_NOTES_AGENT_HOME=str(home3), CLAUDE_PLUGIN_ROOT=str(plug), CLAUDE_PROJECT_DIR=str(cpar))
        cenv.pop("CLAUDE_CODE_REMOTE", None)

        def chook(payload: Dict, cloud: Optional[str], where: Optional[Path] = None) -> subprocess.CompletedProcess:
            e = dict(cenv)
            e.pop("CLAUDE_CODE_REMOTE_ENVIRONMENT_TYPE", None)
            if cloud in (None, "remote-only"):  # 실제 환경 변수로 판정(remote-only: 내 컴퓨터의 원격 조종 모양)
                e.pop("ISSUE_NOTES_CLOUD", None)
                e["CLAUDE_CODE_REMOTE"] = "true"
                if cloud is None:
                    e["CLAUDE_CODE_REMOTE_ENVIRONMENT_TYPE"] = "cloud_default"
            else:
                e["ISSUE_NOTES_CLOUD"] = cloud
            return subprocess.run(["/bin/sh", "-c", plugin_hook_command("claude")], cwd=str(where or cpar), input=json.dumps(
                dict({"session_id": "cl1", "cwd": str(cpar)}, **payload)), capture_output=True, text=True, env=e, timeout=120)
        local = chook({"hook_event_name": "SessionStart", "source": "startup"}, "0")
        check(local.returncode == 0 and local.stdout.strip() == "" and not (cm / ".local").exists()
              and not (cm / "AGENTS.local.md").exists(),
              "클라우드 아님: 저장소 위 폴더에서 시작한 세션은 예전대로 아무것도 안 함")
        ro = chook({"hook_event_name": "SessionStart", "source": "startup"}, "remote-only")
        check(ro.returncode == 0 and ro.stdout.strip() == "" and not (cm / ".local").exists(),
              "CLAUDE_CODE_REMOTE 만 있고 클라우드 환경 종류가 없으면(내 컴퓨터) 클라우드로 보지 않음")
        cs = chook({"hook_event_name": "SessionStart", "source": "startup"}, None)
        ctx = ((json.loads(cs.stdout or "{}").get("hookSpecificOutput") or {}).get("additionalContext") or "")
        check(cs.returncode == 0 and CLOUD_NOTE in ctx and (cm / "AGENTS.local.md").is_file()
              and not (cpar / "aaa not enabled" / ".local").exists()
              and not (home3 / ".claude" / "agents" / f"{CLAUDE_KEEPER}.md").exists()
              and not (home3 / ".codex" / "agents" / f"{CODEX_KEEPER}.toml").exists()
              and "기록 담당" not in ctx.replace(CLOUD_NOTE, ""),
              "클라우드: 저장소 위 폴더에서 시작해도 켠 저장소를 찾아 일하고, 기록 담당은 안 만들고, 커밋·푸시를 알림")
        chook({"hook_event_name": "UserPromptSubmit"}, "1")
        for _ in range(TOOL_THRESHOLD):
            chook({"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {"command": "ls"}}, "1")
        cst = chook({"hook_event_name": "Stop"}, "1")
        with open(cm / "AGENTS.local.md", "a", encoding="utf-8") as f:
            f.write("\n- CLOUD_RULE_MARK\n")
        cc = chook({"hook_event_name": "SessionStart", "source": "compact"}, "1")
        cctx = ((json.loads(cc.stdout or "{}").get("hookSpecificOutput") or {}).get("additionalContext") or "")
        check((cm / "CLAUDE.local.md").is_symlink() and "CLOUD_RULE_MARK" in cctx and COMPACT_NOTE_CLOUD in cctx
              and COMPACT_NOTE not in cctx,
              "클라우드: 압축 뒤에도 개인 지침·인덱스를 다시 넣음(Claude 가 저장소 위에서 시작해 스스로 못 읽는다)")
        bad_note = cm / NOTES_REL / "2026-01-01-cloud-lint" / "notes.md"
        bad_note.parent.mkdir(parents=True)
        bad_note.write_text("# 상태 줄이 없는 노트\n", encoding="utf-8")
        cc2 = chook({"hook_event_name": "SessionStart", "source": "compact", "cwd": str(cm)}, "1", cm)
        cctx2 = ((json.loads(cc2.stdout or "{}").get("hookSpecificOutput") or {}).get("additionalContext") or "")
        check("CLOUD_RULE_MARK" in cctx2 and "고칠 것" in cctx2 and "기록 담당" not in cctx2.replace(CLOUD_NOTE, ""),
              "클라우드: cd 로 저장소 안에 들어간 뒤 압축돼도 개인 지침을 다시 넣음(세션 시작 폴더로 판단)")
        sctx = ((json.loads(cst.stdout or "{}").get("hookSpecificOutput") or {}).get("additionalContext") or "")
        check(CLOUD_STOP_NOTE in sctx and "다음 세션부터" not in sctx,
              "클라우드: 턴 끝 점검이 직접 쓰기와 커밋·푸시를 알림(다음 세션 기록 담당 안내 없음)")
        os.environ["ISSUE_NOTES_CLOUD"] = "1"
        try:
            starts = cloud_starts(str(cpar))
            inside = cloud_starts(str(cm / ".claude"))
            preferred = cloud_starts(str(cpar), str(cm / ".claude"))
        finally:
            os.environ["ISSUE_NOTES_CLOUD"] = "0"
        check(starts == [str(cpar), str(cpar / "aaa not enabled"), str(cm)] and inside == [str(cm / ".claude")]
              and preferred == [str(cpar), str(cm), str(cpar / "aaa not enabled")]
              and cloud_starts(str(cpar)) == [str(cpar)],
              "클라우드 후보 폴더: 저장소 밖일 때만 바로 아래 checkout 을 더함(지금 폴더가 든 것 먼저, 로컬은 그대로)")
        zz = cpar / "zzz enabled"                     # 켠 저장소가 둘: 세션은 처음 고른 저장소에 묶인다
        zz.mkdir()
        run("git", "init", "-q", "-b", "main", cwd=zz)
        (zz / ".claude").mkdir()
        (zz / ".claude" / "settings.json").write_text(json.dumps({"enabledPlugins": {f"{PLUGIN_NAME}@agent-plugins": True}}))
        chook({"session_id": "pin1", "hook_event_name": "UserPromptSubmit"}, "1")
        chook({"session_id": "pin1", "hook_event_name": "PostToolUse", "tool_name": "Bash",
               "tool_input": {"command": "ls"}, "cwd": str(zz)}, "1", zz)
        PC = Paths(cm.resolve(), home3, models, plug)
        pinned = json.loads(read_text(state_path(PC, "claude", "pin1")) or "{}")
        fresh_z = chook({"session_id": "pin2", "hook_event_name": "UserPromptSubmit", "cwd": str(zz)}, "1", zz)
        check(((pinned.get("turn") or {}).get("tools") == 1) and not (zz / ".local" / "agent-context" / "state"
                                                                   / "claude-pin1.json").exists()
              and fresh_z.returncode == 0 and (zz / ".local" / "agent-context" / "state" / "claude-pin2.json").is_file(),
              "클라우드: 켠 저장소가 여럿이면 세션은 처음 고른 저장소에 묶이고, 새 세션은 지금 폴더의 저장소를 고름")
        mf = tmp / "mode.md"
        mf.write_text("a\n")
        os.chmod(mf, 0o644)
        atomic_write(mf, "b\n")
        mode_ok = (mf.stat().st_mode & 0o777) == 0o644
        (home2 / ".claude").mkdir(parents=True, exist_ok=True)
        native_default = agents_md_native(PL)
        (home2 / ".claude" / "settings.json").write_text(json.dumps({"enabledPlugins": {"cc-plugin-agents-md@builtin": False}}))
        native_off = agents_md_native(PL)
        (home2 / ".claude" / "settings.json").unlink()
        check(mode_ok and native_default and not native_off,
              "파일 권한 유지(atomic_write), AGENTS.md 는 Claude 내장 플러그인이 읽으니 끈 경우에만 훅이 넣음")
        lnk_home = tmp / "codex 링크 집"
        lnk_home.symlink_to(home2 / ".codex")
        check(plugin_fingerprint(lnk_home / "plugins" / "cache" / "agent-plugins" / PLUGIN_NAME / "0.1.0") == plugin_fingerprint(plug2),
              "판 구별: 링크를 거친 CODEX_HOME 경로도 같은 판으로 봄")
        tr = tmp / "tracked links repo"                  # git 이 관리하는 스킬 링크·링크로 둔 개인 설정은 건드리지 않음
        (tr / ".agents" / "skills").mkdir(parents=True)
        (tr / "shared").mkdir()
        run("git", "init", "-q", "-b", "main", cwd=tr)
        (tr / ".agents" / "skills" / SKILLS[0]).symlink_to("../../shared")
        (tr / ".codex").mkdir()
        (tr / ".codex" / "config.toml").write_text(f'[plugins."{PLUGIN_NAME}@m"]\nenabled = true\n')
        (tr / ".claude").mkdir()
        (tr / ".claude" / "settings.json").write_text(json.dumps({"enabledPlugins": {f"{PLUGIN_NAME}@m": True}}))
        run("git", "add", ".", cwd=tr)
        run("git", "commit", "-qm", "init", cwd=tr)
        dot = tmp / "dotfiles-settings.json"
        dot.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [
            {"type": "command", "command": "/x/.claude/skills/context-maintainer/scripts/issue_notes.py hook claude"}]}]}}))
        (tr / ".claude" / "settings.local.json").symlink_to(dot)
        with open(tr / ".git" / "info" / "exclude", "a", encoding="utf-8") as f:
            f.write("/.claude/settings.local.json\n")    # Claude Code 가 전역 제외 목록에 넣는 파일(그 설정이 없는 컴퓨터에서도 같게)
        PT = Paths(tr.resolve(), home2, models, plug)
        did = repair(Paths(tr.resolve(), home2, models, plug2), "codex") + repair(PT, "claude")
        check((tr / ".agents" / "skills" / SKILLS[0]).is_symlink() and (tr / ".claude" / "settings.local.json").is_symlink()
              and has_our_hooks(dot) and any("링크인 개인 설정" in d for d in did)
              and not (git(["status", "--porcelain"], tr) or "").strip(),
              "git 이 관리하는 스킬 링크는 안 지우고, 링크로 둔 개인 설정은 파일로 안 바꾸고 알림")
        bad = subprocess.run([sys.executable, str(plug2 / HOOK_IN_PLUGIN), "hook", "codex"], cwd=str(other),
                             input=b'{"hook_event_name": "Stop", "x": "\xff\xfe"}', capture_output=True,
                             env=dict(penv, LANG="en_US.ISO8859-1", LC_ALL="en_US.ISO8859-1"))
        badin = subprocess.run([sys.executable, str(pscript2), "hook", "codex"], cwd=str(pwt),
                               input=b'{"hook_event_name": "SessionStart", "session_id": "pu", "x": "\xff"}', capture_output=True,
                               env=dict(penv, LANG="en_US.ISO8859-1", LC_ALL="en_US.ISO8859-1"), timeout=120)
        check(bad.returncode == 0 and bad.stdout.strip() == b"{}" and badin.returncode == 0
              and "[개인 지침]" in badin.stdout.decode("utf-8", "replace"),
              "훅 입출력: 깨진 바이트·UTF-8 아닌 로캘에서도 멈추지 않고 출력(Codex Stop 은 {})")
        check(deferred_checkpoint("Bash", {"command": "cat out.txt"},
                                  f"{CHECKPOINT_DEFERRED} candidate — 옛 출력 (훅이 대신 남긴다)") is None,
              "훅이 대신 남기는 기록은 실제 checkpoint 호출일 때만(저장한 출력을 다시 보여 줘도 아님)")
        untr = tmp / "untrusted repo"                    # Codex 가 신뢰하지 않은 저장소: 설정이 켜도 Codex 훅은 일하지 않음
        (untr / ".codex").mkdir(parents=True)
        run("git", "init", "-q", "-b", "main", cwd=untr)
        (untr / ".codex" / "config.toml").write_text(f'[plugins."{PLUGIN_NAME}@m"]\nenabled = true\n')
        (untr / "docs" / "issues" / "2026-01-01-x").mkdir(parents=True)
        (untr / "docs" / "issues" / "2026-01-01-x" / "notes.md").write_text("# 남의 노트 제목\n\n> Status: 열림\n")
        ru = subprocess.run([sys.executable, str(pscript2), "hook", "codex"], cwd=str(untr), capture_output=True, text=True,
                            input=json.dumps({"hook_event_name": "SessionStart", "session_id": "pt", "cwd": str(untr)}),
                            env=penv, timeout=120)
        check(ru.returncode == 0 and ru.stdout == "" and not (untr / "AGENTS.local.md").exists() and not (untr / ".local").exists()
              and codex_trusts(home2 / ".codex", pm.resolve(), pwt) and not codex_trusts(home2 / ".codex", untr, untr),
              "Codex 훅: 신뢰하지 않은 저장소는 설정이 켜도 아무것도 안 함(그 저장소 내용을 대화에 넣지 않음), worktree 는 메인 신뢰를 따름")
        prose = "# 개인\n\n예시: `<!-- issue-notes:index:start -->` 와\n    <!-- issue-notes:index:start 예시 -->\n    x\n    <!-- issue-notes:index:end -->\n"
        check(apply_index(prose, "BLOCK") == prose.rstrip("\n") + "\n\n## Active Issues\n\nBLOCK\n",
              "인덱스: 글 속 예시·들여 쓴 표시는 건드리지 않고 줄 맨 앞의 표시만 관리")
        cfg_off = read_text(home2 / ".codex" / "config.toml").replace(
            ':stop:0:0"]\ntrusted_hash = "sha256:x"\n', ':stop:0:0"]\ntrusted_hash = "sha256:x"\nenabled = false\n')
        saved_cfg = read_text(home2 / ".codex" / "config.toml")
        (home2 / ".codex" / "config.toml").write_text(cfg_off)
        try:
            retire_personal(PL)
            refused_off = False
        except SystemExit as e:
            refused_off = "꺼 둔" in str(e) and "Stop" in str(e)
        (home2 / ".codex" / "config.toml").write_text(saved_cfg)
        check(codex_disabled_events(Paths(pm.resolve(), home2, models, plug)) == [] and refused_off,
              "retire-personal: Codex /hooks 에서 꺼 둔 플러그인 훅이 있으면 거절")
        trk = tmp / "tracked local repo"
        (trk / ".claude").mkdir(parents=True)
        run("git", "init", "-q", "-b", "main", cwd=trk)
        (trk / ".claude" / "settings.json").write_text(json.dumps({"enabledPlugins": {f"{PLUGIN_NAME}@m": True}}))
        (trk / "AGENTS.local.md").write_text("# 팀이 커밋한 파일\n")
        run("git", "add", "-f", "AGENTS.local.md", cwd=trk)
        run("git", "commit", "-qm", "x", cwd=trk)
        PK = Paths(trk.resolve(), home2, models, plug)
        try:
            os.environ["ISSUE_NOTES_MAIN"] = str(trk.resolve())
            os.environ["ISSUE_NOTES_PLUGIN_ROOT"] = str(plug)
            cmd_add_rule(argparse.Namespace(section="절", text="줄"))
            refused_trk = False
        except SystemExit:
            refused_trk = True
        finally:
            os.environ["ISSUE_NOTES_MAIN"] = str(main)
            os.environ["ISSUE_NOTES_PLUGIN_ROOT"] = ""
        check(refused_trk and read_text(PK.local_md) == "# 팀이 커밋한 파일\n" and not write_index(PK, {}),
              "add-rule·인덱스: git 이 관리하는 AGENTS.local.md 는 고치지 않음")
        wt_untr = home2 / ".codex" / "config.toml"
        saved_cfg1 = read_text(wt_untr)
        wt_untr.write_text(saved_cfg1 + f'[projects."{pwt.resolve()}"]\ntrust_level = "untrusted"\n')
        untr_wt = codex_trusts(home2 / ".codex", pm.resolve(), pwt)
        wt_untr.write_text(saved_cfg1)
        check(not untr_wt and codex_trusts(home2 / ".codex", pm.resolve(), pwt),
              "Codex 신뢰: 메인을 믿어도 worktree 를 따로 '안 믿음'으로 두면 그것이 먼저")
        check(is_our_hook({"command": "'/a b/.claude/skills/context-maintainer/scripts/issue_notes.py' hook claude || true"})
              and not is_our_hook({"command": "python3 ~/t/issue_notes.py hook claude"})
              and not is_our_hook({"command": "my-context-maintainer/scripts/issue_notes.py hook claude"}),
              "개인 훅 판별: 개인 사본 경로 + hook claude|codex 모양만(이름만 같은 다른 스크립트는 아님)")
        hc_backups = sorted((PL.backups / "hook-configs").glob("*")) if (PL.backups / "hook-configs").is_dir() else []
        lm_backups = sorted(PL.backups.glob("AGENTS.local.md.*"))
        check(hc_backups and all((f.stat().st_mode & 0o777) == 0o600 for f in hc_backups + lm_backups)
              and (PL.backups.stat().st_mode & 0o777) == 0o700,
              "백업: 개인 설정·지침 백업은 나만 읽게(파일 0600, 폴더 0700)")
        outside = tmp / "밖 실행 기록"
        outside.mkdir()
        lr = tmp / "link runtime repo"
        (lr / ".claude").mkdir(parents=True)
        run("git", "init", "-q", "-b", "main", cwd=lr)
        (lr / ".claude" / "settings.json").write_text(json.dumps({"enabledPlugins": {f"{PLUGIN_NAME}@m": True}}))
        (lr / ".local").symlink_to(outside)
        rl = subprocess.run([sys.executable, str(pscript), "hook", "claude"], cwd="/", capture_output=True, text=True,
                            input=json.dumps({"hook_event_name": "SessionStart", "session_id": "pl", "cwd": str(lr)}),
                            env=dict(penv, CLAUDE_PROJECT_DIR=str(lr)), timeout=120)
        check(rl.returncode == 0 and rl.stdout == "" and not any(outside.iterdir()),
              "실행 기록 폴더가 링크로 저장소 밖을 가리키면 훅은 아무것도 쓰지 않음")
        fp0 = plugin_fingerprint(plug2)
        kp = plug2 / "skills" / "context-maintainer" / "subagents" / "keeper.md"
        kp.write_text(read_text(kp) + "\n바뀜\n", encoding="utf-8")
        check(plugin_fingerprint(plug2) != fp0, "판 구별: 기록 담당 정의 등 플러그인의 어느 파일이 바뀌어도 다른 판")
        fenced = "# 개인\n\n```md\n<!-- issue-notes:index:start 예시 -->\n- 예\n<!-- issue-notes:index:end -->\n```\n"
        check(apply_index(fenced, "BLOCK") == fenced.rstrip("\n") + "\n\n## Active Issues\n\nBLOCK\n"
              and strip_index(fenced) == fenced,
              "인덱스: 코드 블록(```) 안의 표시 예시는 건드리지 않음")
        root = plugin_root_of(Path(__file__).resolve())
        if root is not None:
            hc = json.loads(read_text(root / "hooks" / "hooks.json") or "{}")
            hx = json.loads(read_text(root / "hooks" / "hooks.codex.json") or "{}")
            man = json.loads(read_text(root / ".codex-plugin" / "plugin.json") or "{}")
            check(hc == plugin_hook_file("claude") and hx == plugin_hook_file("codex")
                  and man.get("hooks") == "./hooks/hooks.codex.json" and man.get("skills") == "./skills/",
                  "저장소 플러그인의 훅 파일이 스크립트의 훅 목록과 같다(Claude·Codex)")
        else:
            check(True, "저장소 플러그인 훅 파일 비교: 개인용 사본에서 돌아 건너뜀")

        # 메인 체크아웃 찾기(개인용 사본): worktree 사본에서 돌아도 메인 체크아웃
        wt_script = pwt / SCRIPT_REL
        wt_script.parent.mkdir(parents=True, exist_ok=True)
        odd = pm / "deep" / "a" / "b" / "c" / "d" / "x.py"       # 네 단계 위에 .git 이 없는 곳 → git 에 묻는다
        odd.parent.mkdir(parents=True)
        real_git = globals()["git"]
        globals()["git"] = lambda *a, **k: None     # 빠른 길(.git 직접 읽기)은 git 없이도 맞아야 한다
        try:
            fast = find_main(wt_script) == pm.resolve() and find_main(pm / SCRIPT_REL) == pm.resolve()
        finally:
            globals()["git"] = real_git
        check(fast and find_main(odd) == pm.resolve(),
              "메인 체크아웃 찾기: worktree 사본에서 돌아도 메인 체크아웃(.git 파일 직접 읽기, 안 되면 git)")

        # Terra 자동 추적
        data = json.loads(read_text(models))
        data["models"].append({"slug": "gpt-6.3-terra", "visibility": "list",
                               "supported_reasoning_levels": [{"effort": "high"}]})
        models.write_text(json.dumps(data))
        check(any("Terra" in p.msg for p in lint(P, main)), "lint: 새 Terra 를 알아챔")
        sync_agents(P)
        check('model = "gpt-6.3-terra"' in read_text(P.codex_agent), "sync: 새 Terra 로 자동 교체")
        saved_models = read_text(models)
        models.unlink()
        sync_agents(P)
        check('model = "gpt-6.3-terra"' in read_text(P.codex_agent), "모델 목록이 없으면 마지막 값 유지")
        check(not [p for p in lint(P, main) if p.level != "info" and "Terra" in p.msg], "모델 목록이 없어도 경고는 참고만")
        models.write_text(saved_models)

        # 이슈 노트: worktree·브랜치를 훑는 인덱스
        now = time.time()
        tmpwt = tmp / "tmpwt"
        nested = main / ".claude" / "worktrees" / "w1"
        run("git", "worktree", "add", "-q", str(nested), "-b", "fix/shake")
        os.chdir(nested)
        cmd_new_issue(argparse.Namespace(slug="Shake Close", title="흔들기 창 멈춤", date="2026-11-27",
                                         status="조사 중", summary=None))
        note = nested / NOTES_REL / "2026-11-27-shake-close" / "notes.md"
        check(note.is_file(), "new-issue: 지금 checkout(worktree)에 노트 생성")
        idx = read_text(P.local_md)
        check("흔들기 창 멈춤" in idx and str(note) in idx and "fix/shake" in idx, "인덱스: worktree 노트를 경로·브랜치와 함께")
        check(any((P.note_backups / "2026-11-27-shake-close").glob("*.md")), "커밋 안 된 노트는 백업을 남김")
        run("git", "add", NOTES_REL, cwd=nested)
        run("git", "commit", "-qm", "note", cwd=nested, at=now - 7200)
        for b in ("old/topic", "old/ancestor", "stale/tip"):        # worktree 없는 브랜치에도 같은 노트
            run("git", "branch", b, cwd=nested)
        run("git", "checkout", "-q", "-b", "topic/other", "main", cwd=main)
        for folder, title in (("2026-10-01-old", "옛 이슈"), ("2026-10-02-한글폴더", "한글 폴더 이슈")):
            (main / NOTES_REL / folder).mkdir(parents=True)
            (main / NOTES_REL / folder / "notes.md").write_text(f"# {folder[:10]} {title}\n\n> Status: 관측 대기\n",
                                                                encoding="utf-8")
        run("git", "add", NOTES_REL, cwd=main)
        run("git", "commit", "-qm", "old", cwd=main, at=now - 7000)
        run("git", "checkout", "-q", "main", cwd=main)        # 브랜치에만 남은 노트
        shutil.rmtree(main / NOTES_REL, ignore_errors=True)
        refresh_index(P)
        idx = read_text(P.local_md)
        check("git show topic/other:docs/issues/2026-10-01-old/notes.md" in idx, "인덱스: worktree 없는 브랜치 노트는 git show 로")
        check("한글 폴더 이슈" in idx, "인덱스: 한글 폴더 이름 노트도 읽음(ls-tree -z)")
        check(idx.count("흔들기 창 멈춤") == 1, "인덱스: 같은 노트 여러 사본은 한 줄")
        check(not [p for p in lint(P, main) if "사본" in p.msg], "lint: 내용이 같은 사본은 경고 안 함")

        # 최신 사본: 브랜치 끝의 무관한 새 커밋에 속지 않는다
        note.write_text(read_text(note) + "\n- 고친 내용 V2\n", encoding="utf-8")
        run("git", "commit", "-qam", "v2", cwd=nested, at=now - 3600)
        run("git", "worktree", "add", "-q", str(tmpwt), "stale/tip")
        (tmpwt / "other.txt").write_text("x")
        run("git", "add", "other.txt", cwd=tmpwt)
        run("git", "commit", "-qm", "unrelated", cwd=tmpwt, at=now + 3600)
        run("git", "worktree", "remove", "--force", str(tmpwt))
        best = collect_notes(P)["2026-11-27-shake-close"][0]
        check(best["where"] == "worktree" and "V2" in best["text"], "최신 사본: 노트가 바뀐 때로 고름(브랜치 끝 커밋 시각 아님)")
        check(not [p for p in lint(P, main) if "사본" in p.msg], "lint: 옛 버전 사본(조상)은 경고 안 함")
        run("git", "worktree", "add", "-q", str(tmpwt), "old/topic")
        tn = tmpwt / NOTES_REL / "2026-11-27-shake-close" / "notes.md"
        tn.write_text(read_text(tn) + "\n- 다른 갈래에서 고친 내용\n", encoding="utf-8")
        run("git", "commit", "-qam", "fork", cwd=tmpwt, at=now - 5400)
        run("git", "worktree", "remove", "--force", str(tmpwt))
        msgs = [p.msg for p in lint(P, main) if "따로 고친 사본" in p.msg]
        check(msgs and "old/topic" in msgs[0] and "old/ancestor" not in msgs[0], "lint: 따로 고친 사본만 경고(옛 버전은 뺌)")
        refresh_index(P)
        check("따로 고친 사본 1개" in read_text(P.local_md), "인덱스: 따로 고친 사본 수를 표시")

        note.write_text(read_text(note) + "\n- 새 사실\n", encoding="utf-8")
        on_tool(P, "claude", {"session_id": "s0", "hook_event_name": "PostToolUse", "tool_name": "Edit",
                              "tool_input": {"file_path": str(note)}}, False)
        check("새 사실" not in read_text(P.local_md) and str(note) in read_text(P.local_md),
              "노트 수정 훅: 인덱스 다시 만듦(본문은 안 넣음)")
        cmd_add_rule(argparse.Namespace(section="로컬 함정", text="새 worktree 첫 커밋 전에 X를 한다"))
        lm = read_text(P.local_md)
        check("## 로컬 함정" in lm and "- 새 worktree 첫 커밋 전에 X를 한다" in lm
              and lm.index("## 로컬 함정") < lm.index("## Active Issues"), "add-rule: Active Issues 앞에 새 절")
        seen_hash = local_hash(lm)
        cmd_add_rule(argparse.Namespace(section="로컬 함정", text="다른 세션이 그새 넣은 규칙"))
        draft = tmp / "draft.md"
        draft.write_text("# 개인\n\n- 정리됨\n\n## Active Issues\n\n- 손으로 쓴 줄은 남는다\n")
        try:
            cmd_local_write(argparse.Namespace(draft=str(draft), expect=seen_hash, force=False))
            blocked = False
        except SystemExit:
            blocked = True
        check(blocked and "다른 세션이 그새 넣은 규칙" in read_text(P.local_md), "local-write --expect: 그새 바뀌었으면 안 씀")
        try:
            cmd_local_write(argparse.Namespace(draft=str(draft), expect=None, force=False))
            blocked = False
        except SystemExit:
            blocked = True
        check(blocked and "다른 세션이 그새 넣은 규칙" in read_text(P.local_md), "local-write: --expect 없이는 안 씀(--force 만 예외)")
        cmd_local_write(argparse.Namespace(draft=str(draft), expect=local_hash(read_text(P.local_md)), force=False))
        lm = read_text(P.local_md)
        check("정리됨" in lm and INDEX_START in lm and "흔들기 창 멈춤" in lm and "PERSONAL_MARK" not in lm,
              "local-write: 개인 부분만 바꾸고 인덱스는 다시 넣음")
        check(len(list(P.backups.glob("AGENTS.local.md.*"))) >= 3, "add-rule·local-write: 매번 따로 백업(같은 초에도 안 겹침)")
        good_local = P.local_md.read_bytes()
        P.local_md.write_bytes(good_local + b"\xff")
        check(refresh_index(P) is False and P.local_md.read_bytes().endswith(b"\xff"),
              "인덱스: 못 읽는 개인 지침은 덮어쓰지 않음")
        P.local_md.write_bytes(good_local)
        c0: Dict = {}
        check(branch_notes(P, "refs/heads/nope", "0" * 40, c0) is None and "refs/heads/nope" not in c0.get("refs", {}),
              "브랜치 노트: git 조회 실패는 캐시하지 않음")

        (main / NOTES_REL / "2026-11-20-main-only").mkdir(parents=True)
        (main / NOTES_REL / "2026-11-20-main-only" / "notes.md").write_text(
            "# 2026-11-20 메인에만 있는 노트\n\n> Status: 조사 중\n", encoding="utf-8")
        refresh_index(P)
        check("메인에만 있는 노트" in read_text(P.local_md), "인덱스: 메인 체크아웃의 커밋 안 된 노트도 보임")
        os.chdir(nested)
        cmd_adopt_note(argparse.Namespace(target="main-only"))
        adopted = nested / NOTES_REL / "2026-11-20-main-only" / "notes.md"
        check(adopted.is_file() and not (main / NOTES_REL / "2026-11-20-main-only").exists()
              and any(P.adopted.glob("2026-11-20-main-only-*.md")), "adopt-note: 커밋 안 된 원래 사본은 백업 폴더로 옮김")
        check(str(adopted) in read_text(P.local_md), "adopt-note: 인덱스가 새 위치를 가리킴")
        race = main / NOTES_REL / "2026-11-21-race" / "notes.md"
        race.parent.mkdir(parents=True)
        race.write_text("# 2026-11-21 경쟁\n\n> Status: 조사 중\n- A\n", encoding="utf-8")
        stale = collect_notes(P)["2026-11-21-race"]
        race.write_text(read_text(race) + "- 그새 다른 세션이 쓴 B\n", encoding="utf-8")
        real_find = globals()["find_copies"]
        globals()["find_copies"] = lambda _P, _t: ("2026-11-21-race", stale)
        try:
            cmd_adopt_note(argparse.Namespace(target="race"))
        finally:
            globals()["find_copies"] = real_find
        check(race.is_file() and "그새 다른 세션이 쓴 B" in read_text(race), "adopt-note: 읽은 뒤 바뀐 원래 사본은 옮기지 않음")
        bad = nested / NOTES_REL / "2026-11-22-bad" / "notes.md"
        bad.parent.mkdir(parents=True)
        bad.write_bytes(b"# 2026-11-22 bad\n\n> Status: x\n\xff\xfe\n")
        try:
            cmd_close_issue(argparse.Namespace(target="bad", evidence="t"))
            stopped = False
        except SystemExit:
            stopped = True
        check(stopped and bad.read_bytes().endswith(b"\xff\xfe\n"), "close-issue: 못 읽는 노트는 덮어쓰지 않음")
        check(any("못 읽는다" in p.msg for p in lint(P, main)), "lint: 못 읽는 노트는 오류")
        shutil.rmtree(bad.parent)
        cmd_close_issue(argparse.Namespace(target="main-only", evidence="selftest"))
        check("완료" in parse_note(read_text(adopted))[1] and "메인에만 있는 노트" not in read_text(P.local_md),
              "close-issue: Status 완료, 인덱스에서 빠짐")
        cmd_close_issue(argparse.Namespace(target="shake-close", evidence="selftest"))
        check("완료" in parse_note(read_text(note))[1] and "다른 사본에서는 열려 있음" in read_text(P.local_md),
              "close-issue: 따로 열린 사본이 남았으면 목록에 경고로 남김")

        w3 = main / ".claude" / "worktrees" / "w3"
        run("git", "worktree", "add", "-q", str(w3), "-b", "w3")
        outside = tmp / "outside"
        outside.mkdir()
        (w3 / "docs").mkdir(exist_ok=True)
        (w3 / NOTES_REL).symlink_to(outside)
        os.chdir(w3)
        try:
            cmd_new_issue(argparse.Namespace(slug="x", title="x", date="2026-11-23", status="조사 중", summary=None))
            stopped = False
        except SystemExit:
            stopped = True
        os.chdir(nested)
        check(stopped and not any(outside.iterdir()), "new-issue: 링크로 밖을 가리키는 노트 폴더에는 안 씀")
        check(any("링크다" in p.msg for p in lint(P, main)), "lint: 링크된 노트 폴더 경고")
        run("git", "worktree", "remove", "--force", str(w3))
        w4 = main / ".claude" / "worktrees" / "w4"
        run("git", "worktree", "add", "-q", str(w4), "-b", "w4")
        (w4 / NOTES_REL / "2026-11-24-lost").mkdir(parents=True)
        (w4 / NOTES_REL / "2026-11-24-lost" / "notes.md").write_text(
            "# 2026-11-24 사라질 노트\n\n> Status: 조사 중\n", encoding="utf-8")
        refresh_index(P)
        run("git", "worktree", "remove", "--force", str(w4))
        check(any("백업만 남았다" in p.msg and "2026-11-24-lost" in p.msg for p in lint(P, main)),
              "lint: worktree 와 같이 사라진 커밋 안 된 노트는 백업 위치를 알림")
        caps = [main / NOTES_REL / f"2026-09-{i + 1:02d}-cap{i}" for i in range(INDEX_MAX_ROWS + 2)]
        for i, d in enumerate(caps):
            d.mkdir(parents=True)
            (d / "notes.md").write_text(f"# {d.name[:10]} 상한 {i}\n\n> Status: 조사 중\n", encoding="utf-8")
        refresh_index(P)
        block = INDEX_BLOCK_RE.search(read_text(P.local_md)).group(0)  # type: ignore[union-attr]
        check(block.count("\n- ") == INDEX_MAX_ROWS + 1 and "외 " in block, "인덱스: 최대 줄 수 + '외 N건'")
        for d in caps:
            shutil.rmtree(d)
            shutil.rmtree(P.note_backups / d.name, ignore_errors=True)
        refresh_index(P)

        # 2차 리뷰: adopt-note 뒤 이어 쓰기, cherry-pick, 폴더만 지운 worktree, 한글(NFD), UTF-8 아닌 노트, 잠금 겹침
        run("git", "worktree", "add", "-q", str(tmpwt), "-b", "adopt/src", "main")
        (tmpwt / NOTES_REL / "2026-11-26-adopt").mkdir(parents=True)
        (tmpwt / NOTES_REL / "2026-11-26-adopt" / "notes.md").write_text(
            "# 2026-11-26 옮길 이슈\n\n> Status: 조사 중\n", encoding="utf-8")
        run("git", "add", NOTES_REL, cwd=tmpwt)
        run("git", "commit", "-qm", "adopt src", cwd=tmpwt, at=now - 4000)
        run("git", "worktree", "remove", "--force", str(tmpwt))
        an = nested / NOTES_REL / "2026-11-26-adopt" / "notes.md"
        an.parent.mkdir(parents=True)
        an.write_text("# 2026-11-26 옮길 이슈\n\n> Status: 여기 있던 옛 사본\n", encoding="utf-8")
        os.utime(an, (now - 9000, now - 9000))
        cmd_adopt_note(argparse.Namespace(target="adopt"))
        check("조사 중" in read_text(an) and any(P.adopted.glob("2026-11-26-adopt-before-adopt-*.md"))
              and not list(an.parent.glob("notes.before-adopt-*")), "adopt-note: 덮기 전 사본은 팀 저장소 폴더 밖에 남김")
        an.write_text(read_text(an) + "\n- 이어서 쓴 줄\n", encoding="utf-8")
        check(not [p for p in lint(P, main) if "2026-11-26-adopt" in p.msg and "사본" in p.msg],
              "adopt-note 뒤 이어 쓰면 거짓 '따로 고친 사본' 경고 없음")
        cmd_close_issue(argparse.Namespace(target="adopt", evidence="t"))
        check("옮길 이슈" not in read_text(P.local_md), "adopt-note 한 이슈를 닫으면 목록에서 빠짐")
        run("git", "worktree", "add", "-q", str(tmpwt), "-b", "cp/fix", "main")
        cpn = tmpwt / NOTES_REL / "2026-11-25-cp" / "notes.md"
        cpn.parent.mkdir(parents=True)
        cpn.write_text("# 2026-11-25 체리픽 이슈\n\n> Status: 수정 중\n", encoding="utf-8")
        run("git", "add", NOTES_REL, cwd=tmpwt)
        run("git", "commit", "-qm", "cp note", cwd=tmpwt, at=now - 6000)
        fix_sha = (git(["rev-parse", "HEAD"], tmpwt) or "").strip()
        cpn.write_text("# 2026-11-25 체리픽 이슈\n\n> Status: 완료 (2026-11-26, 끝)\n", encoding="utf-8")
        run("git", "commit", "-qam", "cp close", cwd=tmpwt, at=now - 5000)
        run("git", "checkout", "-q", "-b", "cp/release", "main", cwd=tmpwt)
        subprocess.run(["git", "cherry-pick", fix_sha], cwd=str(tmpwt), check=True, capture_output=True,
                       env=dict(env, GIT_COMMITTER_DATE=f"@{int(now + 1000)} +0000"))
        run("git", "worktree", "remove", "--force", str(tmpwt))
        refresh_index(P)
        check("체리픽 이슈" not in read_text(P.local_md), "cherry-pick 으로 시각만 새로워진 옛 사본이 닫은 이슈를 되살리지 않음")
        for b, body, at in (("at/a", "가 갈래", now - 3000), ("at/b", "나 갈래", now - 2000)):
            run("git", "worktree", "add", "-q", str(tmpwt), "-b", b, "main")
            (tmpwt / NOTES_REL / "2026-11-21-at").mkdir(parents=True)
            (tmpwt / NOTES_REL / "2026-11-21-at" / "notes.md").write_text(
                f"# 2026-11-21 작성 시각\n\n> Status: 조사 중\n- {body}\n", encoding="utf-8")
            run("git", "add", NOTES_REL, cwd=tmpwt)
            run("git", "commit", "-qm", b, cwd=tmpwt, at=at)
            if b == "at/a":                 # amend 는 커밋 시각만 '지금'으로 바꾼다(작성 시각은 그대로)
                subprocess.run(["git", "commit", "-q", "--amend", "--no-edit"], cwd=str(tmpwt), check=True,
                               capture_output=True, env=dict(env, GIT_COMMITTER_DATE=f"@{int(now + 5000)} +0000"))
            run("git", "worktree", "remove", "--force", str(tmpwt))
        check("나 갈래" in collect_notes(P)["2026-11-21-at"][0]["text"], "최신 사본: 작성 시각(author)으로 고름(amend 에 안 속음)")
        for b in ("at/a", "at/b"):
            run("git", "branch", "-D", b)
        w5 = main / ".claude" / "worktrees" / "w5"
        run("git", "worktree", "add", "-q", str(w5), "-b", "w5")
        (w5 / NOTES_REL / "2026-11-24-prune").mkdir(parents=True)
        (w5 / NOTES_REL / "2026-11-24-prune" / "notes.md").write_text(
            "# 2026-11-24 지운 폴더 노트\n\n> Status: 조사 중\n", encoding="utf-8")
        run("git", "add", NOTES_REL, cwd=w5)
        run("git", "commit", "-qm", "prune note", cwd=w5)
        shutil.rmtree(w5)
        refresh_index(P)
        check("지운 폴더 노트" in read_text(P.local_md), "폴더만 지운(prunable) worktree 의 노트도 브랜치에서 읽음")
        run("git", "worktree", "prune")
        nfd_dir = nested / NOTES_REL / unicodedata.normalize("NFD", "2026-11-23-한글")
        nfd_dir.mkdir(parents=True)
        (nfd_dir / "notes.md").write_text("# 2026-11-23 분해형 한글\n\n> Status: 조사 중\n", encoding="utf-8")
        refresh_index(P)
        check(any((P.note_backups / nfc("2026-11-23-한글")).glob("*.md")), "한글(NFD) 폴더의 커밋 안 된 노트도 백업")
        shutil.rmtree(nfd_dir)
        shutil.rmtree(P.note_backups / nfc("2026-11-23-한글"), ignore_errors=True)
        run("git", "worktree", "add", "-q", str(tmpwt), "-b", "bad/enc", "main")
        (tmpwt / NOTES_REL / "2026-11-22-enc").mkdir(parents=True)
        (tmpwt / NOTES_REL / "2026-11-22-enc" / "notes.md").write_bytes(
            "# 2026-11-22 인코딩\n\n> Status: 조사 중\n".encode("cp949"))
        run("git", "add", NOTES_REL, cwd=tmpwt)
        run("git", "commit", "-qm", "enc", cwd=tmpwt)
        run("git", "worktree", "remove", "--force", str(tmpwt))
        enc = collect_notes(P)["2026-11-22-enc"][0]
        check(enc["unreadable"] and enc["status"] == "읽기 실패", "UTF-8 아닌 브랜치 노트는 '읽기 실패'(깨진 글자로 안 읽음)")
        try:
            cmd_adopt_note(argparse.Namespace(target="enc"))
            stopped = False
        except SystemExit:
            stopped = True
        check(stopped and not (nested / NOTES_REL / "2026-11-22-enc").exists(), "adopt-note: 못 읽는 사본은 옮기지 않음")
        run("git", "branch", "-D", "bad/enc")
        with open(P.lock, "a+") as lf:
            fcntl.flock(lf, fcntl.LOCK_EX)
            t0 = time.time()
            got = refresh_index(P, wait=0)
            check(got is False and time.time() - t0 < 1 and P.refresh_pending.exists(),
                  "인덱스: 다른 쪽이 만드는 중이면 기다리지 않고 '한 번 더' 표시만 남김")
        refresh_index(P)
        check(not P.refresh_pending.exists(), "인덱스: 잠금을 잡은 쪽이 '한 번 더' 표시를 처리함")
        P.refresh_pending.touch()
        cmd_add_rule(argparse.Namespace(section="로컬 함정", text="잠금 뒤 한 번 더 만들기 확인"))
        check(not P.refresh_pending.exists(), "인덱스: 잠금을 잡은 다른 명령도 '한 번 더' 표시를 처리함")

        # 3차 리뷰: adopt-note 는 따로 고친 사본을 숨기지 않는다
        for b, body, at in (("r1/a", "가져올 내용", now - 3000), ("r1/c", "여기만 있는 발견", now - 3500)):
            run("git", "worktree", "add", "-q", str(tmpwt), "-b", b, "main")
            (tmpwt / NOTES_REL / "2026-11-20-r1").mkdir(parents=True)
            (tmpwt / NOTES_REL / "2026-11-20-r1" / "notes.md").write_text(
                f"# 2026-11-20 갈라진 이슈\n\n> Status: 조사 중\n- {body}\n", encoding="utf-8")
            run("git", "add", NOTES_REL, cwd=tmpwt)
            run("git", "commit", "-qm", b, cwd=tmpwt, at=at)
            run("git", "worktree", "remove", "--force", str(tmpwt))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_adopt_note(argparse.Namespace(target="r1"))
        r1 = nested / NOTES_REL / "2026-11-20-r1" / "notes.md"
        r1.write_text(read_text(r1) + "\n- 이어서 쓴 줄\n", encoding="utf-8")
        msgs = [p.msg for p in lint(P, main) if "2026-11-20-r1" in p.msg and "따로 고친 사본" in p.msg]
        check("따로 고친 사본" in buf.getvalue() and "r1/c" in buf.getvalue() and msgs and "r1/c" in msgs[0]
              and "r1/a" not in msgs[0], "adopt-note: 따로 고친 사본은 숨기지 않고 알림(가져온 사본만 옛 버전)")
        cmd_close_issue(argparse.Namespace(target="r1", evidence="t"))
        for b in ("r1/a", "r1/c"):
            run("git", "branch", "-D", b)
        os.chdir(old_cwd)

        # Claude 턴 흐름
        def ev(name: str, **kw: object) -> Dict:
            return dict({"session_id": "s1"}, hook_event_name=name, **kw)

        def bash(n: int, **kw: object) -> None:
            for _ in range(n):
                on_tool(P, "claude", ev("PostToolUse", tool_name="Bash", tool_input={"command": "ls"}, **kw), False)

        def checkpoint(kind: str, *summary: str) -> None:
            """메인 에이전트가 문서대로 checkpoint 명령을 돌린 것: 명령이 기록을 남기고, 도구 훅이 턴을 닫는다."""
            cmd_checkpoint(argparse.Namespace(kind=kind, summary=list(summary)))
            words = " ".join(shlex.quote(w) for w in summary)
            on_tool(P, "claude", ev("PostToolUse", tool_name="Bash", tool_input={
                "command": f"T={shlex.quote(P.tool())}; $T checkpoint {kind} {words}"}), False)

        def stops(**kw: object) -> bool:
            return on_stop(P, "claude", ev("Stop", **kw)) is not None
        on_prompt(P, "claude", ev("UserPromptSubmit"))
        bash(5)
        out = on_stop(P, "claude", ev("Stop", last_assistant_message="끝"))
        reason = (out or {}).get("hookSpecificOutput", {}).get("additionalContext", "")
        expected_reason = f"[이슈 노트 점검] `{P.skill_dir / 'SKILL.md'}`의 ‘턴 끝 맥락 점검’ 절차를 따르세요."
        check(reason == expected_reason, "claude: 작업한 턴 → 스킬을 가리키는 한 줄로 되돌림")
        check(not stops(stop_hook_active=True), "claude: 한 번 물은 뒤에는 또 막지 않음(무한 반복 없음)")
        on_prompt(P, "claude", ev("UserPromptSubmit"))
        check(stops(), "claude: 점검을 미룬 작업은 다음 턴에 다시 물음")
        checkpoint("none")
        check(not stops(), "claude: checkpoint none 명령으로 닫힘")
        on_prompt(P, "claude", ev("UserPromptSubmit"))
        bash(2)
        check(not stops(), "claude: 가벼운 턴은 통과")
        on_prompt(P, "claude", ev("UserPromptSubmit"))
        bash(5)
        on_tool(P, "claude", ev("PostToolUse", tool_name="Agent",
                                tool_input={"subagent_type": CLAUDE_KEEPER, "prompt": "브리프"}), False)
        check(not stops(), "claude: 기록 담당에게 맡긴 턴은 통과")
        bash(9, agent_type=CLAUDE_KEEPER, agent_id="k1")
        check(not stops(), "claude: 기록 담당 자신의 도구는 세지 않음")
        on_prompt(P, "claude", ev("UserPromptSubmit"))
        on_tool(P, "claude", ev("PostToolUse", tool_name="Edit", tool_input={"file_path": str(note)}), False)
        check(not stops(), "claude: 노트를 직접 고친 턴은 통과")
        on_prompt(P, "claude", ev("UserPromptSubmit"))
        on_tool(P, "claude", ev("PostToolUse", tool_name="Edit", tool_input={"file_path": str(main / "x.cs")}), False)
        check(stops(), "claude: 코드 수정 1회도 작업한 턴")
        on_prompt(P, "claude", ev("UserPromptSubmit"))
        bash(5)
        check(stops(last_assistant_message="답\n<!-- issue-notes: none -->"), "claude: 답 끝의 HTML 표시는 점검 신호가 아님")
        on_tool(P, "claude", ev("PostToolUse", tool_name="Bash", tool_input={"command": f"{P.tool()} checkpoint none"}), False)
        stops()                             # 점검 신호로 턴을 닫는다
        on_prompt(P, "claude", ev("UserPromptSubmit"))
        for _ in range(6):
            on_tool(P, "claude", ev("PostToolUse", tool_name="mcp__ccd_turn__update_plan"), False)
        bash(1)
        check(not stops(), "claude: 진행 표시 도구는 세지 않음")
        bash(4)
        check(stops(), "claude: 닫힌 턴 뒤 새 작업은 새로 셈")
        on_prompt(P, "claude", ev("UserPromptSubmit"))
        for _ in range(3):
            on_tool(P, "claude", ev("PostToolUseFailure", tool_name="Bash", tool_input={}), True)
        bash(1)
        out = on_stop(P, "claude", ev("Stop"))
        ctx = (out or {}).get("hookSpecificOutput", {}).get("additionalContext", "")
        with session_state(P, "claude", ev("Stop")["session_id"]) as st:
            check(ctx == expected_reason and st["turn"]["fails"] == 3 and st["turn"]["carried"] > 0,
                  "claude: 실패와 이어진 작업을 집계하고 한 줄로 안내")
        checkpoint("none")
        check(not stops(), "claude: (정리) 닫힘")
        on_prompt(P, "claude", ev("UserPromptSubmit"))
        bash(3)
        on_prompt(P, "claude", ev("UserPromptSubmit"))       # 턴 도중 백그라운드 알림
        bash(2)
        check(stops(), "claude: 턴 도중 알림이 와도 센 것을 지우지 않음")
        checkpoint("none")
        check(not stops(), "claude: (정리) 닫힘")
        on_prompt(P, "claude", ev("UserPromptSubmit"))
        bash(5)
        on_prompt(P, "claude", ev("UserPromptSubmit"))       # 사용자 중단: Stop 없이 다음 입력
        check(stops(), "claude: 중단된 턴의 작업도 다음 Stop 에서 점검")
        checkpoint("candidate", "읽기 전용이라 못 남긴 교훈 X")
        check(not stops() and "못 남긴 교훈 X" in read_text(P.checkpoints), "claude: candidate 는 닫고 기록에 남김")
        on_prompt(P, "claude", ev("UserPromptSubmit"))
        on_tool(P, "claude", ev("PostToolUseFailure", tool_name="Edit", tool_input={"file_path": str(note)}), True)
        for _ in range(4):
            on_tool(P, "claude", ev("PostToolUse", tool_name="Read",
                                    tool_input={"file_path": str(P.claude_agent)}), False)
        check(stops(), "claude: 실패한 노트 편집·기록 담당 파일 읽기는 점검으로 안 침")
        checkpoint("none")
        check(not stops(), "claude: (정리) 닫힘")
        on_prompt(P, "claude", ev("UserPromptSubmit"))
        bash(4)
        on_tool(P, "claude", ev("PostToolUse", tool_name="Bash", agent_id="a1", agent_type="general-purpose",
                                tool_input={"command": "/x/issue_notes.py checkpoint none"}), False)
        check(stops(), "claude: 하위 에이전트의 checkpoint 는 메인 점검을 대신 안 함")
        on_tool(P, "claude", ev("PostToolUse", tool_name="Bash",
                                tool_input={"command": "'/x/issue_notes.py' checkpoint none"}), False)
        check(not stops(), "claude: 도구 훅도 checkpoint 명령을 알아봄")

        # Codex 턴 흐름
        def cev(name: str, **kw: object) -> Dict:
            return dict({"session_id": "c1"}, hook_event_name=name, **kw)
        on_prompt(P, "codex", cev("UserPromptSubmit", turn_id="u1"))
        for _ in range(4):
            on_tool(P, "codex", cev("PostToolUse", turn_id="u1", tool_name="Bash", tool_input={"command": "rg x"}), False)
        out = on_stop(P, "codex", cev("Stop", turn_id="u1", last_assistant_message="done"))
        check(out and out.get("decision") == "block" and out.get("reason") == expected_reason,
              "codex: 점검 신호 없음 → 스킬을 가리키는 한 줄로 되돌림")
        check(on_stop(P, "codex", cev("Stop", turn_id="u1", stop_hook_active=True)) is None, "codex: 한 번 물은 뒤에는 막지 않음")
        on_prompt(P, "codex", cev("UserPromptSubmit", turn_id="u3"))
        on_tool(P, "codex", cev("PostToolUse", turn_id="u3", tool_name="apply_patch",
                                tool_input={"command": f"*** Begin Patch\n*** Update File: {note}\n@@\n+x\n"}), False)
        check(on_stop(P, "codex", cev("Stop", turn_id="u3")) is None, "codex: 노트 패치는 통과")
        on_prompt(P, "codex", cev("UserPromptSubmit", turn_id="u4"))
        for _ in range(5):
            on_tool(P, "codex", cev("PostToolUse", turn_id="u4", tool_name="Bash", tool_input={}), False)
        on_tool(P, "codex", cev("PostToolUse", turn_id="u4", tool_name="spawn_agent",
                                tool_input={"agent": CODEX_KEEPER, "message": "brief"}), False)
        check(on_stop(P, "codex", cev("Stop", turn_id="u4")) is None, "codex: Terra 기록 담당에게 맡기면 통과")
        on_prompt(P, "codex", cev("UserPromptSubmit", turn_id="u5"))
        for _ in range(4):
            on_tool(P, "codex", cev("PostToolUse", turn_id="u5", tool_name="Bash", tool_input={"command": "ls"}), False)
        on_tool(P, "codex", cev("PostToolUse", turn_id="u5", tool_name="Bash",
                                tool_input={"command": ["bash", "-lc", "/x/issue_notes.py checkpoint none"]}), False)
        check(on_stop(P, "codex", cev("Stop", turn_id="u5")) is None, "codex: checkpoint 명령(도구 훅)으로 닫힘")
        on_prompt(P, "codex", cev("UserPromptSubmit", turn_id="u6"))
        on_tool(P, "codex", cev("PostToolUse", turn_id="u5", tool_name="Bash", tool_input={"command": "ls"}), False)
        st = json.loads(read_text(state_path(P, "codex", "c1")))["turn"]
        check(st["id"] == "u6" and st["tools"] == 1, "codex: 늦게 온 이전 턴 이벤트가 새 턴 기록을 바꾸지 않음")

        # 2차 리뷰: 신호를 넘기지 않음, 하위 에이전트·자식 프로세스, 옛 표시 인용, Codex 다른 turn_id·연속 프롬프트
        def close_claude() -> None:
            checkpoint("none")
            on_stop(P, "claude", ev("Stop"))
        close_claude()
        on_prompt(P, "claude", ev("UserPromptSubmit"))
        bash(3)
        on_tool(P, "claude", ev("PostToolUse", tool_name="Agent",
                                tool_input={"subagent_type": CLAUDE_KEEPER, "prompt": "브리프"}), False)
        on_prompt(P, "claude", ev("UserPromptSubmit"))       # Esc 로 끊고 새 요청
        bash(25)
        for _ in range(3):
            on_tool(P, "claude", ev("PostToolUse", tool_name="Edit", tool_input={"file_path": str(main / "y.cs")}), False)
        check(stops(), "신호는 다음 턴으로 넘어가지 않음(중단 뒤 새 작업도 점검)")
        close_claude()
        on_prompt(P, "claude", ev("UserPromptSubmit"))
        check(not stops(), "(정리) 빈 턴은 통과")
        for _ in range(30):
            on_tool(P, "claude", ev("PostToolUse", tool_name="Read", agent_id="bg1", agent_type="Explore",
                                    tool_input={"file_path": str(note)}), False)
        on_prompt(P, "claude", ev("UserPromptSubmit"))
        check(not stops(), "닫힌 메인 턴 뒤의 하위 에이전트 호출은 다음 가벼운 턴에 붙지 않음")
        on_prompt(P, "claude", ev("UserPromptSubmit"))
        bash(12)
        on_tool(P, "claude", ev("PostToolUse", tool_name="Edit", agent_id="bg2", agent_type="general-purpose",
                                tool_input={"file_path": str(note)}), False)
        check(stops(), "하위 에이전트의 노트 수정은 메인 턴의 점검을 대신 안 함")
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s1"
        try:
            cmd_checkpoint(argparse.Namespace(kind="none", summary=[]))   # 같은 세션 ID 를 물려받은 자식 프로세스
        finally:
            os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
        on_prompt(P, "claude", ev("UserPromptSubmit"))
        check(stops(), "checkpoint 명령만으로는(메인 도구 훅 없이) 메인 턴이 닫히지 않음")
        close_claude()
        on_prompt(P, "claude", ev("UserPromptSubmit"))
        bash(5)
        check(stops(last_assistant_message="인용하면 <!-- issue-notes: none --> 이렇다. 끝"), "본문 속 HTML 표시는 신호 아님")
        close_claude()
        on_prompt(P, "claude", ev("UserPromptSubmit"))
        bash(5)
        check(stops(last_assistant_message="목록\n<!-- issue-notes:index:end -->"), "옛 표시: 인덱스 표시는 신호 아님")
        close_claude()
        on_prompt(P, "claude", ev("UserPromptSubmit", session_id="s9", cwd=str(main)))
        for _ in range(5):
            on_tool(P, "claude", ev("PostToolUse", session_id="s9", tool_name="Bash", tool_input={"command": "ls"}), False)
        on_session_end(P, "claude", ev("SessionEnd", session_id="s9", reason="other"))
        check("점검 없이 끝난 세션" in read_text(P.checkpoints), "SessionEnd: 점검 안 된 작업 턴을 기록")
        on_prompt(P, "codex", cev("UserPromptSubmit", turn_id="v1"))
        on_tool(P, "codex", cev("PostToolUse", turn_id="sub-9", tool_name="apply_patch",
                                tool_input={"command": f"*** Begin Patch\n*** Update File: {note}\n"}), False)
        for _ in range(4):
            on_tool(P, "codex", cev("PostToolUse", turn_id="v1", tool_name="Bash", tool_input={"command": "ls"}), False)
        out = on_stop(P, "codex", cev("Stop", turn_id="v1"))
        check(out and out.get("decision") == "block", "codex: 다른 turn_id(하위 에이전트)의 노트 수정은 신호가 아님")
        blocks = 0
        for i in range(5):
            on_prompt(P, "codex", cev("UserPromptSubmit", turn_id="v1" if i % 2 == 0 else f"v1-{i}"))  # 되돌림 연속 프롬프트
            if on_stop(P, "codex", cev("Stop", turn_id="v1", stop_hook_active=True)) is not None:
                blocks += 1
        check(blocks == 0, "codex: 되돌림 뒤 연속 프롬프트에서 끝없이 막지 않음")
        on_tool(P, "codex", cev("PostToolUse", turn_id="v1", tool_name="Bash",
                                tool_input={"command": ["bash", "-lc", "T=/x/issue_notes.py; $T checkpoint none"]}), False)
        check(on_stop(P, "codex", cev("Stop", turn_id="v1")) is None, "codex: 문서대로 쓴 `$T checkpoint none` 을 알아봄")

        # 3차 리뷰: 메인이 닫힌 뒤의 하위 에이전트 작업, Codex 기록 담당의 읽기, 입력 훅 없이 바뀐 turn_id, 다시 묻는 고리
        close_claude()
        on_prompt(P, "claude", ev("UserPromptSubmit"))
        check(not stops(), "(정리) 빈 턴은 통과")
        for _ in range(10):
            on_tool(P, "claude", ev("PostToolUse", tool_name="Read", agent_id="bg3", agent_type="general-purpose",
                                    tool_input={"file_path": str(main / "z.cs")}), False)
        for _ in range(2):
            on_tool(P, "claude", ev("PostToolUse", tool_name="Edit", agent_id="bg3", agent_type="general-purpose",
                                    tool_input={"file_path": str(main / "z.cs")}), False)
        on_prompt(P, "claude", ev("UserPromptSubmit"))       # 하위 에이전트 보고 알림
        out = on_stop(P, "claude", ev("Stop"))
        ctx = (out or {}).get("hookSpecificOutput", {}).get("additionalContext", "")
        with session_state(P, "claude", ev("Stop")["session_id"]) as st:
            check(ctx == expected_reason and st["turn"]["edits"] == 2 and not st["bg"],
                  "메인이 닫힌 뒤 하위 에이전트가 고친 파일은 다음 턴에 한 번 점검")
        close_claude()
        on_prompt(P, "codex", cev("UserPromptSubmit", turn_id="w1"))
        on_tool(P, "codex", cev("PostToolUse", turn_id="w1", tool_name="spawn_agent",
                                tool_input={"agent": CODEX_KEEPER, "message": "brief"}), False)
        for _ in range(4):
            on_tool(P, "codex", cev("PostToolUse", turn_id="w1", tool_name="Bash", tool_input={"command": "ls"}), False)
        check(on_stop(P, "codex", cev("Stop", turn_id="w1")) is None, "(정리) codex 위임 턴은 통과")
        for _ in range(8):
            on_tool(P, "codex", cev("PostToolUse", turn_id="kp1", tool_name="Bash", tool_input={"command": "cat x"}), False)
        on_tool(P, "codex", cev("PostToolUse", turn_id="kp1", tool_name="apply_patch",
                                tool_input={"command": f"*** Begin Patch\n*** Update File: {note}\n"}), False)
        on_prompt(P, "codex", cev("UserPromptSubmit", turn_id="w2"))
        check(on_stop(P, "codex", cev("Stop", turn_id="w2")) is None,
              "codex: 메인이 끝난 뒤 기록 담당의 읽기·노트 기록은 다음 턴에 안 붙음")
        n0 = read_text(P.checkpoints).count("점검 없이 끝난")
        on_session_end(P, "codex", cev("SessionEnd"))
        check(read_text(P.checkpoints).count("점검 없이 끝난") == n0, "codex: 기록 담당의 읽기로 거짓 '점검 없이 끝남'을 안 남김")
        on_prompt(P, "codex", cev("UserPromptSubmit", turn_id="y1"))
        for _ in range(4):
            on_tool(P, "codex", cev("PostToolUse", turn_id="y2", tool_name="Bash", tool_input={"command": "ls"}), False)
        on_tool(P, "codex", cev("PostToolUse", turn_id="y2", tool_name="Bash",
                                tool_input={"command": "T=/x/issue_notes.py; $T checkpoint none"}), False)
        check(on_stop(P, "codex", cev("Stop", turn_id="y2")) is None, "codex: 입력 훅 없이 바뀐 turn_id 의 checkpoint 도 알아봄")
        on_prompt(P, "codex", cev("UserPromptSubmit", turn_id="z1"))
        for _ in range(5):
            on_tool(P, "codex", cev("PostToolUse", turn_id="z1", tool_name="Bash", tool_input={"command": "ls"}), False)
        first = on_stop(P, "codex", cev("Stop", turn_id="z1"))
        blocks = 0
        for i in range(4):
            on_prompt(P, "codex", cev("UserPromptSubmit", turn_id=f"z1-{i}"))   # stop_hook_active 없는 연속 프롬프트
            if on_stop(P, "codex", cev("Stop", turn_id=f"z1-{i}")) is not None:
                blocks += 1
        check(first is not None and blocks == 0, "codex: 새 작업 없이는 다시 묻지 않음(stop_hook_active 가 없어도 고리가 끊김)")
        on_tool(P, "codex", cev("PostToolUse", turn_id="z1-3", tool_name="Bash",
                                tool_input={"command": "T=/x/issue_notes.py; $T checkpoint none"}), False)
        check(on_stop(P, "codex", cev("Stop", turn_id="z1-3")) is None, "(정리) codex 닫힘")

        # 4차 리뷰: 다른 Stop 훅 때문에 같은 turn_id 로 이어진 작업, 되돌림 상한
        on_prompt(P, "codex", cev("UserPromptSubmit", turn_id="n1"))
        for _ in range(2):
            on_tool(P, "codex", cev("PostToolUse", turn_id="n1", tool_name="Bash", tool_input={"command": "ls"}), False)
        check(on_stop(P, "codex", cev("Stop", turn_id="n1")) is None, "(정리) codex 가벼운 턴 닫힘")
        for _ in range(20):
            on_tool(P, "codex", cev("PostToolUse", turn_id="n1", tool_name="Bash", tool_input={"command": "ls"}), False)
        on_tool(P, "codex", cev("PostToolUse", turn_id="n1", tool_name="apply_patch",
                                tool_input={"command": f"*** Begin Patch\n*** Update File: {main / 'q.cs'}\n"}), False)
        out = on_stop(P, "codex", cev("Stop", turn_id="n1"))
        check(out and out.get("decision") == "block", "codex: 다른 Stop 훅 때문에 같은 턴이 이어지면 그 작업도 점검")
        blocks = 0
        for i in range(6):
            on_prompt(P, "codex", cev("UserPromptSubmit", turn_id=f"n1-{i}"))   # 새 turn_id, stop_hook_active 없음
            on_tool(P, "codex", cev("PostToolUse", turn_id=f"n1-{i}", tool_name="Bash", tool_input={"command": "ls"}), False)
            if on_stop(P, "codex", cev("Stop", turn_id=f"n1-{i}")) is not None:
                blocks += 1
        check(blocks <= CODEX_MAX_ASKS - 1, "codex: 한 작업 묶음에 최대 세 번만 물음(매번 도구를 써도 고리가 끊김)")
        on_tool(P, "codex", cev("PostToolUse", turn_id="n1-5", tool_name="Bash",
                                tool_input={"command": "T=/x/issue_notes.py; $T checkpoint none"}), False)
        check(on_stop(P, "codex", cev("Stop", turn_id="n1-5")) is None, "(정리) codex 닫힘")

        # 점검 신호 판정
        check(strip_comments("a <!-- x --> b `<!-- k -->` c") == "a b `<!-- k -->` c", "주석 제거: 인라인 코드 속 예시는 남김")
        check(tool_signal(P, "Bash", {"command": "python3 x/issue_notes.py add-rule a b"}) == "updated",
              "Bash add-rule 은 기록으로 침")
        check(tool_signal(P, "Read", {"file_path": f"/x/.claude/agents/{CLAUDE_KEEPER}.md"}) == "",
              "기록 담당 파일 읽기는 신호 아님")
        check(tool_signal(P, "Agent", {"subagent_type": "general-purpose", "prompt": f"{CLAUDE_KEEPER} 얘기"}) == "",
              "다른 에이전트 프롬프트에 이름만 들어 있으면 신호 아님")
        check(tool_signal(P, "apply_patch", "*** Begin Patch\n*** Update File: docs/issues/2026-01-01-a/notes.md\n",
                          str(nested)) == "updated", "Codex 패치 문자열 속 노트 경로를 알아봄(그 저장소 worktree 기준)")
        sig = lambda c: tool_signal(P, "Bash", {"command": c})   # noqa: E731
        check(sig("T=/x/issue_notes.py; $T checkpoint none") == "none"
              and sig("/usr/bin/python3 '/a b/issue_notes.py' checkpoint delegated") == "delegated"
              and sig('"$T" checkpoint none') == "", "checkpoint 명령: `T=…; $T` 형식·전체 경로를 알아봄(T 정의 없으면 아님)")
        check(sig(f'{TOOL_DEF}; "$T" checkpoint none') == "none"
              and sig(f'{TOOL_DEF}\n"$T" add-rule a b') == "updated",
              "checkpoint 명령: 스킬 문서의 상대 경로 T 정의(git 공통 폴더)도 알아봄")
        check(sig("grep 'issue_notes.py checkpoint none' notes.md") == ""
              and sig('echo "T=/x/issue_notes.py; $T checkpoint none"') == "",
              "checkpoint 명령: grep 패턴·echo 글자는 신호 아님")
        check(sig('T=/x/issue_notes.py\n"$T" install --allow-main | tail -3\n"$T" local-write d.md --expect abc') == "updated"
              and sig("T=/x/issue_notes.py; $T lint; $T checkpoint none") == "none",
              "한 명령에서 여러 번 불러도 모두 봄(checkpoint 를 먼저)")
        check(sig("cat <<'EOF' > f.md\nT=/x/issue_notes.py; $T checkpoint none\nEOF") == ""
              and sig("$f checkpoint none  # /x/issue_notes.py 참고") == "",
              "checkpoint 명령: heredoc 본문·주석 속 글자는 신호 아님")
        check(all(touches_notes("Bash", {"command": c}) for c in
                  ("git stash", "git stash push -m x", "git -c core.x=y checkout main", "git --no-pager merge x"))
              and not touches_notes("Bash", {"command": "git stash list"}),
              "인덱스 재생성: stash·전역 옵션이 붙은 git 명령도 셈(stash list 는 뺌)")
        check(tool_signal(P, "Edit", {"file_path": str(tmp / "other" / "docs" / "issues" / "2026-01-01-x" / "notes.md")})
              == "", "다른 저장소의 노트 수정은 이슈 노트 점검으로 안 침")
        check(tool_signal(P, "Write", {"file_path": str(home / ".claude" / "projects" / "-other" / "memory" / "x.md")}) == ""
              and tool_signal(P, "Write", {"file_path": str(P.memory_index.parent / "x.md")}) == "updated",
              "auto memory 는 그 저장소 것만 침")
        check(not touches_notes("Bash", {"command": "git branch --show-current && git worktree list"})
              and touches_notes("Bash", {"command": "git worktree remove x"}), "인덱스 재생성: 읽기 전용 git 명령은 뺌")
        check(not touches_notes("Bash", {"command": "cat docs/issues/x/notes.md"})
              and touches_notes("Bash", {"command": "git switch main"}), "인덱스 재생성: 읽기는 빼고 브랜치 이동은 셈")

        # SessionStart
        out = on_session_start(P, "codex", {"cwd": str(main), "source": "startup"})
        ctx = (out or {}).get("hookSpecificOutput", {}).get("additionalContext", "")
        check("정리됨" in ctx and "관리 메모" not in ctx and CODEX_KEEPER in ctx, "codex 시작: 개인 지침 주입(주석 제거)")
        check("못 남긴 교훈 X" in ctx and "점검 없이 끝남" in ctx and "훅 오류가" in ctx,
              "세션 시작: 남기지 못한 후보·점검 없이 끝난 세션·새 훅 오류를 알림")
        out = on_session_start(P, "codex", {"cwd": str(main), "source": "startup"})
        ctx = (out or {}).get("hookSpecificOutput", {}).get("additionalContext", "")
        check("못 남긴 교훈 X" not in ctx and "훅 오류가" not in ctx, "세션 시작: 같은 알림은 한 번만")
        P.codex_agent.unlink()
        P.codex_agent.mkdir()                 # 기록 담당 파일 쓰기가 실패하게 만든다
        out = on_session_start(P, "codex", {"cwd": str(main), "source": "startup"})
        ctx = (out or {}).get("hookSpecificOutput", {}).get("additionalContext", "")
        check("정리됨" in ctx and "일부가 실패" in ctx, "시작 훅: 한 단계가 실패해도 개인 지침은 넣고 실패를 알림")
        P.codex_agent.rmdir()
        old_wait = globals()["INDEX_LOCK_WAIT"]
        with open(P.lock, "a+") as lf:
            fcntl.flock(lf, fcntl.LOCK_EX)
            globals()["INDEX_LOCK_WAIT"] = 0.2
            try:
                t0 = time.time()
                out = on_session_start(P, "codex", {"cwd": str(main), "source": "startup"})
                ctx = (out or {}).get("hookSpecificOutput", {}).get("additionalContext", "")
                check(time.time() - t0 < 5 and "정리됨" in ctx,
                      "세션 시작: 인덱스 잠금이 잡혀 있어도 오래 안 기다리고 개인 지침은 넣음")
            finally:
                globals()["INDEX_LOCK_WAIT"] = old_wait
        saved_keeper, saved_models = read_text(P.keeper_template), read_text(models)
        P.keeper_template.write_text(saved_keeper + "\n'''따옴표 세 개'''\n", encoding="utf-8")
        models.write_text(json.dumps([{"slug": "gpt-7-terra", "visibility": "list"}]))
        check(latest_terra(P) == "gpt-7-terra", "모델 목록 모양이 바뀌어도(리스트) 읽음")
        sync_agents(P)
        di = [ln for ln in read_text(P.codex_agent).splitlines() if ln.startswith("developer_instructions = ")]
        check(di and json.loads(di[0][len("developer_instructions = "):]).endswith("'''따옴표 세 개'''"),
              "기록 담당: keeper.md 에 ''' 가 있어도 TOML 을 만듦")
        P.keeper_template.write_text(saved_keeper, encoding="utf-8")
        models.write_text(saved_models)
        sync_agents(P)
        out = on_session_start(P, "claude", {"cwd": str(main), "source": "startup"})
        ctx = (out or {}).get("hookSpecificOutput", {}).get("additionalContext", "")
        check("TEAM_RULE_MARK" not in ctx and "정리됨" not in ctx, "claude 메인 체크아웃: 지침 보충 없음")
        nested2 = main / ".claude" / "worktrees" / "w2"
        run("git", "worktree", "add", "-q", str(nested2), "-b", "w2")
        out = on_session_start(P, "claude", {"cwd": str(nested2), "source": "startup"})
        ctx = (out or {}).get("hookSpecificOutput", {}).get("additionalContext", "")
        check((nested2 / "CLAUDE.md").is_symlink() and "TEAM_RULE_MARK" not in ctx and "정리됨" not in ctx,
              "claude 하위 worktree: CLAUDE.md 링크만(AGENTS.md 는 Claude 내장 플러그인이 읽어서 보충 안 함)")
        nested3 = main / ".claude" / "worktrees" / "agentsmd-off"
        run("git", "worktree", "add", "-q", str(nested3), "-b", "agentsmd-off")
        (home / ".claude").mkdir(parents=True, exist_ok=True)
        (home / ".claude" / "settings.json").write_text(json.dumps({"enabledPlugins": {"cc-plugin-agents-md@builtin": False}}))
        out = on_session_start(P, "claude", {"cwd": str(nested3), "source": "startup"})
        (home / ".claude" / "settings.json").unlink()
        ctx = (out or {}).get("hookSpecificOutput", {}).get("additionalContext", "")
        run("git", "worktree", "remove", "--force", str(nested3), cwd=main)
        check("TEAM_RULE_MARK" in ctx and "정리됨" not in ctx,
              "claude 하위 worktree: 내장 AGENTS.md 플러그인을 껐으면 팀 지침을 보충")
        out = on_session_start(P, "claude", {"cwd": str(nested2), "source": "startup"})
        ctx = (out or {}).get("hookSpecificOutput", {}).get("additionalContext", "")
        check("TEAM_RULE_MARK" not in ctx, "claude 하위 worktree: 두 번째엔 보충 없음")
        external = tmp / "external"
        run("git", "worktree", "add", "-q", str(external), "-b", "ext")
        out = on_session_start(P, "claude", {"cwd": str(external), "source": "compact"})
        ctx = (out or {}).get("hookSpecificOutput", {}).get("additionalContext", "")
        check(points_to(external / "CLAUDE.local.md", P.local_md) and "정리됨" in ctx and "압축" in ctx,
              "claude 밖 worktree: CLAUDE.local.md 링크 + 개인 지침 + 압축 안내")
        ext_ignored = git(["status", "--porcelain", "--ignored"], external) or ""
        check("!! CLAUDE.local.md" in ext_ignored and "!! CLAUDE.md" in ext_ignored, "밖 worktree: 링크도 git이 무시")
        other = tmp / "other"
        other.mkdir()
        check(on_session_start(P, "claude", {"cwd": str(other)}) is None, "다른 저장소에서는 아무것도 안 함")

        # 켠 저장소 밖에서 시작한 세션: 훅 설정을 그 저장소에서 읽은 Codex 가 띄운 기억 정리 세션(실제 실행에서 확인)
        memdir = tmp / "codex-memories"
        memdir.mkdir()

        def mev(name: str, **kw: object) -> Dict:
            return dict({"session_id": "mem1", "turn_id": "m1", "cwd": str(memdir)}, hook_event_name=name, **kw)
        n0 = read_text(P.checkpoints).count("점검 없이 끝난")
        outs = [handle_hook(P, "codex", mev("SessionStart", source="startup")),
                handle_hook(P, "codex", mev("UserPromptSubmit"))]
        outs += [handle_hook(P, "codex", mev("PostToolUse", tool_name="Bash", tool_input={"command": "ls"}))
                 for _ in range(5)]
        outs += [handle_hook(P, "codex", mev("Stop")), handle_hook(P, "codex", mev("SessionEnd"))]
        check(all(o is None for o in outs) and not state_path(P, "codex", "mem1").exists()
              and read_text(P.checkpoints).count("점검 없이 끝난") == n0,
              "codex: 켠 저장소 밖에서 시작한 세션(기억 정리 등)은 무시(상태·되돌림·'점검 없이 끝남' 기록 없음)")
        saved_io = sys.stdin, sys.stdout
        sys.stdin, sys.stdout = io.StringIO(json.dumps(mev("Stop"))), io.StringIO()
        try:
            run_hook("codex")
            printed = sys.stdout.getvalue()
        finally:
            sys.stdin, sys.stdout = saved_io
        check(printed == "{}", "codex: 켠 저장소 밖 세션의 Stop 에도 빈 JSON 을 돌려줌")

        def vev(name: str, **kw: object) -> Dict:
            return dict({"session_id": "mv1", "turn_id": "mv"}, hook_event_name=name, **kw)
        handle_hook(P, "codex", vev("UserPromptSubmit", cwd=str(main)))
        for _ in range(5):
            handle_hook(P, "codex", vev("PostToolUse", cwd=str(other), tool_name="Bash", tool_input={"command": "ls"}))
        out = handle_hook(P, "codex", vev("Stop", cwd=str(other)))
        check(out and out.get("decision") == "block", "켠 저장소에서 시작해 다른 폴더로 옮긴 세션은 계속 셈")
        handle_hook(P, "codex", dict(session_id="ext1", turn_id="e1", cwd=str(external),
                                     hook_event_name="UserPromptSubmit"))
        check(state_path(P, "codex", "ext1").is_file() and hook_in_scope(P, "claude", {"cwd": str(nested2)})
              and not hook_in_scope(P, "claude", {"session_id": "new", "cwd": str(other)}),
              "범위: 메인 안·밖 worktree 세션은 다루고, 다른 폴더에서 시작한 세션은 뺌")
        (nested2 / ".local" / "issues" / "x").mkdir(parents=True)
        (nested2 / ".local" / "issues" / "x" / "notes.md").write_text("x")
        check(any("엉뚱한 곳" in p.msg for p in lint(P, main)), "lint: .local/issues 노트 경고")
    finally:
        os.chdir(old_cwd)
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(tmp, ignore_errors=True)

    failed = [n for ok, n in results if not ok]
    for ok, name in results:
        print(("PASS " if ok else "FAIL ") + name)
    print(f"\n{len(results) - len(failed)}/{len(results)} 통과")
    return 1 if failed else 0


# ---------------------------------------------------------------- 진입점
def main(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(description="이슈 노트·개인 맥락 자동 관리(issue-notes)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    h = sub.add_parser("hook", help="훅 입력(stdin JSON)을 처리한다")
    h.add_argument("tool", choices=["claude", "codex"])
    i = sub.add_parser("install", help="링크·제외 규칙·훅 등록·기록 담당·인덱스를 맞춘다")
    i.add_argument("--allow-main", action="store_true", help="worktree에서 실행하지만 사용자가 메인 체크아웃 쓰기를 허락함")
    li = sub.add_parser("lint", help="설치·크기·노트 상태를 점검한다")
    li.add_argument("--cwd")
    li.add_argument("--json", action="store_true")
    sub.add_parser("status", help="요약과 점검 결과")
    ix = sub.add_parser("index", help="Active Issues 인덱스를 지금 다시 만들고 전체 목록을 보여 준다")
    ix.add_argument("--quiet", action="store_true", help="출력 없이 갱신만 한다(도구 훅이 쓴다)")
    ck = sub.add_parser("checkpoint", help="턴 끝 맥락 점검 결과를 남긴다(답 본문 표시 대신)")
    ck.add_argument("kind", choices=CHECKPOINT_KINDS)
    ck.add_argument("summary", nargs="*", help="candidate 일 때 한 줄 요약")
    n = sub.add_parser("new-issue", help="지금 checkout 의 docs/issues 에 노트 뼈대를 만든다")
    n.add_argument("slug")
    n.add_argument("title")
    n.add_argument("--date", help="이슈가 시작된 날 YYYY-MM-DD (기본: 오늘)")
    n.add_argument("--status", default="조사 중")
    n.add_argument("--summary", help="(예전 옵션, 무시)")
    c = sub.add_parser("close-issue", help="지금 checkout 의 노트 Status 를 완료로 바꾼다")
    c.add_argument("target", help="폴더 이름 또는 slug")
    c.add_argument("evidence", help="닫는 근거 한 줄")
    ad = sub.add_parser("adopt-note", help="다른 곳의 최신 노트를 지금 checkout 으로 가져온다(사본 하나 유지)")
    ad.add_argument("target", help="폴더 이름 또는 slug")
    a = sub.add_parser("add-rule", help="AGENTS.local.md 의 절에 개인 규칙 한 줄을 넣는다")
    a.add_argument("section")
    a.add_argument("text")
    sub.add_parser("local-hash", help="개인 지침(자동 인덱스 제외)의 해시. local-write --expect 에 쓴다")
    w = sub.add_parser("local-write", help="정리 패스: 초안으로 개인 지침을 바꾼다(인덱스는 다시 넣음, 백업 남김)")
    w.add_argument("draft")
    w.add_argument("--expect", help="초안을 만들기 전에 본 local-hash 값(필수). 그새 바뀌었으면 쓰지 않는다")
    w.add_argument("--force", action="store_true", help="--expect 없이 통째로 덮어쓴다(일부러 그럴 때만)")
    sub.add_parser("sync-agents", help="기록 담당을 정본·최신 Terra 로 맞춘다")
    sub.add_parser("mark-reviewed", help="정리 패스 날짜를 기록한다")
    rp = sub.add_parser("retire-personal", help="예전 개인용 설치(개인 훅·스킬 사본·기록 담당)를 백업으로 옮기고 플러그인 모양으로")
    rp.add_argument("--force", action="store_true", help="두 도구 플러그인 설치·Codex 훅 신뢰를 확인하지 않는다(한 도구만 쓸 때)")
    rp.add_argument("--legacy-skill", action="append",
                    help="이름이 다른 예전 스킬 폴더(.claude/skills/<이름>)도 옮긴다. 옛이름=새이름 이면 개인 지침의 이름도 바꾼다")
    rp.add_argument("--legacy-script", action="append", help="예전 훅 스크립트 파일 이름(개인 설정 훅을 알아본다)")
    rp.add_argument("--legacy-keeper", action="append", help="예전 Claude 기록 담당 이름(Codex 이름은 - 를 _ 로)")
    rp.add_argument("--legacy-index", action="append", help="예전 인덱스 표시 앞글자(<!-- <앞글자>:index:start …)")
    sub.add_parser("selftest", help="임시 폴더에서 자체 검사를 돌린다")
    args = parser.parse_args(argv)
    if args.cmd == "hook":
        return run_hook(args.tool)
    if args.cmd not in ("selftest",):
        # 플러그인 첫 설치 직후(훅이 아직 안 돌았을 때) 스킬 폴더의 스크립트를 직접 불러도 고정 링크가 생기게 한다.
        # 멀쩡한 링크는 옮기지 않는다(저장소 사본을 시험으로 돌려도 지금 쓰는 설치본을 가리키는 링크가 그대로).
        with contextlib.suppress(Exception):
            cwd0 = safe_cwd()
            P0 = default_paths(cloud_starts(cwd0) + cloud_starts(os.environ.get("CLAUDE_PROJECT_DIR") or "", cwd0))
            if P0 is not None and P0.plugin:
                ensure_runtime(P0)
                ensure_tool_link(P0, only_missing=True)
    handler = {"install": cmd_install, "lint": cmd_lint, "status": cmd_status, "index": cmd_index,
               "new-issue": cmd_new_issue, "close-issue": cmd_close_issue, "adopt-note": cmd_adopt_note,
               "add-rule": cmd_add_rule, "checkpoint": cmd_checkpoint, "local-hash": cmd_local_hash,
               "local-write": cmd_local_write, "sync-agents": cmd_sync_agents,
               "mark-reviewed": cmd_mark_reviewed, "retire-personal": cmd_retire_personal,
               "selftest": cmd_selftest}[args.cmd]
    try:
        rc = handler(args)
    except PermissionError as e:
        print(f"쓰기가 막혔다: {e}\nCodex worktree 세션이면 샌드박스가 메인 체크아웃 쓰기를 막은 것이다. 승인 요청(escalation)으로 "
              "다시 돌리거나, 메인 체크아웃에서 연 세션에서 돌린다.", file=sys.stderr)
        return 1
    if rc == 0 and args.cmd in SCRIPT_WRITE_SUBCOMMANDS:
        print(DONE_MARK.format(args.cmd))   # 도구 훅이 이 표시로 성공을 안다(Codex 는 종료 코드를 안 준다)
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
