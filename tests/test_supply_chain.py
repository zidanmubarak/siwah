from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from siwah.cli.main import app
from siwah.plugins import install_plugin, plugin_checksum
from siwah.supply_chain import (
    build_sbom,
    canonical_bytes,
    key_id_for,
    load_or_create_signing_key,
    sign_file,
    sign_sbom,
    verify_file,
    verify_sbom,
)

from .test_plugins import _make_plugin


def test_build_sbom_includes_packages_and_plugin_provenance(tmp_path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    source = _make_plugin(tmp_path / "source", name="demo")
    installed = install_plugin(source)
    sbom = build_sbom()
    assert sbom["bomFormat"] == "CycloneDX"
    assert sbom["specVersion"] == "1.5"
    assert sbom["metadata"]["component"]["name"] == "siwah"
    packages = {
        component["name"]: component
        for component in sbom["components"]
        if component["type"] == "library"
    }
    assert "pytest" in packages
    assert packages["pytest"]["version"]
    plugin = next(
        component for component in sbom["components"] if component["name"] == "plugin:demo"
    )
    properties = {item["name"]: item["value"] for item in plugin["properties"]}
    assert properties["siwah:checksum"] == plugin_checksum(installed.path)
    assert properties["siwah:enabled"] == "true"


def test_hmac_signature_roundtrip_detects_tampering(tmp_path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    key = load_or_create_signing_key()
    assert len(key) == 32
    sbom = {"bomFormat": "CycloneDX", "components": [{"name": "a"}]}
    signature = sign_sbom(sbom, key=key)
    assert signature["algorithm"] == "hmac-sha256"
    assert signature["key_id"] == key_id_for(key)
    assert verify_sbom(sbom, signature, key=key) == (True, "ok")

    tampered = {"bomFormat": "CycloneDX", "components": [{"name": "b"}]}
    assert verify_sbom(tampered, signature, key=key) == (False, "signature mismatch")
    assert verify_sbom(sbom, {**signature, "signature": "0" * 64}, key=key) == (
        False,
        "signature mismatch",
    )
    assert verify_sbom(sbom, {**signature, "algorithm": "none"}, key=key)[0] is False
    assert verify_sbom(sbom, signature, key=b"other-key-32-bytes-long-value!")[0] is False
    assert canonical_bytes(sbom) == json.dumps(
        sbom, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def test_sbom_cli_generate_sign_and_verify(tmp_path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    output = tmp_path / "sbom.json"
    runner = CliRunner()
    generated = runner.invoke(app, ["sbom", "generate", "--output", str(output), "--sign"])
    assert generated.exit_code == 0, generated.output
    assert output.is_file()
    signature = tmp_path / "sbom.json.sig"
    assert signature.is_file()
    assert "signature" in generated.output
    assert (tmp_path / "home" / "provenance.key").is_file()
    signed_payload = json.loads(signature.read_text(encoding="utf-8"))
    assert signed_payload["algorithm"] == "hmac-sha256"

    verified = runner.invoke(app, ["sbom", "verify", str(output)])
    assert verified.exit_code == 0, verified.output
    assert "SBOM signature ok" in verified.output

    data = json.loads(output.read_text(encoding="utf-8"))
    data["components"].append({"type": "library", "name": "injected", "version": "1.0"})
    output.write_text(json.dumps(data), encoding="utf-8")
    tampered = runner.invoke(app, ["sbom", "verify", str(output)])
    assert tampered.exit_code == 1
    assert "signature mismatch" in tampered.output

    sign_only = runner.invoke(app, ["sbom", "generate", "--sign"])
    assert sign_only.exit_code == 2
    assert "--sign requires --output" in sign_only.output


def test_sign_file_roundtrip_with_explicit_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("SIWAH_HOME", str(tmp_path / "home"))
    path = tmp_path / "inventory.json"
    path.write_text('{"components": []}\n', encoding="utf-8")
    signature = sign_file(path)
    assert signature == path.with_name("inventory.json.sig")
    assert verify_file(path) == (True, "ok")
    other_key = Path(tmp_path / "other.key")
    other_key.write_text("11" * 32 + "\n", encoding="utf-8")
    assert verify_file(path, key_path=other_key)[0] is False
