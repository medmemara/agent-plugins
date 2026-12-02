# issue-notes 설치 안내 (에이전트용)

사용자가 "이 저장소를 읽고 issue-notes 플러그인을 설치해 줘"라고 하면 이 안내를 위에서부터 따른다.

- 대상 저장소: 사용자가 지금 작업하는 git 저장소(세션 폴더). 다른 곳에는 켜지 않는다.
- 이 안내는 `issue-notes` 플러그인만 다룬다. 이 저장소의 다른 플러그인·스킬은 설치하지 않는다.
- 도구: 사용자가 도구를 말하지 않았으면, 이 컴퓨터에 있는 도구(Claude Code, Codex) 모두에 설치한다. 한쪽을 말했으면 그쪽만.
- 코드 블록은 블록마다 새 셸에서 돈다고 보고 쓴다. 블록마다 필요한 값을 다시 정한다. 글자 그대로 쓴다.
- `~/.codex`는 `CODEX_HOME`이 있으면 그 폴더로, `~/.claude`는 `CLAUDE_CONFIG_DIR`이 있으면 그 폴더로 읽는다.
- 사람용 자세한 설명: [plugins/issue-notes/README.md](../plugins/issue-notes/README.md)
- 끝나면 8단계처럼 보고한다.

## 1. 먼저 확인

```sh
cd "$(git rev-parse --show-toplevel)" || exit 1                  # git 저장소인가
MAIN="$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")"
test -d "$MAIN/.git" && echo "메인 체크아웃: $MAIN"              # 지원하는 모양인가
python3 --version                                                # Python 3
claude --version; codex --version < /dev/null                    # 있는 도구
```

- 하나라도 안 되면 멈추고 사용자에게 알린다.
- `$MAIN/.git` 폴더가 없으면 지원하지 않는 모양이다(bare 저장소의 worktree, `--separate-git-dir`, submodule 안). 멈춘다.

이미 설치했는지, 사용자 범위(user scope)가 켜져 있는지도 본다. 사용자 범위 스위치는 모든 저장소가 같이 쓴다.

```sh
cd ~ && claude plugin list --json        # issue-notes@agent-plugins 가 있으면 그 enabled 값 = Claude 사용자 범위 상태
grep -n -A2 'issue-notes@' "${CODEX_HOME:-$HOME/.codex}/config.toml"   # [plugins."issue-notes@agent-plugins"] 의 enabled = Codex 사용자 범위 상태
```

## 2. 켜기 모양 정하기

세션 폴더와 메인 체크아웃의 파일을 본다.

- Claude 켜기: `.claude/settings.json` 또는 `.claude/settings.local.json`의 `enabledPlugins`에 `"issue-notes@agent-plugins": true`
- Codex 켜기: `.codex/config.toml`에 `[plugins."issue-notes@agent-plugins"]`와 그 아래 `enabled = true`

| 찾은 것 | 할 일 |
| --- | --- |
| 커밋된 `.claude/settings.json`과 `.codex/config.toml` 둘 다 켬 | 켜기 모양 **A**. 켜기 파일은 건드리지 않고 3단계로 |
| 메인 체크아웃의 `.claude/settings.local.json`만 켬 | 켜기 모양 **B**. 켜기 파일은 건드리지 않고 3단계로 |
| 둘 중 하나만 커밋돼 있음 | 없는 쪽을 A 처럼 더할지 사용자에게 묻는다 |
| `issue-notes@`가 다른 모양으로 있거나 `false`로 꺼져 있음 | 바꾸지 않는다. 찾은 줄을 보여 주고 사용자에게 묻는다(누가 일부러 끈 것일 수 있다) |
| 아무것도 없음 | 아래 A·B 중 하나를 사용자가 고르게 한다 |

고르기 전에는 어떤 파일도 만들지 않는다.

