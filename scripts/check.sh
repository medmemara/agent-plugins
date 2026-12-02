#!/bin/sh
# 저장소 전체 검사: 설치 목록·이름표 JSON, 목록과 플러그인 폴더가 맞는지, 플러그인별 자체 검사, (있으면) claude plugin validate.
# 쓰는 법: sh scripts/check.sh   (저장소 맨 위에서)
set -eu
cd "$(dirname "$0")/.."

python3 - <<'PY'
import json, pathlib, sys
root = pathlib.Path(".")
bad = []

def load(p):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        bad.append(f"{p}: JSON 오류 {e}")
        return None

for p in sorted(root.rglob("*.json")):
    if ".git" not in p.parts:
        load(p)

claude_mkt = load(root / ".claude-plugin/marketplace.json") or {}
codex_mkt = load(root / ".agents/plugins/marketplace.json") or {}
claude_names = {e.get("name"): e for e in claude_mkt.get("plugins", [])}
codex_names = {e.get("name"): e for e in codex_mkt.get("plugins", [])}
dirs = sorted(d.name for d in (root / "plugins").iterdir() if d.is_dir())

for name in dirs:
    d = root / "plugins" / name
    cm, xm = load(d / ".claude-plugin/plugin.json"), load(d / ".codex-plugin/plugin.json")
    for label, man in (("Claude", cm), ("Codex", xm)):
        if man is None:
            bad.append(f"{d}: {label} 이름표가 없다")
        elif man.get("name") != name:
            bad.append(f"{d}: {label} 이름표 name 이 폴더 이름과 다르다({man.get('name')})")
    if xm is not None and not xm.get("version"):
        bad.append(f"{d}: Codex 이름표에 version 이 없다")
    if not (root / "install" / f"{name}.md").is_file():
        bad.append(f"{name}: 에이전트용 설치 안내 install/{name}.md 가 없다")
    elif f"install/{name}.md" not in (root / "README.md").read_text(encoding="utf-8"):
        bad.append(f"{name}: README 플러그인 표에 install/{name}.md 링크가 없다")
    if name not in claude_names:
        bad.append(f"{name}: .claude-plugin/marketplace.json 에 없다")
    elif claude_names[name].get("source") != f"./plugins/{name}":
        bad.append(f"{name}: Claude 목록 source 가 ./plugins/{name} 가 아니다")
    if name not in codex_names:
        bad.append(f"{name}: .agents/plugins/marketplace.json 에 없다")
    else:
        e = codex_names[name]
        if (e.get("source") or {}).get("path") != f"./plugins/{name}":
            bad.append(f"{name}: Codex 목록 source.path 가 ./plugins/{name} 가 아니다")
        if not e.get("policy") or not e.get("category"):
            bad.append(f"{name}: Codex 목록에 policy·category 가 없다")
    for s in sorted((d / "skills").glob("*/SKILL.md")):
        head = s.read_text(encoding="utf-8").split("---")
        if len(head) < 3 or f"name: {s.parent.name}" not in head[1]:
            bad.append(f"{s}: frontmatter name 이 폴더 이름({s.parent.name})과 다르다")
for name in set(claude_names) | set(codex_names):
    if name not in dirs:
        bad.append(f"{name}: 설치 목록에 있는데 plugins/{name} 폴더가 없다")

if bad:
    print("\n".join("실패: " + b for b in bad))
    sys.exit(1)
print(f"JSON·설치 목록·이름표 통과 ({len(dirs)}개 플러그인)")
PY

# 플러그인별 자체 검사: plugins/<이름>/skills/*/scripts/*.py 중 selftest 명령이 있는 것
for f in plugins/*/skills/*/scripts/*.py; do
  [ -f "$f" ] || continue
  if grep -q '"selftest"' "$f"; then
    echo "자체 검사: $f"
    out=$(python3 "$f" selftest 2>&1) || { echo "$out" | grep -E '^FAIL|Traceback' ; echo "실패: $f selftest"; exit 1; }
    echo "$out" | tail -1
  fi
done

if command -v claude >/dev/null 2>&1; then
  for d in plugins/*/ .; do
    out=$(claude plugin validate "$d" 2>&1) || { echo "$out"; echo "실패: claude plugin validate $d"; exit 1; }
    echo "$out" | tail -1
  done
else
  echo "참고: claude CLI 가 없어 claude plugin validate 는 건너뜀"
fi
echo "모두 통과"
