---
name: issue-notes
description: issue-notes 플러그인을 켠 저장소에서 버그 조사, 재현, 원인 분석, 여러 세션에 걸친 작업을 시작하거나 이어가거나 멈추거나 닫을 때 쓴다. 진행 상태를 docs/issues 이슈 노트에 남긴다. "이슈 노트", "조사 이어서", "배제한 가설", "원인 찾아줘", "재현", "크래시", "정리해 둬", "이어서 해" 같은 말, 또는 진행 상태를 AGENTS.md/AGENTS.local.md 에 쓰려 할 때 발동한다. Use when starting, resuming, pausing, or closing a bug investigation, reproduction, root-cause analysis, or multi-session task, or when asked for "issue notes", "continue the investigation", "ruled-out hypotheses", "where did we leave off".
---

# 이슈 노트

진행 상태는 이슈 노트(issue note)에 둔다. 지침 파일에는 진행 상황을 쓰지 않는다.
세션은 버려도 노트는 남는다.

## 위치

- 노트: 작업하는 checkout 의 `docs/issues/YYYY-MM-DD-<slug>/notes.md`. 보통은 지금 worktree 다.
  - 예: `docs/issues/2026-01-15-login-timeout/notes.md`
  - 그 작업 브랜치와 같이 커밋해도 된다. 커밋은 사용자가 요청할 때만 한다.
  - 클라우드 세션(Claude Code on the web, 프로젝트 스레드)은 예외다. 작업 공간이 끝나면 사라진다. 작업을 커밋·푸시할 때 노트도 같이 넣는다. 안 넣으면 노트가 없어진다.
  - `.local/agent-context/`나 팀 문서 폴더에 두지 않는다. git 이 빼는 곳은 브랜치와 같이 가지 못한다. 팀 문서는 오래 가는 지식 자리다.
  - 날짜는 이슈가 시작되거나 처음 알려진 날이다. 오늘 날짜가 아니다.
- 인덱스(index): 메인 체크아웃(main checkout) `AGENTS.local.md`의 `## Active Issues`. 훅이 모든 worktree 와 브랜치를 훑어 자동으로 만든다. 직접 고치지 않는다.
  - 한 줄에 제목, Status, 최신 사본 위치(파일 경로 또는 `git show <브랜치>:<경로>`)가 나온다.
  - 최신은 노트가 마지막으로 바뀐 때(작성 시각)로 고른다. 다른 사본의 옛 버전은 최신이 될 수 없다.
  - Status 가 `완료`로 시작하면 인덱스에서 빠진다. 다른 곳에 따로 열린 사본이 있으면 경고와 함께 남는다.
  - 15줄이 넘으면 나머지는 `$T index`로 본다.
- 커밋 안 된 노트는 훅이 `.local/agent-context/note-backups/`에 사본을 남긴다. worktree 를 지워도 살릴 수 있다. 클라우드 세션에서는 이 사본도 같이 사라진다.

## 누가 쓰나

- 읽기는 메인 에이전트가 직접 한다. 이슈를 이어갈 때 첫 행동은 인덱스에서 위치를 보고 노트를 읽는 것이다. 배제한 가설은 다시 조사하지 않는다.
- 쓰기(만들기·고치기·닫기)는 기록 담당(keeper)에게 맡긴다.
  - Claude: Agent 도구, subagent_type `issue-notes-keeper` (Sonnet, effort high). model 인자는 넘기지 않는다. 넘기면 그 모델로 돈다. 백그라운드로 두어도 된다.
  - Codex: 사용자 지정 에이전트 `issue_notes_keeper` (최신 Terra, effort high)를 spawn 한다.
  - 브리프: 대상 노트(지금 checkout 경로, 없으면 새 이슈 제목·시작일), 확인된 사실+근거, 배제한 가설+근거, 남은 가설, 다음 스텝·명령, 교훈 후보, 읽기 전용 여부.
  - 맡길 수 없을 때만 아래 도구와 형식으로 직접 짧게 쓴다. 설치 뒤 첫 세션이 그렇다(기록 담당을 아직 부를 수 없다).
  - 클라우드 세션도 그렇다. 사용자 폴더가 세션마다 새로 생겨서 기록 담당을 만들지 않는다.

## 다른 브랜치에 있는 노트

- 읽기: 인덱스의 파일 경로를 Read 로 열거나 `git show <브랜치>:<경로>`.
- 여기서 이어 쓰기: `$T adopt-note <slug>`로 최신 사본을 지금 checkout 으로 가져온다.
  - 커밋 안 된 원래 사본은 `.local/agent-context/adopted/`로 옮긴다. 사본이 하나만 남는다.
  - 그새 원래 사본이 바뀌었으면 옮기지 않고 알려 준다.
  - 따로 고친 다른 사본이 있으면 그 위치도 알려 준다. 그 내용은 가져오지 않으니 비교해서 합친다.
  - 커밋된 원래 브랜치에서는 그 노트를 더 고치지 않는다. 병합 때 충돌하면 최신 내용을 남긴다.
