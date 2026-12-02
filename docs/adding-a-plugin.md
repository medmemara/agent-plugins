# 플러그인 더하기

이 저장소에 Claude Code 와 Codex 가 같이 쓰는 플러그인을 더하는 법이다.
본보기는 [plugins/issue-notes](../plugins/issue-notes/)다.

## 1. 폴더 모양

```text
plugins/<이름>/
  .claude-plugin/plugin.json        Claude Code 이름표(manifest)
  .codex-plugin/plugin.json         Codex 이름표
  skills/<스킬>/SKILL.md            두 도구가 같이 쓰는 스킬
  skills/<스킬>/agents/openai.yaml  Codex 표시 정보(선택)
  hooks/hooks.json                  Claude 훅(선택)
  hooks/hooks.codex.json            Codex 훅(선택)
  README.md                         설치·켜기·지우기(사람용)
install/<이름>.md                   에이전트용 설치 안내(저장소 맨 위 install/ 폴더)
```

- 폴더 이름과 두 이름표의 `name`은 같아야 한다. `scripts/check.sh`가 본다.
- 에이전트용 설치 안내는 플러그인 폴더 밖(`install/`)에 둔다. 플러그인 폴더 안 파일이 바뀌면 Codex 사용자가 훅을 다시 신뢰해야 하기 때문이다. 쓰는 법은 6단계 끝에 있다.

## 2. Claude Code 이름표

`plugins/<이름>/.claude-plugin/plugin.json`:

```json
{
  "name": "<이름>",
  "description": "<한 줄 설명>",
  "author": { "name": "medmemara", "url": "https://github.com/medmemara" },
  "homepage": "https://github.com/medmemara/agent-plugins/tree/main/plugins/<이름>",
  "repository": "https://github.com/medmemara/agent-plugins",
  "license": "MIT"
}
```

- Claude Code 는 `skills/`와 `hooks/hooks.json`을 기본 위치에서 찾는다. 이름표에 따로 적지 않는다.

## 3. Codex 이름표

`plugins/<이름>/.codex-plugin/plugin.json`:

```json
{
  "name": "<이름>",
  "version": "0.1.0",
  "description": "<한 줄 설명>",
  "author": { "name": "medmemara", "url": "https://github.com/medmemara" },
  "license": "MIT",
  "interface": {
    "category": "Productivity",
    "displayName": "<보이는 이름>",
    "developerName": "medmemara",
    "websiteURL": "https://github.com/medmemara/agent-plugins/tree/main/plugins/<이름>"
  },
  "skills": "./skills/",
  "hooks": "./hooks/hooks.codex.json"
}
```

- `version`은 꼭 쓴다. `scripts/check.sh`가 본다.
- `skills`는 스킬 폴더를 가리킨다.
- `hooks`는 훅이 있을 때만 쓴다.

## 4. 스킬

- `skills/<스킬>/SKILL.md` 하나를 두 도구가 같이 쓴다.
- frontmatter 의 `name`은 폴더 이름과 같게 쓴다. `description`에는 언제 쓰는지와 발동할 말을 적는다.
- Claude 에서는 `<플러그인>:<스킬>`로 보인다.
- 스킬 폴더 안 파일을 부를 때:
  - Claude: `${CLAUDE_SKILL_DIR}`가 그 스킬 폴더다.
  - Codex: `SKILL.md`가 있는 폴더 기준 상대 경로로 쓴다.
- Codex 표시 정보는 `skills/<스킬>/agents/openai.yaml`에 둔다(선택).

```yaml
interface:
  display_name: "<보이는 이름>"
  short_description: "<짧은 설명>"
  default_prompt: "Use $<스킬> to ..."

policy:
  allow_implicit_invocation: true
```

## 5. 훅 (선택)

- 훅 파일은 도구마다 따로 둔다. 이벤트 목록과 필드가 조금 다르다. Claude 는 `hooks/hooks.json`, Codex 는 이름표의 `hooks`가 가리키는 파일이다.
- 훅 명령은 `${CLAUDE_PLUGIN_ROOT}`로 플러그인 폴더를 가리킨다. issue-notes 는 두 파일 모두 이렇게 쓴다.
- 훅이 실패해도 세션을 막지 않게 한다. `timeout`을 두고 명령 끝에 `|| true`를 붙인다.
- 파일을 쓰는 훅은 저장소마다 켜는 모양으로 만든다. 켜지 않은 저장소에서는 아무것도 하지 않는다.
  - 사용자 범위에서는 끄고, 저장소 설정으로 켜게 안내한다. Claude 는 `.claude/settings.json`(또는 `.claude/settings.local.json`)의 `enabledPlugins`, Codex 는 `.codex/config.toml`의 `[plugins."<이름>@agent-plugins"] enabled = true`. 그러면 다른 저장소에는 스킬도 안 실린다.
  - 사용자 범위를 켜 둔 사람도 있으니 스크립트도 저장소 설정을 확인한다. issue-notes 스크립트의 `plugin_switch`가 본보기다.
  - Codex 켜기를 커밋하면, 이 설치 목록을 추가한 팀원은 그 저장소에서 `marketplace upgrade`를 돌릴 때 플러그인이 깔리고 켜진다(Codex 공식 동작). 플러그인 README 에 적는다.
  - Codex 는 신뢰(trust)한 프로젝트에서만 저장소 설정을 읽는다.
