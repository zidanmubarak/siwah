from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from siwah.catalog import CatalogError, fetch_catalog, search_catalog
from siwah.cli.main import app
from siwah.plugins import install_plugin, list_plugins, plugin_capabilities, plugin_checksum

from .test_plugins import _make_plugin


def _catalog(tmp_path: Path, payload: dict) -> Path:
    path = tmp_path / "catalog.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _skill_source(tmp_path: Path, name: str = "catalog-skill") -> Path:
    root = tmp_path / "skill-source"
    skill = root / name
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: Catalog skill\n---\n\nFollow the catalog workflow.\n",
        encoding="utf-8",
    )
    return root


def test_catalog_loads_and_searches_entries(tmp_path):
    plugin_dir = _make_plugin(tmp_path / "plugin-source")
    catalog = _catalog(
        tmp_path,
        {
            "plugins": [
                {
                    "name": "demo",
                    "version": "1.0.0",
                    "description": "Demo bundle",
                    "source": str(plugin_dir),
                    "tags": ["demo", "bundle"],
                    "checksum": plugin_checksum(plugin_dir),
                },
                {
                    "name": "other",
                    "description": "Another plugin",
                    "source": "github:acme/other",
                },
            ]
        },
    )
    entries = fetch_catalog(catalog, "plugins")
    assert [entry.name for entry in entries] == ["demo", "other"]
    assert search_catalog(entries, "bundle")[0].name == "demo"
    assert [entry.name for entry in search_catalog(entries, "acme")] == ["other"]
    assert search_catalog(entries, "missing") == []
    duplicate_dir = tmp_path / "dup"
    duplicate_dir.mkdir()
    duplicate = _catalog(
        duplicate_dir,
        {
            "plugins": [
                {"name": "x", "source": "a"},
                {"name": "x", "source": "b"},
            ]
        },
    )
    with pytest.raises(CatalogError, match="duplicate catalog entry"):
        fetch_catalog(duplicate, "plugins")


def test_plugin_capabilities_counts_surfaces(tmp_path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    source = _make_plugin(tmp_path / "source")
    info = install_plugin(source)
    caps = plugin_capabilities(info.path)
    assert caps == {
        "skills": 1,
        "commands": 1,
        "subagents": 1,
        "hooks": 1,
        "mcp_servers": 1,
        "extensions": 0,
        "executable_surfaces": 2,
    }


def test_plugin_search_and_install_from_catalog_with_checksum(tmp_path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    source = _make_plugin(tmp_path / "source")
    checksum = plugin_checksum(source)
    catalog = _catalog(
        tmp_path,
        {
            "plugins": [
                {
                    "name": "demo",
                    "version": "1.2.3",
                    "description": "Demo bundle",
                    "source": str(source),
                    "checksum": checksum,
                }
            ]
        },
    )
    runner = CliRunner()
    searched = runner.invoke(app, ["plugin", "search", "demo", "--index", str(catalog), "--json"])
    assert searched.exit_code == 0, searched.output
    rows = json.loads(searched.output)
    assert rows[0]["name"] == "demo" and rows[0]["checksum"] == checksum

    installed = runner.invoke(app, ["plugin", "install", "demo", "--index", str(catalog)])
    assert installed.exit_code == 0, installed.output
    assert "Installed demo 1.2.3" in installed.output
    assert "capabilities: skills=1 commands=1 subagents=1 hooks=1 mcp_servers=1" in installed.output
    assert "warning:" in installed.output
    assert [item.name for item in list_plugins()] == ["demo"]

    bad_dir = tmp_path / "bad"
    bad_dir.mkdir()
    bad_source = _make_plugin(tmp_path / "bad-source", name="bad")
    bad_catalog = _catalog(
        bad_dir,
        {"plugins": [{"name": "bad", "source": str(bad_source), "checksum": "0" * 64}]},
    )
    mismatch = runner.invoke(app, ["plugin", "install", "bad", "--index", str(bad_catalog)])
    assert mismatch.exit_code == 2
    assert "checksum mismatch" in mismatch.output
    assert [item.name for item in list_plugins()] == ["demo"]


def test_skills_search_and_install_from_catalog(tmp_path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("SIWAH_CONFIG", raising=False)
    source = _skill_source(tmp_path)
    catalog = _catalog(
        tmp_path,
        {
            "skills": [
                {
                    "name": "catalog-skill",
                    "description": "Catalog skill",
                    "source": str(source),
                    "tags": ["catalog"],
                }
            ]
        },
    )
    runner = CliRunner()
    searched = runner.invoke(
        app, ["skills", "search", "catalog", "--catalog", str(catalog), "--json"]
    )
    assert searched.exit_code == 0, searched.output
    rows = json.loads(searched.output)
    assert rows[0]["name"] == "catalog-skill"

    installed = runner.invoke(
        app,
        ["skills", "install", "catalog-skill", "--catalog", str(catalog), "--global", "--yes"],
    )
    assert installed.exit_code == 0, installed.output
    assert "installed catalog-skill" in installed.output
    target = tmp_path / "home" / "harness" / "skills" / "catalog-skill" / "SKILL.md"
    assert target.is_file()

    missing = runner.invoke(
        app, ["skills", "install", "missing", "--catalog", str(catalog), "--global", "--yes"]
    )
    assert missing.exit_code == 2
    assert "catalog entry not found" in missing.output
