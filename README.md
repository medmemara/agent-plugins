# agent-plugins

Claude Code 와 Codex 에서 같이 쓰는 플러그인(plugin)과 스킬(skill)을 모은 개인 저장소다.
한 플러그인 폴더가 두 도구의 이름표(manifest)를 같이 가진다. 스킬 파일은 두 도구가 같이 쓴다.

## English summary

A personal collection of plugins and skills that work in both Claude Code and Codex.
Each plugin folder carries a manifest for each tool and shares one `skills/` folder.
This repository is also a marketplace named `agent-plugins` for both tools.
Plugins with hooks are opt-in per repository: they do nothing until a repository's project settings enable them.
Current plugin: `issue-notes` — keeps per-issue investigation notes in `docs/issues/` and maintains personal agent context (index, turn-end checkpoint, keeper subagent).
To install with an agent, ask it: "Read https://github.com/medmemara/agent-plugins and install the <plugin> plugin in this repository." The agent follows `install/<plugin>.md` for that plugin only.
Docs are written in Korean. License: MIT.

## 에이전트에게 설치 맡기기

Claude Code 나 Codex 에게 이렇게 말하면 된다.

> https://github.com/medmemara/agent-plugins 를 읽고 issue-notes 플러그인을 이 저장소에 설치해 줘.

에이전트에게:

- 아래 표에서 사용자가 말한 플러그인을 찾고, 그 줄의 "에이전트용 설치 안내"만 위에서부터 따른다.
- 사용자가 말하지 않은 플러그인·스킬은 설치하지 않는다.
- 플러그인 이름을 말하지 않았으면 표를 보여 주고 무엇을 설치할지 묻는다.
- 웹에서 읽을 때는 요약하는 도구 말고 raw 파일을 그대로 받는다: `curl -fsSL https://raw.githubusercontent.com/medmemara/agent-plugins/main/install/<플러그인>.md`. 안내의 코드 블록은 글자 그대로 쓴다.

## 플러그인

| 이름 | 하는 일 | 에이전트용 설치 안내 | 사람용 설명 |
| --- | --- | --- | --- |
| issue-notes | 조사·작업 상태를 이슈 노트(`docs/issues/`)로 남기고, 개인 맥락(개인 지침, 진행 중 이슈 목록, 턴 끝 점검)을 관리한다. | [install/issue-notes.md](install/issue-notes.md) | [plugins/issue-notes/README.md](plugins/issue-notes/README.md) |

단독 스킬(standalone skill)은 [skills/](skills/README.md)에 둔다. 지금은 없다.

## 설치 목록(marketplace) 더하기

이 저장소가 설치 목록이다. 이름은 두 도구 모두 `agent-plugins`다.

Claude Code:

```sh
claude plugin marketplace add medmemara/agent-plugins
claude plugin install <플러그인>@agent-plugins --scope user
```

Codex:

```sh
codex plugin marketplace add medmemara/agent-plugins
codex plugin add <플러그인>@agent-plugins
```

갱신:

```sh
claude plugin marketplace update agent-plugins
claude plugin update <플러그인>@agent-plugins
codex plugin marketplace upgrade agent-plugins
```

- Claude 는 목록만 갱신하면 설치된 판이 그대로다. 그래서 `plugin update`로 플러그인도 다시 받는다.
- Codex 는 GitHub 목록의 `marketplace upgrade`가 설치된 플러그인도 새 판으로 바꾼다. `codex plugin add`를 다시 돌리지 않는다. 다시 돌리면 사용자 설정의 `enabled = false`가 `true`로 돌아간다.
Claude 는 갱신 뒤 `/reload-plugins`를 하거나 새 세션을 연다.
Codex 는 플러그인 훅이 바뀌면 `/hooks`에서 다시 신뢰(trust)한다.
플러그인마다 더 할 일이 있으면 그 플러그인 README 에 적는다.

## 저장소마다 켜기

훅(hook)이 있는 플러그인은 아무 저장소에서나 돌면 곤란하다.
그래서 이 저장소의 플러그인은 "사용자 범위로 설치하고, 사용자 범위에서는 끄고, 저장소마다 켠다"는 모양을 권한다.
그러면 켠 저장소에서만 플러그인(스킬·훅)이 실린다. 다른 저장소에서는 스킬 목록에도 안 보인다.

1. 사용자 범위(user scope)로 설치한다. 로컬 범위(`settings.local.json`)는 그 폴더에만 켜져서 다른 git worktree 에서는 꺼진다. 프로젝트 범위는 커밋하는 팀 설정(`.claude/settings.json`)을 바꾼다.
2. 사용자 범위에서는 끈다.
   - Claude: `claude plugin disable <플러그인>@agent-plugins --scope user`
   - Codex: `~/.codex/config.toml`의 `[plugins."<플러그인>@agent-plugins"]`에서 `enabled = false`
3. 쓰려는 저장소에서 도구마다 켠다. 커밋하면 팀이 같이 쓴다. 프로젝트 설정이 사용자 설정보다 앞선다.
   - Claude: `.claude/settings.json`(커밋해서 공유) 또는 `.claude/settings.local.json`(나만)

     ```json
     {
       "enabledPlugins": {
         "<플러그인>@agent-plugins": true
       }
     }
     ```

   - Codex: `.codex/config.toml`(커밋해서 공유). Codex 는 신뢰(trust)한 프로젝트에서만 이 파일을 읽는다.

     ```toml
     [plugins."<플러그인>@agent-plugins"]
     enabled = true
     ```

켜는 설정을 커밋하면 팀원에게 이렇게 된다.

- Claude: 플러그인을 설치하지 않은 사람에게는 아무 일도 없다.
- Codex: 이 설치 목록을 추가한 사람은 그 저장소에서 `codex plugin marketplace upgrade`를 돌릴 때 플러그인이 깔리고 켜진다(Codex 공식 동작, 시험으로도 확인). 목록을 추가하지 않은 사람에게는 아무 일도 없다. 원하지 않으면 목록을 뺀다: `codex plugin marketplace remove agent-plugins`.
- 그 저장소에서 Codex 쪽만 끄려면 `.codex/config.toml`에 `enabled = false`를 둔다.

## 구조

```text
.claude-plugin/marketplace.json     Claude Code 설치 목록
.agents/plugins/marketplace.json    Codex 설치 목록
plugins/<이름>/
  .claude-plugin/plugin.json        Claude Code 이름표
  .codex-plugin/plugin.json         Codex 이름표(version, skills, hooks)
  skills/<스킬>/SKILL.md            두 도구가 같이 쓰는 스킬
  hooks/                            도구별 훅 파일(선택)
  README.md                         사람용 설명
install/<이름>.md                   에이전트용 설치 안내(플러그인마다 하나)
skills/<이름>/SKILL.md              플러그인 없이 쓰는 단독 스킬
scripts/check.sh                    저장소 검사
docs/adding-a-plugin.md             플러그인 더하는 법
```

새 플러그인을 더하는 법: [docs/adding-a-plugin.md](docs/adding-a-plugin.md)

## 라이선스

MIT. [LICENSE](LICENSE)를 본다.