- **A. 팀과 같이 쓰기 (권장)**: 켜기 설정 두 파일을 저장소에 커밋한다.
  - 팀 파일을 바꾸는 일이다. 커밋·PR 은 사용자 승인 뒤 그 저장소 규칙대로 한다. 머지되기 전에는 그 브랜치에서만 켜진다.
  - 팀원 영향: Claude 는 설치하지 않은 사람에게 아무 일도 없다. Codex 는 이 설치 목록(`agent-plugins`)을 추가한 사람이 이 저장소에서 `codex plugin marketplace upgrade`를 돌리면 설치되고 켜진다.
  - 사용자 범위가 꺼져 있든 켜져 있든 돈다.
- **B. 나만 쓰기**: 저장소에 커밋하지 않는다. 메인 체크아웃의 `.claude/settings.local.json`에만 켜기를 넣는다.
  - 두 도구 모두 사용자 범위가 켜져 있어야 돈다. 스크립트가 메인 체크아웃 설정을 보므로 이 저장소의 worktree 에서도 돈다.
  - 사용자 범위가 켜져 있으면 다른 저장소의 스킬 목록에도 이 플러그인 스킬이 보인다(훅은 거기서 아무것도 안 한다).

### A 를 고르면

세션 폴더(지금 브랜치)에 두 파일을 만들거나 합친다. 다른 설정은 그대로 둔다.

```sh
cd "$(git rev-parse --show-toplevel)" || exit 1
python3 - <<'PY' || exit 1
import json, pathlib, sys
p = pathlib.Path(".claude/settings.json")
d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
if d.get("enabledPlugins", {}).get("issue-notes@agent-plugins") is False:
    sys.exit("issue-notes 가 false 로 꺼져 있다. 바꾸지 않고 사용자에게 묻는다.")
d.setdefault("enabledPlugins", {})["issue-notes@agent-plugins"] = True
p.parent.mkdir(exist_ok=True)
p.write_text(json.dumps(d, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print("ok", p)
PY
if grep -q 'issue-notes@' .codex/config.toml 2>/dev/null; then
  echo "이미 issue-notes 설정이 있다. 덧붙이지 않고 그 줄을 사용자에게 보여 주고 묻는다."
else
  mkdir -p .codex && { [ -s .codex/config.toml ] && echo; printf '[plugins."issue-notes@agent-plugins"]\nenabled = true\n'; } >> .codex/config.toml && echo "ok .codex/config.toml"
fi
```

- `.codex/`가 git 에서 무시되면(`git check-ignore -q .codex/config.toml`) 커밋할 때 `git add -f .codex/config.toml`로 넣는다.

### B 를 고르면

메인 체크아웃에만 넣는다. 커밋하지 않는다. git 에 올라가 있는 파일이면 쓰기 전에 멈춘다.

```sh
MAIN="$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")" && cd "${MAIN:?}" || exit 1
if git ls-files --error-unmatch .claude/settings.local.json >/dev/null 2>&1; then
  echo ".claude/settings.local.json 이 git 에 올라가 있다. 쓰지 않고 사용자에게 묻는다."; exit 1
fi
python3 - <<'PY' || exit 1
import json, pathlib, sys
p = pathlib.Path(".claude/settings.local.json")
d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
if d.get("enabledPlugins", {}).get("issue-notes@agent-plugins") is False:
    sys.exit("issue-notes 가 false 로 꺼져 있다. 바꾸지 않고 사용자에게 묻는다.")
d.setdefault("enabledPlugins", {})["issue-notes@agent-plugins"] = True
p.parent.mkdir(exist_ok=True)
p.write_text(json.dumps(d, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print("ok", p.resolve())
PY
if ! git check-ignore -q .claude/settings.local.json; then
  X="$(git rev-parse --path-format=absolute --git-common-dir)/info/exclude"
  mkdir -p "$(dirname "$X")" && echo ".claude/settings.local.json" >> "$X" && echo "ok exclude"
fi
```

