# 단독 스킬

플러그인 없이 쓰는 스킬(standalone skill)을 둔다.
훅이나 서브에이전트 없이 `SKILL.md`만으로 되는 것이 여기 온다.

지금은 없다.

## 모양

```text
skills/<이름>/SKILL.md
skills/<이름>/...          스크립트, 템플릿 등(선택)
```

- `SKILL.md` 맨 위 frontmatter 의 `name`은 폴더 이름과 같게 쓴다.
- `description`에는 언제 쓰는지와 발동할 말을 적는다. 두 도구 모두 이 글로 스킬을 고른다.

## 쓰는 법

폴더째 복사한다. 스크립트가 있는 스킬은 폴더 안 파일도 같이 가야 한다.

| 도구 | 이 저장소에서만 | 모든 저장소에서 |
| --- | --- | --- |
| Claude Code | `.claude/skills/<이름>/` | `~/.claude/skills/<이름>/` |
| Codex | `.agents/skills/<이름>/` | `~/.agents/skills/<이름>/` |

예:

```sh
cp -R skills/<이름> ~/.claude/skills/
cp -R skills/<이름> ~/.agents/skills/
```

여러 스킬을 같이 묶거나 훅이 필요하면 플러그인으로 만든다: [docs/adding-a-plugin.md](../docs/adding-a-plugin.md)