- 한 이슈의 노트는 한 번에 한 브랜치에서만 고친다. `lint`가 따로 고친 사본을 알려 준다(옛 버전 사본은 알리지 않는다).

## 도구

`T="$(git rev-parse --path-format=absolute --git-common-dir)/../.local/agent-context/issue_notes.py"`

- 이 경로는 실행 파일로 가는 링크다. 훅이 지금 쓰는 스크립트(플러그인 캐시 또는 개인용 사본)를 가리키게 맞춘다.
- 메인 체크아웃이든 worktree 든 이 줄을 그대로 쓴다.
- 명령마다 같은 줄에서 `T=...; "$T" <명령>`으로 쓴다.
- 개인 지침과 훅 안내에 이 컴퓨터의 절대 경로가 나오면 그것을 써도 된다.

이 링크가 아직 없으면(설치 직후, 훅이 한 번도 돌기 전) 스킬 폴더의 스크립트를 한 번 바로 돌린다. 그러면 링크가 생긴다.

- Claude: `"${CLAUDE_SKILL_DIR}/../context-maintainer/scripts/issue_notes.py" status`
- Codex: 이 SKILL.md 가 있는 폴더 기준 같은 상대 경로. `../context-maintainer/scripts/issue_notes.py status`

명령:

- 새 노트: `$T new-issue <slug> "<짧은 제목>" --date <시작일>` → 지금 checkout 에 뼈대를 만들고 인덱스를 고친다.
- 가져오기: `$T adopt-note <slug>`
- 닫기: `$T close-issue <slug> "<근거 한 줄>"` → Status 를 완료로 바꾼다. 노트는 그대로 남는다.
- 인덱스 보기·다시 만들기: `$T index`, 점검: `$T lint`

## 노트 형식

```markdown
# YYYY-MM-DD <짧은 제목>

> Status: 조사 중 | 수정 중 | 관측 대기 | 완료 (YYYY-MM-DD, 근거 한 줄)

## 증상 (Symptom)
## 확인된 사실 (Confirmed)      ← 사실 — 근거(`파일:줄`, 커밋, 명령 결과)
## 배제한 가설 (Ruled Out)      ← 가설 — 배제 근거. 근거 없는 배제는 쓰지 않는다
## 남은 가설 (Open)             ← 우선순위 순, 각각 "다음에 어떻게 확인할지"
## 결정 대기 (Decisions)        ← 사용자·팀이 정할 것. 없으면 지운다
## 다음 스텝 + 사용한 명령      ← 다시 돌릴 수 있게 그대로. 안전 경계도 여기에
## 관련                         ← 브랜치·PR·문서 경로
```

배제한 가설이 가장 값지다. 다음 세션이 같은 조사를 되풀이하지 않게 막는다.

노트는 커밋될 수 있다.

- 마크다운 링크는 저장소 안 파일만 가리킨다. 저장소 밖 경로는 `백틱`으로 쓴다.
- 비밀값과 개인정보는 쓰지 않는다.
- 저장소에 커밋 검사(pre-commit check)가 있으면 그 규칙도 지킨다.

## 생애 주기

1. 시작: `new-issue`.
2. 진행: 의미 있는 발견마다 노트를 고친다. 확인된 사실은 근거와 함께, 배제한 가설은 배제 근거와 함께 쓴다.
3. 멈춤·작업 전환: 떠나기 전에 남은 가설과 다음 스텝을 새로 쓴다. 다음 세션이 말 없이 이어갈 수 있어야 한다.
4. 재개: 새 세션의 첫 행동은 노트 읽기다. 다른 브랜치에 있으면 위 절차를 따른다.
5. 닫기: 근거가 있을 때만 `close-issue`. 오래 갈 교훈은 먼저 옮긴다.
   - 개인 교훈 → `$T add-rule`, 스킬, 또는 auto memory.
   - 팀에도 쓸모 있는 지식 → 팀 문서 또는 `AGENTS.md`. 팀에 보이는 변경이라 먼저 사용자에게 묻는다.

## 규칙

- 지침 파일에 진행 상황, 체크리스트, todo 를 쓰지 않는다.
- 명령과 쿼리는 다시 돌릴 수 있게 그대로 적는다.
- live 수치에는 날짜와 출처를 붙인다. 오래 가는 사실처럼 쓰지 않는다.
- 읽기 전용·리뷰 전용 요청이면 파일을 만들거나 고치지 않는다. `context update candidate`만 보고한다.
- 외부 서비스(이슈 트래커, 메신저, 문서 도구)에 쓰는 일은 노트에 초안만 두고, 명시 요청이 있을 때만 올린다.
- 턴 끝 맥락 점검(`$T checkpoint ...` 또는 기록 담당 위임)은 `context-maintainer` 스킬을 따른다. 답 본문에 표시를 쓰지 않는다.
