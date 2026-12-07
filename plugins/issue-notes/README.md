# issue-notes 플러그인

Claude Code 와 Codex 에서 같이 쓰는 플러그인이다.
조사·작업 상태를 이슈 노트(issue note)로 남긴다.
매 세션 읽는 개인 지침과 진행 중 이슈 목록도 관리한다.

## 하는 일

- 이슈 노트: 진행 상태를 작업 중인 checkout 의 `docs/issues/YYYY-MM-DD-<slug>/notes.md`에 남긴다. 작업 브랜치와 같이 커밋해도 된다.
- 개인 인덱스(personal index): 메인 체크아웃(main checkout)의 `AGENTS.local.md`에 진행 중 이슈 목록(Active Issues)을 만든다. 훅이 모든 worktree 와 브랜치를 훑어서 만든다.
- 턴 끝 맥락 점검(context checkpoint): 작업한 턴이 끝나기 전에 남길 것이 있는지 훅이 묻는다.
- 기록 담당(keeper) 서브에이전트: 노트와 개인 규칙 쓰기를 맡는다. Claude 는 `issue-notes-keeper`, Codex 는 `issue_notes_keeper`.

스킬은 두 개다.

- `issue-notes`: 이슈 노트를 읽고 쓰는 절차. [SKILL.md](skills/issue-notes/SKILL.md)
- `context-maintainer`: 개인 맥락을 관리하는 절차와 구성 지도. [SKILL.md](skills/context-maintainer/SKILL.md)

Claude 에서는 `issue-notes:issue-notes`, `issue-notes:context-maintainer`로 보인다.

필요한 것: `git`, `python3`(표준 라이브러리만 쓴다). macOS 와 Linux 에서 돈다.

## 켜기 (중요)

설치만으로는 일하지 않는다.
저장소의 프로젝트 설정이 이 플러그인을 켠 곳에서만 일한다.
다른 곳에서는 훅이 아무것도 하지 않는다. 파일도 쓰지 않는다. 도구 명령(`status` 등)도 멈춘다.

저장소마다 도구별 설정 하나로 켠다. 커밋하면 팀이 같이 쓴다. 설치는 사람마다 고른다.

Claude Code: `.claude/settings.json`(커밋해서 공유) 또는 `.claude/settings.local.json`(나만)

```json
{
  "enabledPlugins": {
    "issue-notes@agent-plugins": true
  }
}
```

Codex: `.codex/config.toml`(커밋해서 공유)

```toml
[plugins."issue-notes@agent-plugins"]
enabled = true
```

- 두 도구 모두 사용자 범위에서는 꺼 둔다(아래 설치 단계). 그러면 켠 저장소에서만 스킬과 훅이 실린다. 다른 저장소에서는 스킬 목록에도 안 보인다. 프로젝트 설정이 사용자 설정보다 앞선다.
- Codex 는 신뢰(trust)한 프로젝트에서만 `.codex/config.toml`을 읽는다. 메인 체크아웃을 신뢰하면 그 git worktree 도 같이 신뢰된다(worktree 를 따로 '안 믿음'으로 두면 그것이 먼저다).
- Codex 켜기를 커밋하면, 이 설치 목록을 추가한 팀원은 그 저장소에서 `codex plugin marketplace upgrade`를 돌릴 때 플러그인이 깔리고 켜진다(Codex 공식 동작, 시험으로도 확인). 목록을 추가하지 않은 사람에게는 아무 일도 없다. Claude 켜기는 설치하지 않은 사람에게 아무 일도 하지 않는다.
- 그 저장소에서 Codex 쪽만 끄려면 `.codex/config.toml`에 `enabled = false`를 둔다.
- Codex 를 사용자 범위에서 켜 둔 사람은, `.codex/config.toml`이 없는 저장소에서 Claude 켜기 설정을 대신 보고 일한다(예전 안내와 맞춘다).
- worktree 는 다른 폴더다. git 이 무시하는 파일(`.claude/settings.local.json`)은 새 worktree 에 없을 수 있다. worktree 에서도 확실히 켜려면 켜는 설정을 커밋한다. 켜는 설정이 없는 옛 브랜치의 worktree 에서는 꺼진다.

## Claude Code 에 설치

