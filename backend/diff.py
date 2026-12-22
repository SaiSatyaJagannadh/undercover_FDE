"""What one version of a text changed from the one before, worked out with difflib."""

import difflib

KINDS = {"+ ": "added", "- ": "removed", "  ": "same"}


def changes(old: str, new: str) -> list[dict[str, str]]:
    """Each line of the two texts, in order: added, removed or the same."""
    return [
        {"kind": KINDS[line[:2]], "text": line[2:]}
        for line in difflib.ndiff(old.splitlines(), new.splitlines())
        if line[:2] in KINDS
    ]
