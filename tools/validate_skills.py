"""Check the required single-line metadata in AeroPace skill files."""

import re
import sys
from pathlib import Path


def errors(md):
    if not md.is_file():
        return ["missing SKILL.md"]
    text = md.read_text(encoding="utf-8")
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    errs = []
    if not m:
        errs.append("missing YAML front matter")
    else:
        fields = re.findall(r"^([a-z-]+):[ \t]*(.*)$", m.group(1), re.M)
        f = dict(fields)
        if len(fields) != len(f):
            errs.append("duplicate metadata field")
        name, desc = (f.get(key, "").strip().strip("\"'").strip() for key in ("name", "description"))
        if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name) or len(name) > 64:
            errs.append(f"invalid name: {name!r}")
        if name != md.parent.name:
            errs.append(f"name {name!r} must match folder {md.parent.name!r}")
        if not desc or len(desc) > 1024:
            errs.append("description must be 1-1024 characters")
    if len(text.splitlines()) > 500:
        errs.append("SKILL.md exceeds 500 lines")
    return errs


def validate(root):
    folders = sorted(p for p in root.glob("*") if p.is_dir() and not p.name.startswith("."))
    if not folders:
        print("FAIL no skills found in", root)
        return False
    ok = True
    for folder in folders:
        md = folder / "SKILL.md"
        problems = errors(md)
        print(("FAIL " if problems else "ok   ") + str(md), *problems)
        ok &= not problems
    return ok


if __name__ == "__main__":
    sys.exit(0 if validate(Path(__file__).resolve().parents[1] / "skills") else 1)