```sh
claude plugin marketplace add medmemara/agent-plugins
claude plugin install issue-notes@agent-plugins --scope user
```

- 사용자 범위(`--scope user`)로 설치한다. 로컬 범위(local scope)는 그 폴더의 `.claude/settings.local.json`에만 켜서 다른 worktree 에서는 꺼진다. 프로젝트 범위(project scope)는 커밋하는 팀 설정을 바꾼다. 켜기는 아래처럼 저장소 설정으로 한다.
- 권장: 사용자 범위에서는 끈다. 그러면 다른 저장소에서는 플러그인이 아예 실리지 않는다. 켜 두어도 다른 저장소에서는 아무것도 하지 않지만, 훅이 도구를 쓸 때마다 잠깐(수십 ms) 돈다. 프로젝트 설정이 사용자 설정보다 앞서므로, 위에서 켠 저장소에서는 켜진다.

```sh
claude plugin disable issue-notes@agent-plugins --scope user
```

- 세션 안에서는 `/plugin`으로도 설치할 수 있다.

## Codex 에 설치

```sh
codex plugin marketplace add medmemara/agent-plugins
codex plugin add issue-notes@agent-plugins
```

1. 사용자 범위에서는 끈다(권장). 설치하면 켜지므로 `~/.codex/config.toml`에서 `false`로 바꾼다. 그러면 위에서 켠 저장소에서만 실린다.

   ```toml
   [plugins."issue-notes@agent-plugins"]
   enabled = false
   ```

2. 켠 저장소(Codex 가 신뢰한 프로젝트)에서 새 세션을 연다.
3. `/hooks`를 열고 이 플러그인의 훅 5개(SessionStart, UserPromptSubmit, PostToolUse, Stop, SessionEnd)를 모두 신뢰(trust)한다. Codex 는 신뢰하지 않은 플러그인 훅을 조용히 건너뛴다.
4. 그래도 훅이 안 돌면 `~/.codex/config.toml`의 `[features]`에서 `hooks`가 꺼져 있지 않은지 본다(`hooks = true`). 예전의 `plugin_hooks` 설정은 지금 Codex 에 없다.

## 클라우드 세션 (Claude Code on the web, 프로젝트 스레드)

클라우드 세션은 내 컴퓨터의 설치를 쓰지 않는다. 저장소 설정(`enabledPlugins`)만으로는 실리지 않는다.

