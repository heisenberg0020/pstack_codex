"""Check the repository's measured instruction budget and human entry points."""
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
BUDGET = {"AGENTS.md": 160, "README.md": 2048, "README_EN.md": 2048}
FIXTURES = "vendor/pstack/skills/statechart/scripts/test/"


def violations(name, raw):
    p = PurePosixPath(name.lower())
    if name.startswith(FIXTURES) and p.name == "report.md":
        return  # covered by doctor's runtime tree hash
    if name in BUDGET:
        if len(raw) > BUDGET[name]:
            yield f"{name}: exceeds {BUDGET[name]} bytes, encode behavior in a check instead"
        for ref in re.findall(r'\]\(([^)]+)\)', raw.decode()):
            path = ref.split("#")[0]
            if path and not path.startswith("https://") and not (ROOT / path).is_file():
                yield f"{name}: missing target {path}"
        return
    if (p.suffix in {".md", ".mdx", ".mdc", ".rst"} or p.name in {".cursorrules", ".windsurfrules"}
            or {".cursor", ".agents", ".claude"} & set(p.parts)
            or p.as_posix().endswith("/agents/openai.yaml")):
        yield f"{name}: unexpected agent context, use a contract or rerun the text ablation"


def check():
    paths = subprocess.check_output(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                                    cwd=ROOT).decode().split("\0")
    for name in sorted(set(paths) | set(BUDGET)):
        path = ROOT / name
        if name and (path.is_file() or name in BUDGET):
            if path.is_symlink() or not path.is_file():
                yield f"{name}: expected a regular file"
            else:
                yield from violations(name, path.read_bytes() if name in BUDGET else b"")


if __name__ == "__main__":
    messages = list(check())
    if messages:
        sys.exit("\n".join(messages))
