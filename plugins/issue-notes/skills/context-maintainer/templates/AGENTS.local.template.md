<!--
참고용 템플릿이다. 자동으로 복사되지 않는다.
- 실제 AGENTS.local.md 는 빈 파일로 시작한다. 훅은 Active Issues 인덱스 블록만 더한다.
- 필요한 절만 골라 옮겨 쓴다. {{MAIN}}(메인 체크아웃 경로)와 {{TOOL}}(도구 링크 경로)은 직접 채운다.
- 이런 HTML 주석(관리 메모)은 Claude 컨텍스트에서 지워진다. Codex 에 넣을 때도 훅이 지운다.
- 목표 100줄 이하(경고 120, 상한 200). 구성 지도와 고치는 법: context-maintainer 스킬.
-->

# 개인 지침 (git 제외)

나만 쓰는 지침이다. 팀 규칙은 `AGENTS.md`다. 팀 파일은 바꾸기 전에 묻는다.

## 어디에 적나

- 이슈·작업별 진행 상태(확인된 사실, 배제한 가설, 남은 가설, 다음 스텝, 결정 대기) → 작업 checkout 의 `docs/issues/YYYY-MM-DD-<slug>/notes.md`. 절차: `issue-notes` 스킬.
- 매 세션 필요한 개인 규칙·로컬 함정 → 이 파일. 짧게 쓴다.
- 여러 단계 절차, 가끔만 필요한 지식 → 스킬.
- 사용자 선호·교정 → auto memory. 이 파일과 같은 내용을 두 번 쓰지 않는다.
- 팀에도 쓸모 있는 지식 → 팀 문서 또는 `AGENTS.md`. 먼저 묻는다.

## 경로와 쓰기 경계

- 메인 체크아웃: `{{MAIN}}`. 이 파일도 여기 있다.
- 도구(아래 `$T`): `{{TOOL}}` + `checkpoint`, `index`, `new-issue`, `adopt-note`, `close-issue`, `add-rule`, `lint`, `install`
- worktree 세션은 메인 체크아웃 파일을 고치지 못할 수 있다. 노트는 지금 worktree 에서 고치고, 이 파일은 `add-rule`·`local-write`로만 바꾼다.

## 자동 관리 (훅이 강제한다)

- 작업한 턴(도구 4회 이상 또는 파일 수정)은 끝내기 전에 맥락 점검을 한다. 메인 에이전트만 한다.
  - 남길 것이 있으면 기록 담당에게 맡긴다: Claude `issue-notes-keeper`(model 인자 없이), Codex `issue_notes_keeper`.
  - 남길 것이 없으면 `$T checkpoint none`. 읽기 전용이면 `$T checkpoint candidate "<요약>"`.
- 답 본문에 점검 표시나 HTML 주석을 쓰지 않는다.
- 이슈를 이어갈 때는 먼저 아래 목록에서 노트 위치를 보고 직접 읽는다. 배제한 가설은 다시 조사하지 않는다.

## 로컬 함정

- (예) 이 저장소의 테스트는 `make test` 대신 `./scripts/test.sh`로 돌린다. `make test`는 캐시를 지운다.

## Active Issues

<!-- issue-notes:index:start 훅이 자동으로 만든다. 직접 고치지 않는다. -->
- (진행 중인 이슈 없음)
<!-- issue-notes:index:end -->
