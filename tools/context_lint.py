"""Check the repository's measured instruction budget and human entry points."""
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
ENTRY_POINTS = {"AGENTS.md", "README.md", "README_EN.md"}
INSTRUCTIONS = {"agents.md", "agents.override.md", "claude.md", "claude.local.md", "gemini.md",
                "skill.md", "copilot-instructions.md", ".cursorrules", ".windsurfrules"}
RULE_DIRS = (".cursor/rules", ".windsurf/rules", ".claude/rules", ".claude/skills", ".agents/skills",
             ".github/instructions", ".github/agents")


def violations(name, raw):
    p = PurePosixPath(name.lower())
    if name in ENTRY_POINTS:
        if name == "AGENTS.md" and len(raw) > 160:
            yield f"{name}: exceeds 160 bytes, encode behavior in a check instead"
        for ref in re.findall(r'\]\(([^)]+)\)', raw.decode()):
            path = ref.split("#")[0]
            if path and not path.startswith("https://") and not (ROOT / path).is_file():
                yield f"{name}: missing target {path}"
        return
    full = f"/{p.as_posix()}"
    if (p.name in INSTRUCTIONS or full.endswith("/agents/openai.yaml")
            or any(f"/{d}/" in full for d in RULE_DIRS)):
        yield f"{name}: unexpected agent context, use a contract or rerun the text ablation"


def check():
    paths = subprocess.check_output(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                                    cwd=ROOT).decode().split("\0")
    for name in sorted(set(paths) | set(ENTRY_POINTS)):
        path = ROOT / name
        if name and (path.is_file() or name in ENTRY_POINTS):
            if path.is_symlink() or not path.is_file():
                yield f"{name}: expected a regular file"
            else:
                yield from violations(name, path.read_bytes() if name in ENTRY_POINTS else b"")


if __name__ == "__main__":
    messages = list(check())
    if messages:
        sys.exit("\n".join(messages))
