---
name: context-maintainer
description: issue-notes 플러그인을 켠 저장소에서 에이전트 맥락(context)을 자동으로 관리·강화·정리할 때 쓴다 — AGENTS.md, AGENTS.local.md(개인 인덱스·규칙), CLAUDE*.md 링크, docs/issues 이슈 노트, 이 플러그인의 훅, 기록 담당 서브에이전트, auto memory. 턴 끝 맥락 점검(Stop 훅이 요구), 세션 시작 훅의 [이슈 노트 점검] 알림, 사용자 정정·반복 실패·새 경로가 생겼을 때, "맥락 남기자", "시행착오 반영", "context 강화", "지침 정리", "AGENTS 최적화"라고 할 때 발동한다. Use for the turn-end context checkpoint, session-start notices, periodic cleanup passes, or when asked to "save context", "record lessons learned", "clean up agent instructions", "optimize AGENTS.md".
---

# 개인 맥락 관리

목표: 다음 세션이 같은 실수를 반복하지 않게 한다. 지침은 짧게 두고, 세부는 필요할 때만 읽는 곳에 둔다.
기준은 공식 memory 문서(https://code.claude.com/docs/en/memory.md)다. 이 기능들은 빨리 바뀐다. 구조를 바꾸기 전에 공식 문서를 다시 확인한다.
이 시스템은 플러그인을 켠 저장소(메인 체크아웃과 그 worktree) 안에서만 돈다. 다른 곳에서는 훅이 아무것도 하지 않는다.

`T="$(git rev-parse --path-format=absolute --git-common-dir)/../.local/agent-context/issue_notes.py"`

- 이 경로는 실행 파일로 가는 링크다. 훅이 지금 쓰는 스크립트(플러그인 캐시 또는 개인용 사본)를 가리키게 맞춘다.
- 메인 체크아웃이든 worktree 든 이 줄을 그대로 쓴다. 명령마다 같은 줄에서 `T=...; "$T" <명령>`으로 쓴다.
- 개인 지침과 훅 안내에 이 컴퓨터의 절대 경로가 나오면 그것을 써도 된다.

이 링크가 아직 없으면(설치 직후, 훅이 한 번도 돌기 전) 스킬 폴더의 스크립트를 한 번 바로 돌린다. 그러면 링크가 생긴다.

- Claude: `"${CLAUDE_SKILL_DIR}/scripts/issue_notes.py" status`
- Codex: 이 SKILL.md 가 있는 폴더 기준 같은 상대 경로. `scripts/issue_notes.py status`

## 켜기와 설치 모양

- 켜기(activation): 저장소의 프로젝트 설정이 켠 곳에서만 일한다. Claude 는 `.claude/settings.json`(또는 `.claude/settings.local.json`)의 `enabledPlugins`, Codex 는 `.codex/config.toml`의 `[plugins."issue-notes@agent-plugins"] enabled = true`로 켠다. 두 도구 모두 사용자 범위에서는 꺼 두기를 권한다(그러면 다른 저장소에는 스킬도 안 실린다). Codex 는 신뢰한 프로젝트에서만 `.codex/config.toml`을 읽는다. Codex 를 사용자 범위에서 켜 둔 사람은 Codex 설정이 없는 저장소에서 Claude 설정을 대신 본다. Codex 쪽만 끄려면 `.codex/config.toml`에 `enabled = false`. 자세한 것: [플러그인 README](../../README.md).
- 설치 모양은 스크립트가 어디 있는지로 저절로 정해진다.
  - 플러그인(plugin): Claude Code 나 Codex 에 `issue-notes` 플러그인을 사용자 범위로 설치한 경우. 스킬과 훅이 플러그인에서 온다. 그래서 모든 worktree 에서 돈다(Claude 앱 worktree `.claude/worktrees/`, Codex 앱 worktree `~/.codex/worktrees/`, 손으로 만든 `git worktree add`).
  - 개인용 사본(personal copy, 옛 방식): 스크립트가 `<메인 체크아웃>/.claude/skills/context-maintainer/scripts/`(git 제외)에 있고, 훅은 `.claude/settings.local.json`과 `.codex/hooks.json`에 있다. 그 git 제외 파일이 있는 checkout 에서만 돈다.
- 개인용에서 옮기기: Claude 와 Codex 양쪽에 플러그인을 설치하고, Codex `/hooks`에서 플러그인 훅을 모두 신뢰하고, 각 훅이 지금 버전으로 한 번 돈 뒤 `$T retire-personal`을 한 번 돌린다. 덜 됐으면 거절한다(한 도구만 쓰면 `--force`).
- 플러그인 모양에서 Claude 의 SessionStart 훅은 개인용 Claude 훅(`.claude/settings.local.json`)을 치운다. 두 번 돌지 않게 하려는 것이다. Codex 의 SessionStart 훅은 `.agents/skills/` 링크만 치우고 개인 Codex 훅(`.codex/hooks.json`)은 자동으로 지우지 않는다. Codex 는 플러그인이 바뀌면 다시 신뢰받기 전까지 훅을 조용히 건너뛰어서, 지우면 훅이 하나도 안 남을 수 있기 때문이다. 개인 Codex 훅은 `retire-personal`이 확인한 뒤 옮긴다.
- Claude 는 세션을 시작한 폴더(`CLAUDE_PROJECT_DIR`)가 켠 저장소일 때만 훅이 일한다. 밖에서 시작해 cd 로 들어온 세션은 세지 않는다.

## 층별 배치 기준

| 무엇 | 어디 | 이유 |
| --- | --- | --- |
| 팀 공통 규칙·명령·관례 | `AGENTS.md` (팀이 공유하면 먼저 묻고 PR로) | 팀이 공유한다. Claude 는 `CLAUDE.md` 링크로 읽는다 |
| 이슈·작업별 진행 상태 | 작업 checkout 의 `docs/issues/<날짜-slug>/notes.md` | 작업 브랜치와 같이 커밋해도 된다. 지침 파일에 두지 않는다 |
| 진행 중 이슈 목록 | 메인 체크아웃 `AGENTS.local.md`의 Active Issues | 개인 인덱스. 훅이 자동으로 만든다 |
| 매 세션 필요한 개인 규칙·로컬 함정·안전 경계 | `AGENTS.local.md` (100줄 목표, `$T add-rule`) | 매 세션 전부 읽힌다. 길면 지시를 덜 따른다 |
| 여러 단계 절차, 가끔만 필요한 지식 | 스킬 | 필요할 때만 읽힌다 |
| 특정 파일에서만 필요한 개인 규칙 | `~/.claude/rules/<저장소>-<주제>.md` + `paths:` | 메인 체크아웃 `.claude/rules/`는 worktree 에서 안 읽힌다 |
| 꼭 정해진 때 일어나야 하는 일 | 훅(`issue_notes.py`) | 지침은 맥락일 뿐 강제가 아니다 |
| 사용자 선호·교정·외부 참고 위치 | auto memory | Claude 가 스스로 쓴다. 지침 파일과 겹치게 쓰지 않는다 |
| 긴 세부(명령 출력, 수치, 조회문) | 이슈 노트 본문 | `@import`는 컨텍스트를 줄이지 않는다 |
| 사람만 볼 관리 메모 | 지침 파일의 `<!-- -->` 주석 | Claude 컨텍스트에서 지워진다 |

쓰지 않는 것: 특정 날짜의 live 상태를 오래 가는 사실처럼 쓰기, 메신저·문서 도구의 일시적 대화, 검증 안 한 추정, 긴 회고.

## 턴 끝 맥락 점검 (Stop 훅이 강제)

작업한 턴(도구 4회 이상 또는 파일 수정)은 끝나기 전에 한다. 메인 에이전트만 한다. 서브에이전트(기록 담당 포함)는 하지 않는다.

1. 남길 것이 있는지 판단한다: 이슈·작업 진행, 사용자 정정, 다시 쓸 실패 원인, 새 경로·명령·출처, 반복된 안전 경계.
2. 있으면 기록 담당(keeper)에게 맡긴다. 맡기면 그것이 점검 기록이다. 브리프 항목은 `issue-notes` 스킬을 따른다.
   - Claude: Agent 도구, subagent_type `issue-notes-keeper`. model 인자는 넘기지 않는다. 넘기면 정의 파일의 Sonnet·effort high 대신 그 모델로 돈다.
   - Codex: 사용자 지정 에이전트 `issue_notes_keeper`(최신 Terra, effort high).
   - 턴 끝 안내에 기록 담당을 다음 세션부터 쓸 수 있다고 나오거나 클라우드라 기록 담당이 없다고 나오면, 이번 세션에 남길 내용은 `issue-notes` 스킬 절차에 따라 직접 기록한다. 읽기 전용 요청은 아래 `checkpoint candidate` 절차를 따른다.
3. 남길 것이 없으면 `$T checkpoint none`. 읽기 전용이면 저장소 파일을 고치지 않고 `$T checkpoint candidate "<한 줄 요약>"`(실행 기록 `.local/agent-context/checkpoints.log`에만 쓴다). candidate 는 다음 세션 시작 때 다시 보여 준다. 실행 기록조차 쓰면 안 되는 요청이면 후보를 답에만 적는다. 클라우드 세션은 실행 기록이 세션과 같이 사라지므로 후보를 답에 적는다.
   - 같은 줄에서 `T=…/issue_notes.py;`를 먼저 쓰거나 전체 경로로 쓴다. 메인 에이전트의 도구 훅이 이 명령을 보고 턴을 닫는다. 하위 에이전트나 자식 프로세스가 돌린 checkpoint 는 메인 턴을 닫지 못한다.
   - Codex worktree 세션에서는 샌드박스(sandbox)가 메인 체크아웃 쓰기를 막을 수 있다. 그러면 `checkpoint`가 `점검 기록 대기:`를 찍고 훅이 대신 기록한다. 그것으로 끝이다.

답 본문에 표시나 HTML 주석을 쓰지 않는다. 데스크톱 앱에 그대로 보인다.
노트·auto memory 를 직접 고친 턴과 기록 담당에게 맡긴 턴은 따로 명령이 필요 없다. 실패한 편집, 읽기만 한 호출은 점검으로 치지 않는다.

점검 신호가 없을 때:

- Stop 훅이 이 절차를 가리키는 한 줄로 한 번 되돌린다. 그래도 없으면 막지 않고 다음 턴으로 넘겨 다시 묻는다. Codex 는 새 작업이 있을 때만, 한 작업 묶음에 최대 세 번 묻는다.
- 턴 도중 알림이나 사용자 중단으로 끊긴 작업도 지우지 않고 이어서 센다.
- 신호는 그 턴에만 쓰인다. 다음 작업으로 넘어가지 않는다.
- 메인 턴이 끝난 뒤 하위 에이전트가 고친 파일은 다음 턴 점검에 한 번 들어간다(읽기·노트 기록은 뺀다).
- 점검 없이 세션이 끝나면 SessionEnd 훅이 기록하고 다음 세션 시작 때 알린다.

이 점검을 사용자에게 길게 설명하지 않는다.

## 세션 시작 알림 처리

훅이 `[이슈 노트 점검]`으로 문제를 알리면 주 작업을 먼저 하고, 그다음 처리한다.

- 노트 문제(따로 고친 사본, Status 없음, 14일 넘게 안 바뀜) → 기록 담당에게 맡긴다. 상태를 모르면 닫지 말고 사용자에게 묻는다.
- 설치 문제(링크, 제외 규칙, 훅 등록) → `$T install`. worktree 세션에서는 사용자가 허락했을 때만 `--allow-main`을 붙인다.
  - 플러그인 모양에서 `install`은 개인 파일과 인덱스만 고친다. 훅 설정은 쓰지 않는다(훅은 플러그인에 있다). 플러그인 훅이 안 돌면 [플러그인 README](../../README.md)의 켜기·설치 단계를 다시 확인한다.
- Codex 훅이 플러그인 갱신 뒤 안 돌았다는 경고 → 사용자에게 Codex `/hooks`에서 다시 신뢰하라고 한 줄로 알린다.
- 남기지 못한 후보(candidate) → 맞는 것만 기록 담당에게 맡긴다. 이미 반영됐거나 필요 없으면 넘어간다.
- 훅 오류 알림 → `.local/agent-context/hook-errors.log` 끝부분을 보고 원인을 사용자에게 한 줄로 알린다.
- "백업만 남았다" 경고(커밋 전에 worktree 를 지운 노트) → 살릴지 사용자에게 묻는다. 살리면 지금 checkout 으로 복사한다.

## 정리 패스 (14일마다 훅이 알림, 또는 요청 시)

기록 담당에게 맡긴다. 순서:

1. `$T lint`. 오류부터 고친다.
2. `AGENTS.local.md`(자동 인덱스 밖): 낡거나 겹치는 줄을 지운다. 절차는 스킬 후보로, 특정 파일 규칙은 `~/.claude/rules/` 후보로, 팀에 쓸모 있는 것은 팀 문서 후보로 보고한다.
   - 먼저 `$T local-hash` 값을 적어 둔다.
   - 초안을 scratchpad 에 쓴 뒤 `$T local-write <초안> --expect <그 값>`. `--expect`는 필수다. 백업이 남고, 그새 바뀌었으면 멈춘다.
   - 100줄 목표.
3. 이슈 노트: 끝난 것은 근거와 함께 `close-issue`. 근거가 없으면 사용자 질문 후보로 남긴다. 긴 노트는 요약하되 배제한 가설은 남긴다.
4. auto memory(`~/.claude/projects/<메인 체크아웃 경로의 영문·숫자 아닌 글자를 - 로 바꾼 이름>/memory/`): 지침과 겹치는 것, 이슈 진행 상태를 후보로 보고한다. 기록 담당은 memory 를 고치지 않는다. 메인 에이전트가 고친다.
5. `$T mark-reviewed`.


## 구성 지도

사람마다 다른 파일은 메인 체크아웃(`git rev-parse --path-format=absolute --git-common-dir`의 상위 폴더) 안에 있다.
플러그인 모양의 기록 담당 생성 파일만 사용자 폴더에 있다.
설치 위치가 사람마다 다르므로 스킬 파일에는 절대 경로를 쓰지 않는다.

- 저장소에 커밋할 수 있는 것:
  - `docs/issues/*/notes.md` (작업 브랜치와 같이)
  - 켜는 설정: `.claude/settings.json`의 `enabledPlugins`(Claude), `.codex/config.toml`의 플러그인 켜기(Codex). 설치는 사람마다 고른다.
- 개인 파일(커밋하지 않는다. 훅이 `.git/info/exclude`에 더한다. 모든 worktree 가 같이 쓴다):
  - `AGENTS.local.md` — 개인 규칙 + 자동 인덱스. 없으면 빈 파일로 만든다. 있으면 덮어쓰지 않고 인덱스 블록(`<!-- issue-notes:index:start … -->` ~ `<!-- issue-notes:index:end -->`)만 고친다. 심볼릭 링크면 쓰지 않는다.
  - `CLAUDE.local.md` → `AGENTS.local.md` 링크. `CLAUDE.local.md`가 없을 때만 만든다. 직접 쓰는 `CLAUDE.local.md`가 있으면 두고, 세션 시작 때 훅이 `AGENTS.local.md`를 넣는다.
  - `CLAUDE.md` → `AGENTS.md` 로컬 링크. `AGENTS.md`가 있고 `CLAUDE.md`가 없을 때만 만든다.
  - 도구 링크 `.local/agent-context/issue_notes.py` — 위 `T=` 줄이 쓴다. 플러그인 모양은 스킬 폴더 링크 `.local/agent-context/skills`도 같이 맞춘다.
  - 기록 담당(자동 생성, 직접 고치지 않는다): Claude `issue-notes-keeper.md`(model `sonnet` = 최신 Sonnet, effort high), Codex `issue_notes_keeper.toml`(`~/.codex/models_cache.json`의 최신 Terra, effort high).
    - 위치: 플러그인 모양은 `~/.claude/agents/`, `~/.codex/agents/`(`CLAUDE_CONFIG_DIR`·`CODEX_HOME`을 따른다). 개인용 모양은 메인 체크아웃의 `.claude/agents/`, `.codex/agents/`.
    - 지시 원본은 `subagents/keeper.md`. 그 안의 `{{SKILLS}}`는 플러그인 모양에서 `<메인 체크아웃>/.local/agent-context/skills`(저장소마다 같은 글자, 훅이 그 링크를 지금 플러그인 스킬 폴더로 맞춘다)로, 개인용 모양에서 개인 스킬 폴더의 절대 경로로 바뀐다. 사용자 폴더의 기록 담당 하나를 여러 저장소·두 도구가 같이 쓰기 때문이다. 세션마다 다시 맞춘다.
  - 개인용 모양에만 있는 것: `.claude/skills/`(스킬 사본), `.agents/skills/`(Codex용 링크), `.claude/settings.local.json`(Claude 훅), `.codex/hooks.json`(Codex 훅). `retire-personal`이 정리한다.
  - 실행 상태 `.local/agent-context/`: 세션 상태 `state/`, 점검 기록 `checkpoints.log`, 훅 오류 로그 `hook-errors.log`, 인덱스 캐시, 백업 `backups/`(AGENTS.local.md 백업, `retire-personal`이 옮긴 개인용 사본), 커밋 안 된 노트 백업 `note-backups/`, adopt-note 가 옮긴 사본 `adopted/`와 `adopted.json`, 마지막 정리 날짜 `last-review`.
- 인덱스는 노트가 마지막으로 바뀐 때로 최신 사본을 고른다.
  - 커밋된 노트는 그 경로를 마지막으로 바꾼 커밋의 작성 시각(author time)을 쓴다. cherry-pick·rebase 에 속지 않는다.
  - 고친 파일은 수정 시각을 쓴다.
  - 다른 사본이 거쳐 온 옛 버전과 adopt 로 옮겨 간 옛 사본은 후보에서 뺀다.
  - 최대 15줄. 나머지는 `$T index`.
- 훅: SessionStart(개인 지침·링크 복구·인덱스·알림), UserPromptSubmit·PostToolUse(도구 호출 세기. Claude 는 PostToolUseFailure 도), Stop(점검), SessionEnd(점검 없이 끝난 작업 기록). 플러그인 모양은 플러그인이 등록한다. 개인용 모양은 위 두 설정 파일에 있다.
- 훅은 켠 저장소(메인 체크아웃·worktree)에서 시작한 세션만 다룬다. 밖에서 시작한 세션은 무시한다(예: Codex 가 함께 띄우는 기억 정리 세션). 켠 저장소에서 시작해 다른 폴더로 옮긴 세션은 계속 센다.

읽히는 길:

- Claude: 메인 체크아웃 아래 worktree 는 상위 폴더의 `CLAUDE.local.md`를 자동으로 읽는다. `CLAUDE.md`가 없는 worktree 는 SessionStart 훅이 링크를 만들고, 그 세션에만 `AGENTS.md`를 보충한다. 밖에 있는 worktree 는 훅이 `CLAUDE.local.md` 링크를 만든다.
- Codex: `AGENTS.md`(와 `AGENTS.override.md`, 설정한 대체 파일 이름)를 읽고 `AGENTS.local.md`는 읽지 않는다. 개인 지침은 SessionStart 훅이 넣는다.
  - 훅은 Codex `/hooks`에서 하나씩 신뢰해야 돈다. 하나라도 빠지면 그 훅만 조용히 건너뛴다.
  - 플러그인 모양: 훅 정의나 플러그인 내용(스크립트 포함)이 바뀌면 다시 신뢰해야 한다. 같은 내용으로 갱신되면 그대로 돈다. `$T lint`가 갱신 뒤 안 돈 훅을 경고한다. 그래도 안 돌면 `~/.codex/config.toml`의 `[features]`에서 `hooks`가 꺼져 있지 않은지 본다.
  - 개인용 모양 확인: `~/.codex/config.toml`에 `[hooks.state."<메인>/.codex/hooks.json:<이벤트>:0:0"]`가 다섯 개(session_start, user_prompt_submit, post_tool_use, stop, session_end) 있어야 한다.

## worktree 세션의 쓰기 경계

- 일부 앱(예: Claude 데스크톱 앱)은 worktree 세션이 메인 체크아웃 파일을 Edit/Write 로 고치는 것을 막는다(권한 모드와 상관없음). Codex 샌드박스도 막을 수 있다. 우회하려고 셸로 아무 파일이나 쓰지 않는다.
- 그래서 노트는 지금 worktree 에서 고친다. 인덱스는 훅이 만든다. 개인 규칙은 `add-rule`·`local-write`로만 바꾼다(git 제외 개인 파일 하나만 쓰는 좁은 길).
- Codex 에서 `add-rule`·`local-write`·`adopt-note`가 막히면 승인(escalation)을 받거나, 메인 체크아웃에서 연 세션에서 한다.
- 스킬·훅·스크립트 원본은 `medmemara/agent-plugins` 저장소의 `plugins/issue-notes/`다. 그 저장소에서 고치고 PR 로 올린다.
  - 플러그인 캐시나 개인용 사본(`.claude/skills/`)은 원본이 아니다. 고치지 않는다.

## 시스템 자체를 고칠 때

- 스크립트를 고친 뒤 플러그인 저장소 맨 위에서 고친 사본으로 검사한다. `$T`는 설치된 스크립트라 고친 사본을 검사하지 않는다.
  - `python3 plugins/issue-notes/skills/context-maintainer/scripts/issue_notes.py selftest` (임시 폴더라 실제 파일을 안 건드린다)
  - `claude plugin validate plugins/issue-notes`
  - `sh scripts/check.sh`
  - 설치 뒤 켠 저장소에서 `$T lint`.
- 훅 목록을 바꾸면 `hooks/hooks.json`(Claude)과 `hooks/hooks.codex.json`(Codex)도 같이 고친다. `selftest`가 두 파일이 스크립트의 훅 목록과 같은지 본다.
- 스킬·지시 파일(`subagents/keeper.md`, `templates/` 포함)에 절대 경로를 쓰지 않는다. 도구는 위의 `T=` 줄, 파일은 메인 체크아웃 기준 상대 경로로 쓴다. 개인 지침 템플릿은 `{{MAIN}}`·`{{TOOL}}` 자리를, 기록 담당 지시는 `{{SKILLS}}` 자리를 쓴다. 어기면 `$T lint`가 경고한다.
- Claude 와 Codex 는 같은 스크립트를 부른다. 한쪽만 바꾸지 않는다.
- 플러그인을 바꾸면 `.codex-plugin/plugin.json`의 `version`을 올린다(무엇이 바뀌었는지 알기 쉽게). 사용자 갱신: Claude `claude plugin marketplace update agent-plugins` + `claude plugin update issue-notes@agent-plugins`, Codex `codex plugin marketplace upgrade agent-plugins`(`plugin add` 를 다시 돌리면 사용자 설정의 끔이 풀린다).
- 플러그인이 바뀌면 Codex 사용자는 `/hooks`에서 다시 신뢰해야 한다. 사용자에게 알린다. 개인용 모양에서는 훅 정의(`.codex/hooks.json`)를 바꿀 때만 다시 신뢰하면 됐다.
- 기록 담당 지시는 `subagents/keeper.md`만 고친다. 생성 파일 둘은 `$T sync-agents`(세션마다 자동)가 맞춘다.
- 모델 버전은 고정하지 않는다: Claude 는 `sonnet` 별칭, Codex 는 최신 Terra 자동 선택. effort 는 둘 다 high.
- 다시 확인할 공식 문서: Claude memory·hooks·skills·sub-agents·worktrees·model-config·plugins, Codex hooks·subagents·models·skills·plugins.