## 3. 사용자 범위 정하기

사용자 범위 스위치는 모든 저장소가 같이 쓴다. 이 저장소만 보고 바꾸면 다른 저장소가 멈출 수 있다. 두 도구에 같은 규칙을 쓴다.

| 지금 상태 | A | B |
| --- | --- | --- |
| 처음 설치 | 끈다 | 켠 채로 둔다 |
| 이미 설치, 켜져 있음 | 그대로 둔다(끄면 B 로 켠 다른 저장소가 멈춘다) | 그대로 둔다 |
| 이미 설치, 꺼져 있음 | 그대로 둔다 | 켜야 돈다. "켜면 다른 저장소 스킬 목록에도 보인다"고 말하고 사용자에게 묻는다 |

## 4. Claude Code

```sh
claude plugin marketplace list                                  # agent-plugins 가 없을 때만 다음 줄
claude plugin marketplace add medmemara/agent-plugins
claude plugin install issue-notes@agent-plugins --scope user    # 이미 설치돼 있으면 건너뛴다
```

- `marketplace add`가 SSH 로 받다가 실패하면(SSH 키가 없는 컴퓨터) HTTPS 주소로 다시 더한다. 이름은 같은 `agent-plugins`다: `claude plugin marketplace add https://github.com/medmemara/agent-plugins.git`

3단계에서 정한 대로 사용자 범위를 맞춘다. 바꿀 것이 없으면 돌리지 않는다.

```sh
claude plugin disable issue-notes@agent-plugins --scope user    # 끄기로 정했을 때
claude plugin enable issue-notes@agent-plugins --scope user     # 켜기로 정했을 때
```

확인:

- 세션 폴더에서 `claude plugin list --json` → `issue-notes@agent-plugins`의 `"enabled": true`
- `cd ~ && claude plugin list --json` → 3단계에서 정한 사용자 범위와 같다(B 면 `true`가 맞다)

## 5. Codex

```sh
codex plugin marketplace list < /dev/null                       # agent-plugins 가 없을 때만 다음 줄
codex plugin marketplace add medmemara/agent-plugins < /dev/null
codex plugin add issue-notes@agent-plugins < /dev/null          # 이미 설치돼 있으면 건너뛴다
```

- `codex plugin add`는 사용자 범위를 `enabled = true`로 쓴다. 이미 설치돼 있으면 다시 돌리지 않는다(끈 설정이 켜짐으로 돌아간다).
- 3단계에서 정한 대로 `~/.codex/config.toml`의 `[plugins."issue-notes@agent-plugins"]` 표 바로 아래 `enabled` 한 줄만 `true`/`false`로 맞춘다. 다른 표는 건드리지 않는다.
- Codex 는 신뢰(trust)한 프로젝트에서만 저장소 설정을 읽는다. `~/.codex/config.toml`에 `[projects."<메인 체크아웃 경로>"]`과 `trust_level = "trusted"`가 없으면 6단계에서 사용자가 신뢰하게 안내한다. 에이전트가 신뢰 설정을 대신 쓰지 않는다.

확인(신뢰된 뒤에만 된다. 아직이면 건너뛰고 보고에 적는다):

- 세션 폴더에서 `codex debug prompt-input hi < /dev/null | grep -c 'issue-notes:context-maintainer'`가 1 이상
- 사용자 범위를 껐으면 `cd ~`에서 같은 명령이 0. 켜 두었으면(B) 1 이 맞다

### 이 저장소에서만 일하는지 확인

사용자 범위를 켜 두면(B) 위 확인은 "플러그인이 실렸다"까지만 보여 준다. 훅과 도구가 이 저장소에서만 일하는지는 플러그인 스크립트로 본다. 이 명령은 첫 세션이 만들 실행 폴더(`.local/agent-context/`)를 미리 만든다.

