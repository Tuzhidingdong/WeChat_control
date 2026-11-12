from __future__ import annotations

from pathlib import Path
import shutil


REPO_ROOT = Path(__file__).resolve().parents[1]
CANONICAL_SKILL = REPO_ROOT / ".agents" / "skills" / "wechat-control" / "SKILL.md"
COMPATIBILITY_SKILL = REPO_ROOT / "SKILL.md"
GLOBAL_SKILL_DIR = Path.home() / ".gemini" / "config" / "skills" / "wechat-control"
GLOBAL_SKILL = GLOBAL_SKILL_DIR / "SKILL.md"


def main() -> None:
    if not CANONICAL_SKILL.is_file():
        raise FileNotFoundError(f"Canonical skill not found: {CANONICAL_SKILL}")

    content = CANONICAL_SKILL.read_text(encoding="utf-8")
    targets = (COMPATIBILITY_SKILL, GLOBAL_SKILL)

    for target in targets:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content.rstrip() + "\n", encoding="utf-8")
        print(f"Synced skill: {target}")

    render_source = REPO_ROOT / "scripts" / "render_wechat.py"
    render_target = GLOBAL_SKILL_DIR / "scripts" / "render_wechat.py"
    if render_source.is_file():
        render_target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(render_source, render_target)
        print(f"Copied renderer: {render_target}")


if __name__ == "__main__":
    main()
