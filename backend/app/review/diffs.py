"""Validate supported pull request diffs before any review agent runs."""

import re
from pathlib import PurePosixPath

from backend.app.review.models import ReviewInput


MAX_DIFF_LINES = 2_000
_HUNK_HEADER = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_SUPPORTED_SUFFIXES = {
    ".py",
    ".pyi",
    ".ts",
    ".tsx",
    ".mts",
    ".cts",
    ".md",
    ".rst",
    ".txt",
}


class UnsupportedDiffError(ValueError):
    """The pull request diff is malformed or outside MVP limits."""


def _diff_path(header: str) -> str | None:
    path = header.split("\t", 1)[0].strip()
    if path == "/dev/null":
        return None
    if path.startswith(("a/", "b/")):
        path = path[2:]
    if path.startswith("/") or ".." in PurePosixPath(path).parts:
        raise UnsupportedDiffError("Diff contains an invalid file path")
    return path


def parse_review_input(diff: str) -> ReviewInput:
    """Extract changed files and count added/deleted lines, excluding headers."""
    if not isinstance(diff, str) or not diff.strip():
        raise UnsupportedDiffError("Pull request diff is empty")

    files: list[str] = []
    old_path: str | None = None
    current_path: str | None = None
    in_hunk = False
    old_remaining = 0
    new_remaining = 0
    changed_line_count = 0

    for line in diff.splitlines():
        if not in_hunk and line.startswith("--- "):
            old_path = _diff_path(line[4:])
            continue
        if not in_hunk and line.startswith("+++ "):
            new_path = _diff_path(line[4:])
            current_path = new_path or old_path
            if current_path is None:
                raise UnsupportedDiffError("Diff has no usable file path")
            files.append(current_path)
            continue
        hunk = _HUNK_HEADER.match(line)
        if hunk:
            old_remaining = int(hunk.group(2) or "1")
            new_remaining = int(hunk.group(4) or "1")
            in_hunk = True
            continue
        if not in_hunk or line.startswith("\\"):
            continue
        if line.startswith("+"):
            changed_line_count += 1
            new_remaining -= 1
        elif line.startswith("-"):
            changed_line_count += 1
            old_remaining -= 1
        elif line.startswith(" "):
            old_remaining -= 1
            new_remaining -= 1
        else:
            in_hunk = False
        if old_remaining <= 0 and new_remaining <= 0:
            in_hunk = False

    unique_files = tuple(dict.fromkeys(files))
    if not unique_files:
        raise UnsupportedDiffError("Diff contains no file patches")

    unsupported = [
        path for path in unique_files if PurePosixPath(path).suffix.lower() not in _SUPPORTED_SUFFIXES
    ]
    if unsupported:
        raise UnsupportedDiffError("Unsupported file type in diff")
    if changed_line_count > MAX_DIFF_LINES:
        raise UnsupportedDiffError(f"Diff exceeds the {MAX_DIFF_LINES}-line limit")

    return ReviewInput(diff=diff, files=unique_files, changed_line_count=changed_line_count)
