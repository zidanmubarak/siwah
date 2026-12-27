"""CLI command group."""

from __future__ import annotations

import json
from pathlib import Path

import typer

sbom_app = typer.Typer(help="Generate and verify a local SBOM.", no_args_is_help=True)


@sbom_app.command("generate")
def sbom_generate(
    output: Path | None = typer.Option(
        None, "--output", "-o", help="Write the SBOM JSON to a file."
    ),
    sign: bool = typer.Option(False, "--sign", help="Write a detached HMAC-SHA256 signature."),
    key: Path | None = typer.Option(
        None, "--key", help="Provenance key file (default in SIWAH_HOME)."
    ),
) -> None:
    """Generate a local CycloneDX-shaped SBOM for siwah, plugins, and installed packages."""

    from ...supply_chain import SupplyChainError, build_sbom, sign_file

    try:
        payload = json.dumps(build_sbom(), indent=2, ensure_ascii=False) + "\n"
        if output is None:
            if sign:
                typer.echo("--sign requires --output so the signature can sit beside it", err=True)
                raise typer.Exit(2)
            typer.echo(payload, nl=False)
            return
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(payload, encoding="utf-8")
        typer.echo(f"wrote {output}")
        if sign:
            signature = sign_file(output, key_path=key)
            typer.echo(f"signature {signature}")
    except (OSError, SupplyChainError) as exc:
        typer.echo(f"SBOM failed: {exc}", err=True)
        raise typer.Exit(2) from exc


@sbom_app.command("verify")
def sbom_verify(
    path: Path = typer.Argument(..., help="SBOM JSON file."),
    signature: Path | None = typer.Option(None, "--signature", help="Detached signature file."),
    key: Path | None = typer.Option(
        None, "--key", help="Provenance key file (default in SIWAH_HOME)."
    ),
) -> None:
    """Verify a detached HMAC-SHA256 signature against an SBOM file."""

    from ...supply_chain import verify_file

    ok, detail = verify_file(path, signature_path=signature, key_path=key)
    if not ok:
        typer.echo(f"SBOM signature invalid: {detail}", err=True)
        raise typer.Exit(1)
    typer.echo("SBOM signature ok")
