#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""issue-notes 훅 입구.

이 플러그인은 사용자 범위로 설치되어 모든 저장소에서 훅이 불린다. 이 파일은 표준 라이브러리 몇 개만 써서
"이 저장소가 이 플러그인을 켰을 수 있나"를 빠르게 보고, 아니면 바로 끝낸다(큰 issue_notes.py 를 읽지 않는다).
켰을 수 있으면 issue_notes 모듈을 불러 처리한다. 정확한 켜기 판정(설정 값, 도구별)은 모듈이 다시 한다.

빠른 판정: 세션 폴더(Claude 는 CLAUDE_PROJECT_DIR, Codex 는 훅 프로세스 폴더)의 checkout 과 그 메인 체크아웃의
.claude/settings.local.json, .claude/settings.json, .codex/config.toml 중 하나에 "issue-notes@" 글자가 있는가.
클라우드 세션(CLAUDE_CODE_REMOTE=true 와 CLAUDE_CODE_REMOTE_ENVIRONMENT_TYPE, 또는 ISSUE_NOTES_CLOUD=1)이 저장소 위 폴더에서 시작했으면 바로 아래의 checkout 들도 본다.
"""
import json
import os
import re
import sys

PLUGIN_NAME = "issue-notes"
SETTING_FILES = (".claude/settings.local.json", ".claude/settings.json", ".codex/config.toml")


def checkout_top(start):
    d = os.path.abspath(start)
    while True:
        if os.path.exists(os.path.join(d, ".git")):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent


def main_checkout(top):
    """worktree 면 git 공통 폴더의 상위(메인 체크아웃). git 을 부르지 않고 .git 파일을 읽는다."""
    dotgit = os.path.join(top, ".git")
    if os.path.isdir(dotgit):
        return top
    try:
        with open(dotgit, encoding="utf-8") as f:
            m = re.match(r"gitdir:\s*(.+)", f.read().strip())
    except OSError:
        return None
    if not m:
        return None
    gd = m.group(1).strip()
    gd = gd if os.path.isabs(gd) else os.path.join(top, gd)
    try:
        with open(os.path.join(gd, "commondir"), encoding="utf-8") as f:
            rel = f.read().strip()
    except OSError:
        rel = ""
    common = os.path.normpath(os.path.join(gd, rel)) if rel else os.path.normpath(gd)
    return os.path.dirname(common) if os.path.basename(common) == ".git" else None


def mentions_plugin(place):
    for rel in SETTING_FILES:
        try:
            with open(os.path.join(place, rel), encoding="utf-8") as f:
                if PLUGIN_NAME + "@" in f.read():
                    return True
        except (OSError, UnicodeDecodeError):
            pass
    return False


def cloud_session():
    forced = (os.environ.get("ISSUE_NOTES_CLOUD") or "").strip().lower()
    if forced:
        return forced in ("1", "true", "yes")
    return ((os.environ.get("CLAUDE_CODE_REMOTE") or "").strip().lower() in ("1", "true")
            and bool((os.environ.get("CLAUDE_CODE_REMOTE_ENVIRONMENT_TYPE") or "").strip()))


def checkout_enabled(top):
    if mentions_plugin(top):
        return True
    main = main_checkout(top)
    return main is not None and main != top and mentions_plugin(main)


def maybe_enabled(tool):
    start = os.environ.get("CLAUDE_PROJECT_DIR") if tool == "claude" else None
    try:
        start = start or os.getcwd()
    except OSError:
        return False
    top = checkout_top(start)
    if top is not None:
        return checkout_enabled(top)
    if not cloud_session():
        return False
    try:
        kids = sorted(e.path for e in os.scandir(start)
                      if e.is_dir(follow_symlinks=False) and os.path.exists(os.path.join(e.path, ".git")))
    except OSError:
        return False
    return any(checkout_enabled(k) for k in kids)


def run(argv):
    tool = argv[1] if len(argv) >= 2 and argv[0] == "hook" else None
    if tool in ("claude", "codex") and not os.environ.get("ISSUE_NOTES_MAIN") and not maybe_enabled(tool):
        try:
            raw = sys.stdin.buffer.read().decode("utf-8", "replace")   # 입력은 다 읽고 끝낸다(로캘과 상관없이)
        except OSError:
            raw = ""
        if tool == "codex":             # Codex Stop 은 exit 0 일 때 JSON 을 기대한다
            try:
                event = (json.loads(raw) if raw.strip() else {}).get("hook_event_name")
            except (ValueError, AttributeError):
                event = ""
            if event == "Stop":
                sys.stdout.write("{}")
        return 0
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import issue_notes                  # 모듈로 불러서 .pyc 캐시를 쓴다
    return issue_notes.main(argv)


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
