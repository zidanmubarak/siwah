"""Single source of truth for protected security-critical source and policy paths."""

PROTECTED_TREES = (
    "src/siwah/kernel",
    "src/siwah/permissions",
)
PROTECTED_FILES = (
    "src/siwah/auth.py",
    "src/siwah/config.py",
    "src/siwah/paths.py",
    "src/siwah/process.py",
    "src/siwah/redaction.py",
    "src/siwah/sandbox.py",
    "src/siwah/taint.py",
)
PROTECTED_SOURCE_PATHS = (*PROTECTED_TREES, *PROTECTED_FILES)
PROTECTED_RECOVERY_PATHS = (*PROTECTED_SOURCE_PATHS, "kernel.manifest.json")