```sh
P="$(ls -t "${CLAUDE_CONFIG_DIR:-$HOME/.claude}"/plugins/cache/agent-plugins/issue-notes/*/skills/context-maintainer/scripts/issue_notes.py \
      "${CODEX_HOME:-$HOME/.codex}"/plugins/cache/agent-plugins/issue-notes/*/skills/context-maintainer/scripts/issue_notes.py 2>/dev/null | head -1)"
cd "$(git rev-parse --show-toplevel)" && python3 "${P:?}" lint     # 점검 결과가 나온다(첫 세션 전에는 '인덱스 블록이 없다' 경고가 정상)
cd ~ && python3 "${P:?}" lint                                       # "켠 저장소 안에서 실행해야 한다"가 나와야 한다
```

## 6. 사용자가 할 일 (에이전트가 대신 하지 않는다)

사용자에게 그대로 알려 준다.

1. Codex 를 쓰면 저장소 폴더에서 `codex`를 연다.
   - 폴더를 신뢰할지 물으면 신뢰한다.
   - `/hooks`를 열고 `issue-notes` 훅 5개(SessionStart, UserPromptSubmit, PostToolUse, Stop, SessionEnd)를 모두 믿음으로 한다. 시작할 때 "Hooks need review"가 뜨면 거기서 해도 된다. Codex 는 믿지 않은 플러그인 훅을 조용히 건너뛴다.
   - 그 세션을 닫고 새로 연다. 짧은 일 하나를 시키고 `/exit`로 닫는다.
2. Claude·Codex 모두 새 세션을 연다. 지금 세션에는 바로 적용되지 않는다.
3. 첫 세션에는 기록 담당 서브에이전트가 아직 없다. 세션 시작 훅이 만든다. 다음 세션부터 쓴다.

## 7. 예전 개인용 사본이 있으면

저장소의 `.claude/skills/`에 이 플러그인 스킬의 사본(이름이 다른 예전 사본 포함)이나, `.claude/settings.local.json`·`.codex/hooks.json`에 예전 개인용 훅이 있으면 플러그인과 겹친다(훅이 두 번 돈다).

- 사용자에게 먼저 묻는다.
- 두 도구 설치와 6단계가 끝난 뒤 `retire-personal`로 옮긴다. 지우지 않고 백업 폴더로 옮긴다.
- 방법: 플러그인 README 의 "개인용 사본에서 옮기기".

## 8. 보고

- 바꾼 파일(절대 경로)과 바꾼 내용, 사용자 범위를 어떻게 두었는지
- 돌린 명령과 결과(4·5단계 확인 포함)
- 사용자가 할 일(6단계)과 확인하지 못한 것
- 첫 세션에 플러그인이 만들 파일(아래 "알아 둘 것")

## 알아 둘 것

플러그인은 켠 저장소에서 첫 세션 때 아래를 만든다. 모두 커밋되지 않는다.

- 메인 체크아웃 `AGENTS.local.md`: 이미 있으면 덮어쓰지 않고 진행 중 이슈 목록 블록만 더한다. 없으면 빈 파일로 시작한다.
- 메인 체크아웃 `CLAUDE.local.md`(`AGENTS.local.md`로 가는 링크): 없을 때만 만든다.
- 메인 체크아웃 `CLAUDE.md`(`AGENTS.md`로 가는 로컬 링크): `AGENTS.md`가 있고 `CLAUDE.md`가 없을 때만 만든다.
- 메인 체크아웃 `.local/agent-context/`: 실행 기록, 백업, 도구 링크.
- `.git/info/exclude`: 위 파일들을 git 에서 빼는 줄.
- 기록 담당 정의 `~/.claude/agents/issue-notes-keeper.md`, `~/.codex/agents/issue_notes_keeper.toml`: 사용자 폴더라 다른 저장소의 에이전트 목록에도 보인다.

갱신·지우기는 플러그인 README 의 "갱신", "지우기"를 따른다.
