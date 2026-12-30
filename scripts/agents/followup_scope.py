import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NAMED = re.compile(
    r"(?<![\w./-])[\w./-]+\."
    r"(?:py|ps1|sh|md|ya?ml|json|jsonl|toml|j2|js|ts|html|css|ino|cpp|c|h|service|timer|cmd|bat|vbs"
    r"|txt|cfg|ini|rules|lock)(?![\w/-])"
)
CLAUDE = re.compile(r"(?<![\w.-])\.claude/")
CLAUDE_PATH = re.compile(r"(?<![\w.-])\.claude/\w[\w./-]*")
UNTESTED = (".md", ".txt", ".lock")
MAX_FILES = 8
MAX_FINDINGS = 8


def named_paths(items):
    paths = []
    for item in items:
        text = re.sub(r"\w+://\S+", " ", item).replace("\\", "/")
        for found in NAMED.findall(text):
            path = found.removeprefix("./")
            if ".." not in path and ("/" in path or (ROOT / path).is_file()):
                paths.append(path)
        claude = (p.rstrip(".") for p in CLAUDE_PATH.findall(text))
        paths += [p for p in claude if ".." not in p]
    return list(dict.fromkeys(paths))


def is_claude_folder(path):
    return path.startswith(".claude/") and not Path(path).suffix


def test_path(path):
    if path.startswith("tests/") or path.endswith(UNTESTED) or is_claude_folder(path):
        return None
    parts = Path(path).parts
    stem = parts[3] if path.startswith("infra/ansible/roles/") else Path(path).stem
    return f"tests/test_{stem.replace('-', '_')}.py"


def scope_of(items):
    paths = named_paths(items)
    tests = [t for t in map(test_path, paths) if t]
    return list(dict.fromkeys(paths + tests))


def files_for(items):
    return scope_of(items)[:MAX_FILES] or ["tests/test_followup_findings.py"]


def about_claude(paths):
    return any(CLAUDE.search(p) for p in paths)


def one_scope(paths):
    code = any(p.startswith(("scripts/", "src/")) for p in paths)
    role = any(p.startswith("infra/ansible/roles/") for p in paths)
    return len(paths) <= MAX_FILES and not (code and role)


def fits_one_issue(items):
    kinds = {about_claude(named_paths([i])) for i in items}
    return len(items) <= MAX_FINDINGS and len(kinds) == 1 and one_scope(named_paths(items))


def files_with(files, item):
    added = scope_of([item])
    merged = list(dict.fromkeys(files + added))
    if about_claude(files) != about_claude(added) or not one_scope(merged):
        return None
    return merged


def split(items):
    groups = []
    for item in items:
        group = next((g for g in groups if fits_one_issue([*g, item])), None)
        if group is None:
            groups.append([item])
        else:
            group.append(item)
    return groups
