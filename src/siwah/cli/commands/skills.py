"""CLI command group."""

from __future__ import annotations

import contextlib
import json
import os
import sys
from pathlib import Path

import typer
from rich.table import Table

from .. import context
from ..context import console

skills_app = typer.Typer(
    help="Install, update, verify, and view harness skills.", no_args_is_help=True
)


def _skills_scope(path: Path | None, workspace: Path) -> str:
    if path is None:
        return "unknown"
    parent = path.parent.resolve()
    project = workspace.resolve()
    if parent.is_relative_to(project / ".siwah" / "skills"):
        return "project"
    if parent.is_relative_to(project / ".agents" / "skills") or parent.is_relative_to(
        project / ".claude" / "skills"
    ):
        return "project"
    if parent.is_relative_to(context.skills_dir().resolve()):
        return "global"
    return "plugin"


def _managed_skill(name: str, workspace: Path) -> tuple[context.LockedSkill | None, Path | None]:
    for root in (context.project_skills_dir(workspace), context.skills_dir()):
        try:
            entry = context.read_lock(root).skills.get(name)
        except (OSError, context.SkillLockError):
            continue
        if entry is not None:
            return entry, root
    return None, None


@skills_app.command("list")
def skills_list(
    verbose: bool = typer.Option(False, "--verbose", help="Show scope and provenance."),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """List skills in the editable harness."""
    context.ensure_harness()
    workspace = Path.cwd()
    skills = context.list_skills(workspace, include_unverified=True)
    if not skills:
        if json_output:
            typer.echo("[]")
        else:
            typer.echo("No skills yet. The agent can create one with skill_manage.")
        return
    rows: list[dict[str, object]] = []
    for skill in skills:
        entry, root = _managed_skill(skill.name, workspace)
        managed = entry is not None and root is not None
        if managed and skill.path is not None and entry is not None and root is not None:
            try:
                managed = skill.path.parent.resolve() == context.skill_dir(
                    root, entry.installed_path
                )
            except (OSError, context.SkillLockError):
                managed = False
        rows.append(
            {
                "name": skill.name,
                "description": skill.description,
                "state": context.state_for(skill.name),
                "scope": _skills_scope(skill.path, workspace),
                "managed": managed,
                "path": str(skill.path) if skill.path else None,
                "commit": entry.source.commit if managed and entry is not None else None,
            }
        )
    if json_output:
        typer.echo(json.dumps(rows, indent=2))
        return
    table = Table(title="siwah skills")
    table.add_column("name")
    table.add_column("state")
    if verbose:
        table.add_column("scope")
        table.add_column("provenance")
    table.add_column("description")
    for row in rows:
        cells = [str(row["name"]), str(row["state"])]
        if verbose:
            commit = row["commit"]
            provenance = "locked" if row["managed"] else "unverified"
            if commit:
                provenance = f"locked @ {str(commit)[:12]}"
            cells.extend([str(row["scope"]), provenance])
        cells.append(str(row["description"]))
        table.add_row(*cells)
    console.print(table)


def _skills_target(global_: bool) -> Path:
    return context.target_root(global_, Path.cwd())


def _print_candidate(candidate: context.SkillCandidate, root: Path, commit: str | None) -> None:
    count, total = context.candidate_stats(candidate)
    typer.echo(f"  {candidate.name}: {count} files, {total} bytes, target {root / candidate.name}")
    if commit:
        typer.echo(f"    commit {commit}")


@skills_app.command("search")
def skills_search(
    query: str = typer.Argument("", help="Search text; empty lists every skill."),
    catalog: str | None = typer.Option(None, "--catalog", help="Catalog JSON path or URL."),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Search a skill catalog."""

    from ...catalog import CatalogError, fetch_catalog, search_catalog

    source = catalog or os.environ.get("SIWAH_SKILL_CATALOG")
    if not source:
        typer.echo(
            "No skill catalog configured; pass --catalog or set SIWAH_SKILL_CATALOG.",
            err=True,
        )
        raise typer.Exit(2)
    try:
        entries = search_catalog(fetch_catalog(source, "skills"), query)
    except CatalogError as exc:
        typer.echo(f"Skill catalog failed: {exc}", err=True)
        raise typer.Exit(2) from exc
    if json_output:
        typer.echo(
            json.dumps(
                [
                    {
                        "name": entry.name,
                        "description": entry.description,
                        "source": entry.source,
                        "ref": entry.ref,
                        "path": entry.path,
                        "tags": list(entry.tags),
                    }
                    for entry in entries
                ],
                indent=2,
                ensure_ascii=False,
            )
        )
        return
    if not entries:
        typer.echo("No skills matched.")
        return
    table = Table(title="skill catalog")
    table.add_column("name")
    table.add_column("source")
    table.add_column("description")
    for entry in entries:
        table.add_row(entry.name, entry.source, entry.description)
    console.print(table)


@skills_app.command("install")
def skills_install(
    name: str = typer.Argument(..., help="Catalog skill name."),
    catalog: str | None = typer.Option(None, "--catalog", help="Catalog JSON path or URL."),
    ref: str | None = typer.Option(None, "--ref", help="Override catalog ref."),
    global_: bool = typer.Option(False, "--global", help="Install into the user harness."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Fetch and validate without writing."),
    yes: bool = typer.Option(False, "--yes", help="Skip the confirmation prompt."),
    force: bool = typer.Option(False, "--force", help="Replace an existing skill."),
) -> None:
    """Install a skill by name from a catalog."""

    from ...catalog import CatalogError, fetch_catalog, resolve_entry

    source = catalog or os.environ.get("SIWAH_SKILL_CATALOG")
    if not source:
        typer.echo(
            "No skill catalog configured; pass --catalog or set SIWAH_SKILL_CATALOG.",
            err=True,
        )
        raise typer.Exit(2)
    try:
        entry = resolve_entry(fetch_catalog(source, "skills"), name)
    except CatalogError as exc:
        typer.echo(f"Skill install failed: {exc}", err=True)
        raise typer.Exit(2) from exc
    skills_add(
        source=entry.source,
        skill=[entry.name],
        all_skills=False,
        ref=ref if ref is not None else entry.ref,
        subdir=entry.path,
        global_=global_,
        list_only=False,
        dry_run=dry_run,
        yes=yes,
        force=force,
    )


@skills_app.command("add")
def skills_add(
    source: str = typer.Argument(..., help="owner/repo, Git URL, or local directory."),
    skill: list[str] | None = typer.Option(
        None, "--skill", help="Skill folder to install; repeatable."
    ),
    all_skills: bool = typer.Option(False, "--all", help="Install every skill in the source."),
    ref: str | None = typer.Option(None, "--ref", help="Branch, tag, or commit to fetch."),
    subdir: str | None = typer.Option(None, "--path", help="Limit discovery to a subdirectory."),
    global_: bool = typer.Option(False, "--global", help="Install into the user harness."),
    list_only: bool = typer.Option(False, "--list", help="List candidates without installing."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Fetch and validate without writing."),
    yes: bool = typer.Option(False, "--yes", help="Skip the confirmation prompt."),
    force: bool = typer.Option(False, "--force", help="Replace an existing skill."),
) -> None:
    """Install skills from a Git repository or local directory."""
    context.ensure_harness()
    if skill and all_skills:
        typer.echo("Use either --skill or --all, not both.", err=True)
        raise typer.Exit(2)
    try:
        spec = context.parse_source(source, ref, subdir)
        with context.fetch_source(spec) as fetched:
            base = fetched.root / spec.subdir if spec.subdir else fetched.root
            candidates = context.discover_skills(base)
            if not candidates:
                typer.echo(f"No SKILL.md found in {spec.display}.", err=True)
                raise typer.Exit(2)
            if list_only:
                suffix = f" @ {fetched.commit[:12]}" if fetched.commit else ""
                typer.echo(f"{spec.display}{suffix}")
                for candidate in candidates:
                    description = candidate.description or "(no description)"
                    typer.echo(f"  {candidate.name}: {description}")
                return
            if skill:
                by_name = {candidate.name: candidate for candidate in candidates}
                missing = [item for item in skill if item not in by_name]
                if missing:
                    available = ", ".join(sorted(by_name))
                    typer.echo(
                        f"Skill not found: {', '.join(missing)}. Available: {available}",
                        err=True,
                    )
                    raise typer.Exit(1)
                selected = [by_name[item] for item in dict.fromkeys(skill)]
            elif all_skills or len(candidates) == 1:
                selected = candidates
            else:
                typer.echo("Multiple skills found; use --skill or --all:", err=True)
                for candidate in candidates:
                    typer.echo(f"  {candidate.name}: {candidate.description}", err=True)
                raise typer.Exit(2)

            for candidate in selected:
                context.validate_candidate(candidate)
            root = _skills_target(global_)
            suffix = f" @ {fetched.commit}" if fetched.commit else ""
            typer.echo(f"source: {spec.display}{suffix}")
            for candidate in selected:
                _print_candidate(candidate, root, fetched.commit)
            if dry_run:
                typer.echo("dry run: nothing was written")
                return
            if not yes:
                if not sys.stdin.isatty():
                    typer.echo("Confirmation required; rerun with --yes.", err=True)
                    raise typer.Exit(2)
                if not typer.confirm("Install these skills?"):
                    typer.echo("cancelled")
                    return
            for candidate in selected:
                locked = context.install_skill(
                    candidate,
                    skills_root=root,
                    source=spec,
                    commit=fetched.commit,
                    force=force,
                )
                typer.echo(f"installed {locked.name} -> {root / locked.installed_path}")
            typer.echo("New skills appear in the prompt on the next session.")
    except context.SkillNotFoundError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    except context.SkillSourceError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc


@skills_app.command("info")
def skills_info(
    name: str = typer.Argument(..., help="Skill name."),
    global_: bool = typer.Option(False, "--global", help="Inspect the global lockfile."),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Show provenance and verification status for one skill."""
    context.ensure_harness()
    root = _skills_target(global_)
    try:
        lock = context.read_lock(root)
        entry = lock.skills.get(name)
        if entry is None and not global_:
            global_root = context.skills_dir()
            global_lock = context.read_lock(global_root)
            if name in global_lock.skills:
                root = global_root
                entry = global_lock.skills[name]
    except (OSError, context.SkillLockError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    result = context.verify_skill(root, name) if entry is not None else None
    if entry is None:
        try:
            skill = context.read_skill(name, Path.cwd())
        except (FileNotFoundError, ValueError) as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(1) from exc
        payload: dict[str, object] = {
            "name": skill.name,
            "description": skill.description,
            "path": str(skill.path),
            "status": "unmanaged",
        }
    else:
        payload = {
            "name": entry.name,
            "source": entry.source.to_dict(),
            "installed_path": str(root / entry.installed_path),
            "digest": entry.digest,
            "files": len(entry.files),
            "license": entry.license,
            "installed_at": entry.installed_at,
            "tool_version": entry.tool_version,
            "status": result.status if result else "unknown",
        }
        if result and result.status != "ok":
            payload["modified"] = list(result.modified)
            payload["missing"] = list(result.missing)
            payload["extra"] = list(result.extra)
    if json_output:
        typer.echo(json.dumps(payload, indent=2))
        return
    for key, value in payload.items():
        if isinstance(value, dict):
            for nested_key, nested in value.items():
                typer.echo(f"{key}.{nested_key}: {nested}")
        elif isinstance(value, list):
            rendered = ", ".join(str(item) for item in value) or "-"
            typer.echo(f"{key}: {rendered}")
        else:
            typer.echo(f"{key}: {value}")


@skills_app.command("verify")
def skills_verify(
    name: str | None = typer.Argument(None, help="Verify one skill instead of all."),
    global_: bool = typer.Option(False, "--global", help="Verify the global lockfile."),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Compare installed skills with the lockfile."""
    context.ensure_harness()
    root = _skills_target(global_)
    try:
        results = [context.verify_skill(root, name)] if name else context.verify_all(root)
    except (OSError, context.SkillLockError, ValueError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    if not results:
        if json_output:
            typer.echo("[]")
        else:
            typer.echo(f"No managed skills in {root}.")
        return
    payload = [
        {
            "name": result.name,
            "status": result.status,
            "modified": list(result.modified),
            "missing": list(result.missing),
            "extra": list(result.extra),
            "detail": result.detail,
        }
        for result in results
    ]
    if json_output:
        typer.echo(json.dumps(payload, indent=2))
    else:
        for row in payload:
            detail = f" ({row['detail']})" if row["detail"] else ""
            typer.echo(f"{row['name']}: {row['status']}{detail}")
            for key in ("modified", "missing", "extra"):
                values = row[key]
                if values:
                    typer.echo(f"  {key}: {', '.join(values)}")
    if any(result.status in {"modified", "missing", "invalid"} for result in results):
        raise typer.Exit(1)


@skills_app.command("update")
def skills_update(
    name: str | None = typer.Argument(None, help="Skill to update; omit with --all."),
    all_skills: bool = typer.Option(False, "--all", help="Update every managed skill."),
    check: bool = typer.Option(False, "--check", help="Report updates without writing."),
    force: bool = typer.Option(False, "--force", help="Overwrite local edits."),
    global_: bool = typer.Option(False, "--global", help="Update the global lockfile."),
) -> None:
    """Re-fetch managed skills from their recorded source."""
    context.ensure_harness()
    if name and all_skills:
        typer.echo("Use either a skill name or --all, not both.", err=True)
        raise typer.Exit(2)
    root = _skills_target(global_)
    try:
        lock = context.read_lock(root)
    except (OSError, context.SkillLockError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    names = sorted(lock.skills) if all_skills else [name] if name else []
    if not names and all_skills:
        typer.echo(f"No managed skills in {root}.")
        return
    if not names:
        typer.echo("Specify a skill name or --all.", err=True)
        raise typer.Exit(2)
    missing = [item for item in names if item not in lock.skills]
    if missing:
        typer.echo(f"Skill is not managed: {', '.join(missing)}", err=True)
        raise typer.Exit(1)
    available = False
    for item in names:
        try:
            result = context.update_skill(root, item, force=force, check=check)
        except context.SkillNotFoundError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(1) from exc
        except context.SkillSourceError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(2) from exc
        if result.status == "current":
            typer.echo(f"{item}: already up to date")
        elif result.status == "available":
            available = True
            old = result.old_commit or result.old_digest[7:19]
            new = result.new_commit or result.new_digest[7:19]
            typer.echo(f"{item}: update available ({old} -> {new})")
        else:
            typer.echo(f"{item}: updated -> {result.new_commit or result.new_digest[7:19]}")
    if check and available:
        raise typer.Exit(1)


@skills_app.command("remove")
def skills_remove(
    name: str = typer.Argument(..., help="Skill name."),
    yes: bool = typer.Option(False, "--yes", help="Skip the confirmation prompt."),
    force: bool = typer.Option(False, "--force", help="Delete an unmanaged skill."),
    global_: bool = typer.Option(False, "--global", help="Remove from the global harness."),
) -> None:
    """Remove a managed skill and its lockfile entry."""
    context.ensure_harness()
    root = _skills_target(global_)
    if not yes:
        if not sys.stdin.isatty():
            typer.echo("Confirmation required; rerun with --yes.", err=True)
            raise typer.Exit(2)
        if not typer.confirm(f"Remove {name} from {root}?"):
            typer.echo("cancelled")
            return
    try:
        target = context.remove_skill(root, name, force=force)
    except context.SkillNotFoundError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    except context.SkillSourceError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    typer.echo(f"removed {target}")


@skills_app.command("curator")
def skills_curator(
    dry_run: bool = typer.Option(False, "--dry-run", help="Report changes without saving."),
    stale_after_days: int = typer.Option(14, "--stale-after-days", min=1),
    archive_after_days: int = typer.Option(30, "--archive-after-days", min=2),
    pin: str | None = typer.Option(None, "--pin", help="Pin a skill against automation."),
    unpin: str | None = typer.Option(None, "--unpin", help="Remove a skill pin."),
) -> None:
    """Archive stale agent-created skills without deleting them."""
    context.ensure_harness()
    if pin and unpin:
        typer.echo("Use either --pin or --unpin, not both.", err=True)
        raise typer.Exit(2)
    if pin or unpin:
        name = pin or unpin or ""
        context.set_pinned(name, bool(pin))
        typer.echo(f"{'Pinned' if pin else 'Unpinned'} {name}")
        return
    try:
        result = context.curate(
            stale_after_days=stale_after_days,
            archive_after_days=archive_after_days,
            dry_run=dry_run,
        )
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    typer.echo(json.dumps(result, indent=2))


@skills_app.command("view")
def skills_view(name: str = typer.Argument(..., help="Skill name.")) -> None:
    """Print a skill's full Markdown body."""
    context.ensure_harness()
    try:
        skill = context.read_skill(name, Path.cwd())
    except (FileNotFoundError, ValueError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    with contextlib.suppress(OSError, ValueError):
        context.record_event(skill.name, "view")
    typer.echo(f"# {skill.name}")
    typer.echo(skill.description)
    typer.echo()
    typer.echo(skill.content)
