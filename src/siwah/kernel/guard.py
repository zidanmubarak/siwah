"""Canonical protected-path predicate for security-critical runtime code."""

from __future__ import annotations

from pathlib import Path

from .boundary import PROTECTED_RECOVERY_PATHS

PROTECTED_PATHS = tuple(tuple(path.split("/")) for path in PROTECTED_RECOVERY_PATHS)


def _enforcement_root(root: Path) -> bool:
    """Protection applies only to this Siwah installation or a Siwah checkout."""
    installed = Path(__file__).resolve().parents[3]
    return root == installed or (
        (root / "kernel.manifest.json").is_file() and (root / "src/siwah/kernel/guard.py").is_file()
    )


def _matches(parts: tuple[str, ...], prefixes: tuple[tuple[str, ...], ...]) -> bool:
    lowered = tuple(part.lower() for part in parts)
    return any(lowered[: len(prefix)] == prefix for prefix in prefixes)


def protected_display_paths() -> tuple[str, ...]:
    return tuple("/".join(parts) for parts in PROTECTED_PATHS)


def is_protected(path: Path | str, *, workspace: Path | str | None = None) -> bool:
    """Return true when a path is inside a protected security boundary.

    Kernel, permission policy, credential, sandbox, redaction and taint paths
    are reserved in the Siwah installation and in Siwah checkouts carrying the
    kernel guard and manifest. Unrelated user projects are never blocked.
    """

    candidate = Path(path).expanduser()
    try:
        resolved = candidate.resolve(strict=False)
    except OSError:
        resolved = candidate
    if workspace is not None:
        root = Path(workspace).expanduser().resolve()
        try:
            parts = resolved.relative_to(root).parts
        except (OSError, ValueError):
            return False
        return _enforcement_root(root) and _matches(parts, PROTECTED_PATHS)
    return any(
        _enforcement_root(root) and _matches(resolved.relative_to(root).parts, PROTECTED_PATHS)
        for root in resolved.parents
    )


__all__ = ["PROTECTED_PATHS", "is_protected", "protected_display_paths"]