- Codex 는 플러그인 훅을 `/hooks`에서 신뢰해야 돌린다. 훅 정의나 플러그인 내용이 바뀌면 다시 신뢰해야 한다(그 전에는 조용히 건너뛴다). 플러그인 README 에 적는다.

## 6. 설치 목록에 더하기

`.claude-plugin/marketplace.json`의 `plugins`에 더한다:

```json
{
  "name": "<이름>",
  "source": "./plugins/<이름>",
  "description": "<한 줄 설명>",
  "category": "development"
}
```

`.agents/plugins/marketplace.json`의 `plugins`에 더한다. Codex 에서 `policy`·`category`는 선택이지만, 이 저장소는 모두 넣는다(`scripts/check.sh`가 확인한다):

```json
{
  "name": "<이름>",
  "source": { "source": "local", "path": "./plugins/<이름>" },
  "policy": { "installation": "AVAILABLE", "authentication": "ON_INSTALL" },
  "category": "Productivity"
}
```

맨 위 [README](../README.md)의 플러그인 표에도 한 줄 더한다. "에이전트용 설치 안내" 칸에는 `install/<이름>.md`를 건다.

에이전트용 설치 안내 `install/<이름>.md`를 쓴다. 사용자가 "이 저장소를 읽고 <이름> 플러그인을 설치해 줘"라고 하면 에이전트가 이 파일만 따른다. [install/issue-notes.md](../install/issue-notes.md)가 본보기다.

- 이 플러그인만 다룬다고 맨 위에 적는다.
- 위에서부터 따라 하는 단계로 쓴다: 확인 → (켜기가 필요하면) 저장소 켜기 → 도구별 설치 → 확인 명령 → 사용자가 할 일 → 보고.
- 사용자가 골라야 하는 곳(팀에 커밋할지, 어느 도구에 깔지)은 "묻는다"고 적고, 고르기 전에는 파일을 만들지 않게 한다.
- 에이전트가 대신 하면 안 되는 일(신뢰 설정, `/hooks` 신뢰 같은 보안 확인)은 "사용자가 할 일"로 따로 적는다.
- 기존 설정 파일은 덮어쓰지 않고 합치는 명령을 준다.

## 7. 검사

저장소 맨 위에서 돌린다.

```sh
sh scripts/check.sh
claude plugin validate plugins/<이름>
```

- `scripts/check.sh`가 보는 것:
  - JSON 문법, 두 설치 목록과 플러그인 폴더가 맞는지, 이름표의 `name`과 `version`.
  - 스킬 frontmatter 의 `name`이 폴더 이름과 같은지.
  - `skills/*/scripts/*.py` 중 `selftest` 명령이 있는 스크립트의 자체 검사.
  - `claude` CLI 가 있으면 플러그인마다, 그리고 설치 목록(`.`)에 `claude plugin validate`.
- 자체 검사를 넣으려면 스크립트에 `selftest` 명령을 만든다. 실제 파일을 건드리지 않게 임시 폴더에서 돌린다. issue-notes 가 본보기다.

## 8. 내 컴퓨터에서 시험

저장소 맨 위에서 이 폴더를 설치 목록으로 더한다.

```sh
claude plugin marketplace add ./
claude plugin install <이름>@agent-plugins --scope user

codex plugin marketplace add ./
codex plugin add <이름>@agent-plugins
```

- GitHub 에서 받은 `agent-plugins` 목록이 이미 있으면 이름이 겹친다. 시험 전에 그 목록을 빼고, 끝나면 다시 더한다.
- 고친 뒤 다시 시험: Claude 는 `claude plugin update <플러그인>@agent-plugins`(목록 갱신만으로는 설치본이 안 바뀐다) 뒤 새 세션이나 `/reload-plugins`. Codex 는 로컬 폴더 목록이면 `marketplace upgrade`가 안 되므로 `codex plugin add <플러그인>@agent-plugins`로 다시 받는다(사용자 설정 `enabled`가 `true`로 돌아간다). GitHub 목록이면 `codex plugin marketplace upgrade agent-plugins`.
- Codex: 로그인 없이 어떤 스킬이 실렸는지 보려면 아래를 돌리고 출력에서 스킬 이름을 찾는다.

```sh
codex debug prompt-input
```

- 저장소마다 켜는 플러그인이면 시험할 저장소에서 먼저 켠다. 방법은 맨 위 [README](../README.md#저장소마다-켜기)에 있다.

## 9. 고친 뒤

- `.codex-plugin/plugin.json`의 `version`을 올린다.
- 훅이 있으면 Codex 사용자에게 `/hooks`에서 다시 신뢰하라고 알린다.
