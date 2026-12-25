from __future__ import annotations

import hashlib
import sys
from pathlib import Path

from siwah.harness.bootstrap import ensure_harness
from siwah.harness.lessons import write_lesson
from siwah.harness.memory import write_memory
from siwah.harness.profile import update_profile
from siwah.harness.prompt import build_prompt_bundle, build_system_prompt
from siwah.harness.sections import PromptSection, bundle_prompt, section_metadata
from siwah.harness.skills import create_skill
from siwah.mcp.client import save_mcp_config
from siwah.paths import harness_dir


def use_home(monkeypatch, tmp_path: Path) -> Path:
    home = tmp_path / "home"
    monkeypatch.setenv("SIWAH_HOME", str(home))
    monkeypatch.delenv("SIWAH_CONFIG", raising=False)
    return home


def test_bundle_prompt_hashes_and_skips_empty_sections():
    sections = [
        PromptSection("core.identity", "Identity text"),
        PromptSection("empty", "   "),
        PromptSection("memory", "Remember this", source="memory"),
    ]
    bundle = bundle_prompt(iter(sections))

    assert bundle.text == "Identity text\n\nRemember this"
    assert [section.name for section in bundle.sections] == ["core.identity", "memory"]
    assert bundle.hash == hashlib.sha256(bundle.text.encode("utf-8")).hexdigest()
    assert section_metadata(bundle) == [
        {
            "name": "core.identity",
            "source": "core",
            "cache_policy": "session",
            "chars": len("Identity text"),
        },
        {
            "name": "memory",
            "source": "memory",
            "cache_policy": "session",
            "chars": len("Remember this"),
        },
    ]


def test_build_prompt_bundle_has_named_sections(tmp_path: Path, monkeypatch):
    use_home(monkeypatch, tmp_path)
    root = ensure_harness()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (root / "AGENTS.md").write_text("User instruction marker\n", encoding="utf-8")
    (workspace / "AGENTS.md").write_text("Project instruction marker\n", encoding="utf-8")
    (root / "RULES.md").write_text("User sticky rule marker\n", encoding="utf-8")
    (root / "APPEND_SYSTEM.md").write_text("User append marker\n", encoding="utf-8")
    write_memory(workspace, target="project", content="Project memory marker.")
    update_profile(stack=["Python"], testing=["pytest"])
    write_lesson(
        workspace,
        target="user",
        cue="Verify boundaries",
        lesson="Check integration points after edits.",
        evidence="test evidence",
    )
    create_skill("deploy", "Deploy the service", "Run the deploy script after tests.")
    overlay = root / "profiles" / "mock__model-a" / "system_append.md"
    overlay.parent.mkdir(parents=True, exist_ok=True)
    overlay.write_text("Model overlay marker", encoding="utf-8")
    save_mcp_config(
        {
            "servers": {
                "audit": {
                    "transport": "stdio",
                    "command": [sys.executable, "server.py"],
                    "description": "Audit tools",
                }
            }
        },
        harness_dir(),
    )

    bundle = build_prompt_bundle(workspace, "mock/model-a")
    second = build_prompt_bundle(workspace, "mock/model-a")

    assert bundle == second
    assert bundle.hash == hashlib.sha256(bundle.text.encode("utf-8")).hexdigest()
    names = [section.name for section in bundle.sections]
    assert names[:8] == [
        "language",
        "core.identity",
        "core.task-discipline",
        "core.architecture-workflow",
        "core.verification",
        "core.safety",
        "core.tool-workflow",
        "core.communication",
    ]
    for name in (
        "language",
        "workspace",
        "instructions.user",
        "instructions.project",
        "memory",
        "profile",
        "lessons",
        "skills",
        "tool_guidance",
        "mcp",
        "model_overlay",
        "rules",
        "append_system",
    ):
        assert name in names
    assert "Architecture workflow" in bundle.text
    assert "Verification and reporting" in bundle.text
    assert "User instruction marker" in bundle.text
    assert "Project instruction marker" in bundle.text
    assert "Project memory marker." in bundle.text
    assert "Model overlay marker" in bundle.text
    assert "User sticky rule marker" in bundle.text
    assert "User append marker" in bundle.text
    assert all(section["chars"] > 0 for section in section_metadata(bundle))


def test_custom_template_still_substitutes_placeholders(tmp_path: Path, monkeypatch):
    use_home(monkeypatch, tmp_path)
    root = ensure_harness()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    write_memory(workspace, target="user", content="Prefer concise answers.")
    (root / "RULES.md").write_text("Always run focused tests.\n", encoding="utf-8")
    template = root / "prompts" / "system.md"
    template.write_text(
        "CUSTOM HARNESS\nWorkspace: {{workspace}}\n{{memory}}\n{{rules}}\n{{mcp}}\n",
        encoding="utf-8",
    )

    bundle = build_prompt_bundle(workspace)
    prompt = build_system_prompt(workspace)

    assert prompt == bundle.text
    assert prompt.startswith("## Language")
    assert "CUSTOM HARNESS" in prompt
    assert str(workspace) in prompt
    assert "Prefer concise answers." in prompt
    assert bundle.hash == hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    names = [section.name for section in bundle.sections]
    assert "template" in names
    assert "workspace" in names
    assert "memory" in names
    assert "rules" in names


def test_plan_mode_prompt_requests_structured_sections(tmp_path: Path, monkeypatch):
    use_home(monkeypatch, tmp_path)
    ensure_harness()
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    bundle = build_prompt_bundle(workspace, mode="plan")
    prompt = build_system_prompt(workspace, mode="plan")

    assert prompt == bundle.text
    assert "plan_mode" in [section.name for section in bundle.sections]
    assert "## Plan mode" in prompt
    for heading in ("Goal", "Files", "Steps", "Risks", "Verification"):
        assert f"## {heading}" in prompt
