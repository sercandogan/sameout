"""Git helpers for sameout check."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Literal

from sameout.common.errors import UsageError
from sameout.common.model import FrozenModel

ChangeStatus = Literal["added", "modified", "deleted", "renamed"]


class SqlChange(FrozenModel):
    status: ChangeStatus
    path: str
    old_path: str | None = None

    @property
    def base_path(self) -> str:
        return self.old_path or self.path


def git_root(cwd: Path | None = None) -> Path:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            check=True,
            capture_output=True,
            text=True,
            cwd=cwd,
        )
    except (subprocess.CalledProcessError, FileNotFoundError) as exc:
        raise UsageError("sameout check requires a git repository") from exc
    return Path(out.stdout.strip())


def git_show(base: str, path: str, *, cwd: Path | None = None) -> str:
    ref = validate_git_ref(base)
    rel = validate_git_path(path)
    spec = f"{ref}:{rel}"
    try:
        out = subprocess.run(
            ["git", "show", "--end-of-options", spec],
            check=True,
            capture_output=True,
            text=True,
            cwd=cwd,
        )
    except subprocess.CalledProcessError as exc:
        err = (exc.stderr or "").strip() or spec
        if "exists on disk, but not in" in err or "does not exist" in err or "bad object" in err:
            raise UsageError(f"{rel} has no version on {ref}") from exc
        raise UsageError(f"git show failed for {spec}: {err}") from exc
    return out.stdout


def path_exists_on_ref(base: str, path: str, *, cwd: Path | None = None) -> bool:
    ref = validate_git_ref(base)
    rel = validate_git_path(path)
    spec = f"{ref}:{rel}"
    proc = subprocess.run(
        ["git", "cat-file", "-e", "--end-of-options", spec],
        capture_output=True,
        text=True,
        cwd=cwd,
    )
    return proc.returncode == 0


def list_sql_changes(base: str, *, cwd: Path | None = None) -> list[SqlChange]:
    ref = validate_git_ref(base)
    try:
        out = subprocess.run(
            [
                "git",
                "diff",
                "--name-status",
                "-z",
                "-M",
                "--diff-filter=ACMRD",
                "--end-of-options",
                ref,
                "--",
                "*.sql",
            ],
            check=True,
            capture_output=True,
            text=True,
            cwd=cwd,
        )
    except subprocess.CalledProcessError as exc:
        err = (exc.stderr or "").strip()
        raise UsageError(f"git diff failed against {ref}: {err}") from exc
    changes: dict[str, SqlChange] = {}
    fields = iter(out.stdout.split("\0"))
    for code in fields:
        if not code:
            break
        path = next(fields)
        old_path = None
        status: ChangeStatus
        if code.startswith(("R", "C")):
            source, path = path, next(fields)
            if code.startswith("R"):
                old_path = source
                status = "renamed"
            else:
                status = "added"
        elif code.startswith("A"):
            status = "added"
        elif code.startswith("D"):
            status = "deleted"
        else:
            status = "modified"
        changes[path] = SqlChange(status=status, path=path, old_path=old_path)
    for path in _untracked_sql(cwd=cwd):
        changes.setdefault(path, SqlChange(status="added", path=path))
    return [changes[key] for key in sorted(changes)]


def change_for_path(base: str, path: str, *, root: Path) -> SqlChange:
    rel = validate_git_path(path)
    disk = root / rel
    on_base = path_exists_on_ref(base, rel, cwd=root)
    for change in list_sql_changes(base, cwd=root):
        if change.path == rel or change.old_path == rel:
            return change
    if disk.is_file() and on_base:
        return SqlChange(status="modified", path=rel)
    if disk.is_file() and not on_base:
        return SqlChange(status="added", path=rel)
    if not disk.is_file() and on_base:
        return SqlChange(status="deleted", path=rel)
    raise UsageError(f"SQL file not found: {rel}")


def changed_sql_files(base: str, *, cwd: Path | None = None) -> list[str]:
    return [change.path for change in list_sql_changes(base, cwd=cwd) if change.status != "deleted"]


def repo_relative(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError as exc:
        raise UsageError(f"{path} is outside the git repository") from exc


def validate_git_ref(base: str) -> str:
    ref = base.strip()
    if not ref:
        raise UsageError("git ref is empty")
    if ref.startswith("-"):
        raise UsageError(f"invalid git ref {base!r}")
    if any(ch in ref for ch in "\0\n\r"):
        raise UsageError(f"invalid git ref {base!r}")
    if ":" in ref:
        raise UsageError(f"invalid git ref {base!r}")
    return ref


def validate_git_path(path: str) -> str:
    rel = path
    if not rel:
        raise UsageError("SQL path is empty")
    if any(ch in rel for ch in "\0\n\r"):
        raise UsageError(f"invalid SQL path {path!r}")
    return rel


def _untracked_sql(*, cwd: Path | None = None) -> list[str]:
    try:
        out = subprocess.run(
            ["git", "ls-files", "-z", "--others", "--exclude-standard", "--", "*.sql"],
            check=True,
            capture_output=True,
            text=True,
            cwd=cwd,
        )
    except subprocess.CalledProcessError as exc:
        err = (exc.stderr or "").strip()
        raise UsageError(f"git ls-files failed: {err}") from exc
    return [path for path in out.stdout.split("\0") if path]