1. 이 저장소를 claude.ai 의 [Customize > Plugins](https://claude.ai/customize/plugins)에 목록(marketplace)으로 더하고 `issue-notes`를 켠다. 그러면 클라우드 세션이 시작할 때 받아 온다.
2. 켜기는 로컬과 같다. 저장소의 `.claude/settings.json`(커밋한 것)이 켠 곳에서만 일한다.

클라우드에서 다른 점(`CLAUDE_CODE_REMOTE=true`와 `CLAUDE_CODE_REMOTE_ENVIRONMENT_TYPE`이 둘 다 있을 때만. 로컬 동작은 그대로):

- 프로젝트 스레드처럼 저장소 위 폴더(예: `/home/claude`)에서 시작해도 바로 아래의 켠 저장소를 찾는다. 링크로 둔 폴더는 보지 않는다.
  - 켠 저장소가 여럿이면 세션이 처음 훅을 돌릴 때 지금 폴더가 든 것을, 아니면 이름 순서로 처음 것을 고른다. 그 세션은 끝까지 그 저장소에 묶인다. 다른 켠 저장소의 노트 수정은 점검 신호로 세지 못해서 `checkpoint`로 닫는다.
- 작업 공간이 끝나면 사라진다. 그래서 세션 시작과 턴 끝 안내가 노트를 작업 브랜치에 커밋·푸시하라고 알린다.
- 기록 담당(keeper)을 만들지 않는다. 사용자 폴더가 세션마다 새로 생겨서 부를 수 없기 때문이다. 노트는 메인 에이전트가 직접 쓴다.
- `AGENTS.local.md`, `.local/agent-context/`는 그 세션에만 있다. 그래서 `add-rule`로 넣은 개인 규칙, `checkpoint candidate` 후보, 점검 없이 끝난 기록, 정리 주기는 다음 세션에 이어지지 않는다. 다음에 볼 것은 노트에 쓴다.
- 인덱스는 그 클론의 로컬 브랜치와 `origin/main`만 훑는다.
- 다른 클라우드에서 같은 동작을 원하면 `ISSUE_NOTES_CLOUD=1`을 준다(`0`이면 끈다).

## 설치 뒤 첫 세션

기록 담당 정의 파일은 SessionStart 훅이 만든다.
그런데 두 도구 모두 이 훅보다 에이전트 목록을 먼저 읽는다.
그래서 설치 뒤 첫 세션에서는 기록 담당을 아직 부를 수 없다.
턴 끝 점검 안내는 [스킬의 절차](skills/context-maintainer/SKILL.md#턴-끝-맥락-점검-stop-훅이-강제)를 한 줄로 가리킨다.
첫 세션에는 기록 담당을 다음 세션부터 쓸 수 있다는 안내가 덧붙는다.

## 갱신

Claude Code:

```sh
claude plugin marketplace update agent-plugins
claude plugin update issue-notes@agent-plugins
```

목록 갱신(`marketplace update`)만으로는 설치된 판이 바뀌지 않는다. 그다음 `/reload-plugins`를 하거나 새 세션을 연다.

Codex:

```sh
codex plugin marketplace upgrade agent-plugins
```

- GitHub 목록의 `marketplace upgrade`가 설치된 플러그인도 새 판으로 바꾼다.
- `codex plugin add`는 다시 돌리지 않는다. 다시 돌리면 `~/.codex/config.toml`의 `enabled = false`가 `true`로 돌아간다(그러면 다시 `false`로 바꾼다).
- 갱신으로 훅 정의나 플러그인 내용(스크립트 포함)이 바뀌면 `/hooks`에서 훅을 다시 신뢰한다. 그 전에는 Codex 가 그 훅을 조용히 건너뛴다. `lint`가 '바뀐 뒤 아직 안 돈 훅'을 알려 준다.

## 알려진 한계

훅은 도구가 넘겨 주는 것만 볼 수 있다. 그래서 턴 끝 점검은 어림값이다.

- Codex 는 셸 명령 결과를 글자로만 준다(종료 코드 없음). 그래서 일반 셸 명령의 실패는 세지 못한다. 이 플러그인의 명령은 성공 표시(`점검 기록:`, `(완료: <명령>)`)로 성공을 알린다.
- 셸로 파일을 고치면(예: `sed -i`) 파일 수정으로 세지 않는다. 도구 호출 횟수로만 센다.
- 점검 신호(`checkpoint`, 기록 담당 위임, 노트 쓰기)는 턴 안 어디에서 나와도 그 턴을 닫는다. 신호 뒤에 한 일까지 확인하지는 않는다.
- 하위 에이전트의 도구 호출이 부모 턴에 섞여 세질 수 있다.
- 늦게 끝난 셸 명령의 결과가 다음 턴에 도착하면 그 턴에 세질 수 있다.
- 처음 인덱스를 만들 때 브랜치·worktree 가 아주 많으면 세션 시작 훅이 오래 걸릴 수 있다(제한 20초). 다음부터는 캐시를 쓴다.

## 지원하지 않는 저장소 모양

메인 체크아웃은 git 공통 폴더(`.git`)의 상위 폴더로 찾는다. 그래서 아래 모양은 지원하지 않는다. 훅은 아무것도 하지 않고, 명령은 "켠 저장소 안에서 실행해야 한다"고 멈춘다.

- bare 저장소 + worktree
- `git init --separate-git-dir` 로 만든 저장소
- 하위 모듈(submodule) 안

## 지우기

```sh
claude plugin uninstall issue-notes@agent-plugins
codex plugin remove issue-notes@agent-plugins
```

기록 담당 파일은 사용자 폴더에 남는다. 다른 프로젝트에도 보이니 같이 지운다. 이 플러그인이 만든 파일("자동 생성 파일" 표시가 있는 것)만 지운다. 같은 이름으로 직접 쓴 파일은 남는다.

```sh
for f in "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/agents/issue-notes-keeper.md" "${CODEX_HOME:-$HOME/.codex}/agents/issue_notes_keeper.toml"; do grep -q '자동 생성 파일' "$f" 2>/dev/null && rm -f "$f"; done
```

저장소 안의 `.local/agent-context/`(실행 기록)는 지우기 전에 안을 본다. `note-backups/`(커밋 안 한 노트 백업, 지운 worktree 의 노트가 여기에만 있을 수 있다), `adopted/`(adopt-note 가 옮긴 사본), `backups/`(개인 지침·훅 설정 백업)에 남길 것이 없으면 지운다.
`AGENTS.local.md`는 내 지침이라 남는다. 필요 없으면 자동 인덱스 블록만 지운다.

## 내 컴퓨터에 쓰는 파일

켠 저장소에서만 쓴다. 모두 커밋되지 않는다.

- 메인 체크아웃 `AGENTS.local.md`: 개인 규칙 + 자동 인덱스. 없으면 빈 파일로 만들고 인덱스 블록만 넣는다. 참고 템플릿([templates/AGENTS.local.template.md](skills/context-maintainer/templates/AGENTS.local.template.md))의 위치는 한 번 알려 준다.
- 메인 체크아웃 `CLAUDE.local.md`: `AGENTS.local.md`로 가는 링크. `CLAUDE.local.md`가 없을 때만 만든다.
- 메인 체크아웃 `CLAUDE.md`: `AGENTS.md`로 가는 로컬 링크. `AGENTS.md`가 있고 `CLAUDE.md`가 없을 때만 만든다.
- 메인 체크아웃 `.local/agent-context/`: 실행 상태, 로그, 백업. 고정 링크 두 개도 둔다.
  - `issue_notes.py`: 지금 설치된 스크립트로 가는 링크. 스킬은 이 링크로 도구를 부른다.
  - `skills`: 지금 설치된 플러그인 스킬 폴더로 가는 링크.
- `.git/info/exclude`: 위 파일들을 git 에서 뺀다. 모든 worktree 가 이 설정을 같이 쓴다.
- 기록 담당 정의(세션마다 다시 맞춘다): `~/.claude/agents/issue-notes-keeper.md`, `~/.codex/agents/issue_notes_keeper.toml`. `CLAUDE_CONFIG_DIR`·`CODEX_HOME`을 쓰면 그 아래에 만든다.

worktree 마다 따로 설치하지 않는다.
Claude 앱 worktree(`.claude/worktrees/`), Codex 앱 worktree(`~/.codex/worktrees/`), 손으로 만든 `git worktree add` 모두에서 돈다.

## 이미 있는 `*.local.md` 지키기

- `AGENTS.local.md`가 이미 있으면 절대 덮어쓰지 않는다. 훅은 아래 두 표시 사이의 자동 인덱스 블록만 고친다.

  ```text
  <!-- issue-notes:index:start ... -->
  <!-- issue-notes:index:end -->
  ```

- 처음에는 `.local/agent-context/backups/`에 백업을 만든다. 그다음 파일 끝에 `## Active Issues`와 블록을 붙인다.
- `AGENTS.local.md`가 심볼릭 링크(symlink)면 아무것도 쓰지 않는다.
- `CLAUDE.local.md`가 이미 있으면(내가 직접 쓰는 파일) 그대로 둔다. 대신 Claude 세션 시작 때 훅이 `AGENTS.local.md` 내용을 넣어 준다.
- 템플릿은 참고용이다. 자동으로 복사하지 않는다.

## 개인용 사본에서 옮기기

플러그인 전에 개인용 사본(personal copy)으로 쓰던 사람만 한다.
개인용 사본은 스킬을 저장소의 `.claude/skills/`에 복사하고, 훅을 `.claude/settings.local.json`과 `.codex/hooks.json`에 둔 모양이다.

1. Claude Code 와 Codex 양쪽에 플러그인을 설치하고 저장소에서 켠다.
2. Codex 에서 `/hooks`를 열어 이 플러그인 훅 5개를 모두 신뢰한다. 그리고 각 훅이 지금 버전으로 한 번씩 돌게 한다(새 세션에서 한 턴 작업하고 끝낸다).
3. 저장소에서 한 번 돌린다.

```sh
T="$(git rev-parse --path-format=absolute --git-common-dir)/../.local/agent-context/issue_notes.py"; "$T" retire-personal
```

- 1·2가 덜 됐으면 아무것도 옮기지 않고 무엇이 남았는지 알려 준다.
- 한 도구만 쓰면 `--force`를 붙인다.
- 링크가 아직 없으면 저장소에서 새 세션을 한 번 연 뒤 돌린다. 훅이 링크를 만든다.

옛 설치의 이름이 다르면 옵션으로 알려 준다.

| 옵션 | 뜻 |
| --- | --- |
| `--legacy-skill 옛이름[=새이름]` | 옛 스킬 폴더 이름. `=새이름`을 붙이면 `AGENTS.local.md` 속 옛 스킬 이름도 바꾼다. 여러 번 쓸 수 있다 |
| `--legacy-script FILE` | 옛 스크립트 파일 이름 |
| `--legacy-keeper NAME` | 옛 기록 담당 이름. Codex 이름은 `-` 대신 `_`로 바꾼 것으로 본다 |
| `--legacy-index PREFIX` | 옛 인덱스 표시의 앞글자(`<!-- PREFIX:index:start`) |

`retire-personal`이 하는 일:

- 개인용 훅, 스킬 사본, 기록 담당 파일을 `.local/agent-context/backups/personal-<시각>/`로 옮긴다. 지우지 않는다.
- `AGENTS.local.md`의 옛 도구 경로, 기록 담당 이름, 인덱스 표시(와 `=새이름`을 준 스킬 이름)를 새 것으로 바꾸고 인덱스를 다시 만든다. 바꾸기 전에 백업한다. 남은 옛 스킬 이름은 알려 준다.

주의: 이름이 다른 옛 훅(`--legacy-script`)은 `retire-personal`을 돌리기 전까지 플러그인 훅과 같이 돈다(점검을 두 번 물을 수 있다). 설치한 뒤 되도록 빨리 돌린다.

그 전에도 Claude 플러그인의 SessionStart 훅은 개인용 사본 모양의 Claude 훅(`…/context-maintainer/scripts/issue_notes.py hook claude`)을 치운다(두 번 돌지 않게). 이름만 같은 다른 스크립트의 훅은 건드리지 않고, 고치기 전에 원본을 백업 폴더에 남긴다. 개인용 Codex 훅은 자동으로 지우지 않는다. Codex 는 바뀐 플러그인 훅을 다시 신뢰받기 전까지 건너뛰어서, 지우면 훅이 하나도 안 남을 수 있기 때문이다. `retire-personal`이 다섯 훅이 지금 판으로 돈 것을 확인한 뒤 옮긴다. 지우기 전에 원본 훅 설정을 백업 폴더(`hook-configs/`)에 남긴다.

## 고치는 사람에게

1. 이 저장소의 `plugins/issue-notes/` 아래 파일을 고친다. 플러그인 캐시나 개인용 사본은 고치지 않는다.
2. 저장소 맨 위에서 검사한다.

   ```sh
   python3 plugins/issue-notes/skills/context-maintainer/scripts/issue_notes.py selftest
   claude plugin validate plugins/issue-notes
   sh scripts/check.sh
   ```

   - `sh scripts/check.sh`도 `selftest`와 `claude plugin validate`를 같이 돌린다.
   - `selftest`는 임시 폴더에서 돈다. 실제 파일을 건드리지 않는다.
   - `selftest`는 `hooks/hooks.json`·`hooks/hooks.codex.json`이 스크립트의 훅 목록과 같은지도 본다. 훅 목록을 바꾸면 두 파일도 같이 고친다.
   - 훅은 작은 입구 `scripts/hook.py`를 부른다. 이 저장소가 켰을 수 있을 때만 `issue_notes.py`를 모듈로 불러 처리한다(켜지 않은 저장소에서는 큰 스크립트를 읽지 않고 끝낸다).

3. `.codex-plugin/plugin.json`의 `version`을 올린다. 무엇이 바뀌었는지 알기 쉽게 하려는 것이다. 사용자는 갱신 때 `codex plugin marketplace upgrade agent-plugins`를 돌린다.
4. Codex 사용자는 갱신 뒤 `/hooks`에서 다시 신뢰해야 한다. 바뀐 내용과 같이 알린다.
