"""File adapters: locked, backed-up read/write of every managed config surface."""

from __future__ import annotations

import contextlib
import fcntl
import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from . import config as C


class AdapterError(RuntimeError):
    pass


@contextlib.contextmanager
def lock() -> Iterator[None]:
    C.ensure_state()
    with open(C.LOCK_FILE, "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")


def backup(paths: list[Path], label: str) -> Path:
    C.ensure_state()
    dest = C.BACKUP_DIR / f"{_stamp()}-{label}"
    dest.mkdir(parents=True, exist_ok=True)
    meta: dict[str, Any] = {"label": label, "files": [], "missing": []}
    for p in paths:
        if p.exists():
            rel = p.relative_to(C.HOME)
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, target)
            meta["files"].append(str(p))
        else:
            meta["missing"].append(str(p))
    (dest / "backup.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return dest


def list_backups() -> list[Path]:
    if not C.BACKUP_DIR.exists():
        return []
    return sorted([p for p in C.BACKUP_DIR.iterdir() if p.is_dir()])


def restore(stamp: str | None) -> Path:
    backups = list_backups()
    if not backups:
        raise AdapterError("no backups available")
    dest = backups[-1] if not stamp else next((b for b in backups if b.name == stamp or b.name.startswith(stamp)), None)
    if dest is None:
        raise AdapterError(f"backup not found: {stamp}")
    meta = json.loads((dest / "backup.json").read_text(encoding="utf-8"))
    with lock():
        for f in meta["files"]:
            src = dest / Path(f).relative_to(C.HOME)
            if src.exists():
                shutil.copy2(src, Path(f))
    return dest


# ------------------------------------------------------------------ JSON

def read_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return {} if default is None else default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise AdapterError(f"{path}: invalid JSON: {exc}") from exc


def write_json(path: Path, data: Any) -> None:
    C.atomic_write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


# ------------------------------------------------------------------ JSONC

def strip_jsonc(text: str) -> str:
    out: list[str] = []
    i, n = 0, len(text)
    in_str = esc = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def read_jsonc(path: Path) -> Any:
    if not path.exists():
        return {}
    try:
        return json.loads(strip_jsonc(path.read_text(encoding="utf-8")))
    except json.JSONDecodeError as exc:
        raise AdapterError(f"{path}: invalid JSONC: {exc}") from exc


def _jsonc_tokens(raw: str) -> list[tuple[str, str, int, int]]:
    """Tokenize JSONC into (text, start, end) spans; comments and whitespace are skipped."""
    toks: list[tuple[str, str, int, int]] = []
    i, n = 0, len(raw)
    while i < n:
        ch = raw[i]
        if ch in " \t\r\n":
            i += 1
        elif ch == "/" and i + 1 < n and raw[i + 1] == "/":
            while i < n and raw[i] != "\n":
                i += 1
        elif ch == "/" and i + 1 < n and raw[i + 1] == "*":
            i += 2
            while i + 1 < n and not (raw[i] == "*" and raw[i + 1] == "/"):
                i += 1
            i += 2
        elif ch == '"':
            start = i
            i += 1
            esc = False
            while i < n:
                c = raw[i]
                i += 1
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == '"':
                    break
            toks.append(("string", raw[start:i], start, i))
        elif ch in "{}[]:,":
            toks.append(("punct", ch, i, i + 1))
            i += 1
        else:
            start = i
            while i < n and raw[i] not in " \t\r\n{}[]:,":
                i += 1
            toks.append(("scalar", raw[start:i], start, i))
    return toks


def set_jsonc_path(path: Path, parts: list[str], value: Any) -> bool:
    """Replace a scalar at an exact object path, preserving comments.

    Returns True when the file changed, False when the path is missing or already equal.
    """
    raw = path.read_text(encoding="utf-8")
    toks = _jsonc_tokens(raw)
    n = len(toks)
    found: tuple[int, int, Any] | None = None
    want = tuple(parts)

    def parse(i: int, prefix: tuple[str, ...]) -> int:
        nonlocal found
        kind, text, start, end = toks[i]
        if text == "{":
            i += 1
            while i < n and toks[i][1] != "}":
                kk, ktext, _, _ = toks[i]
                if kk != "string":
                    i += 1
                    continue
                key = json.loads(ktext)
                i += 1
                if i < n and toks[i][1] == ":":
                    i += 1
                if i < n:
                    i = parse(i, prefix + (key,))
                if i < n and toks[i][1] == ",":
                    i += 1
            return i + 1
        if text == "[":
            i += 1
            idx = 0
            while i < n and toks[i][1] != "]":
                i = parse(i, prefix + (str(idx),))
                idx += 1
                if i < n and toks[i][1] == ",":
                    i += 1
            return i + 1
        if prefix == want and found is None:
            found = (start, end, json.loads(text))
        return i + 1

    if not toks:
        return False
    parse(0, ())
    if found is None:
        return False
    s, e, cur = found
    if cur == value and isinstance(cur, bool) == isinstance(value, bool):
        return False
    C.atomic_write(path, raw[:s] + json.dumps(value, ensure_ascii=False) + raw[e:])
    return True


def set_jsonc_value(path: Path, key: str, value: Any) -> bool:
    """Replace the scalar at the first `"key": value` occurrence, preserving comments."""
    raw = path.read_text(encoding="utf-8")
    literal = json.dumps(value, ensure_ascii=False)
    pattern = re.compile(r'("%s"\s*:\s*)(-?\d+(?:\.\d+)?|true|false|"[^"]*")' % re.escape(key))
    m = pattern.search(raw)
    if not m:
        return False
    if m.group(2) == literal:
        return False
    raw = raw[: m.start(2)] + literal + raw[m.end(2):]
    C.atomic_write(path, raw)
    return True


# ------------------------------------------------------------------ TOML

def read_toml(path: Path) -> Any:
    import tomlkit
    if not path.exists():
        return {}
    return tomlkit.parse(path.read_text(encoding="utf-8"))


def write_toml(path: Path, doc: Any) -> None:
    import tomlkit
    C.atomic_write(path, tomlkit.dumps(doc))


# ------------------------------------------------------------------ helpers

def run(cmd: list[str], timeout: int = 60) -> tuple[int, str]:
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return res.returncode, (res.stdout + res.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)


def which(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for cand in (C.HOME / ".local/bin" / name, C.HOME / ".opencode/bin" / name):
        if cand.exists():
            return str(cand)
    return None


def apply_manifest() -> tuple[bool, str]:
    exe = which("opencode-doctrine")
    if not exe:
        return False, "opencode-doctrine not found"
    code, out = run([exe, "apply"], timeout=120)
    return code == 0, out
