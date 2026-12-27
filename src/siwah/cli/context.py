"""Lazy dependency resolution shared by CLI command modules."""

from __future__ import annotations

import importlib
import sys
from typing import TYPE_CHECKING, Any

from rich.console import Console

console = Console()

_MISSING = object()

_IMPORT_SOURCES: dict[str, tuple[str, str | None]] = {
    "AuthError": ("siwah.auth", "AuthError"),
    "AuthStore": ("siwah.auth", "AuthStore"),
    "ChatGPTAuth": ("siwah.providers.chatgpt_auth", "ChatGPTAuth"),
    "ChatGPTSignInPending": ("siwah.providers.chatgpt_auth", "ChatGPTSignInPending"),
    "Config": ("siwah.config", "Config"),
    "ConfigError": ("siwah.config", "ConfigError"),
    "CronBusy": ("siwah.core.cron", "CronBusy"),
    "CronError": ("siwah.core.cron", "CronError"),
    "CronJob": ("siwah.core.cron", "CronJob"),
    "CronRun": ("siwah.core.cron", "CronRun"),
    "CronStore": ("siwah.core.cron", "CronStore"),
    "EFFORT_VALUES": ("siwah.config", "EFFORT_VALUES"),
    "JsonRenderer": ("siwah.cli.plain_ui", "JsonRenderer"),
    "LockedSkill": ("siwah.harness.skills_lock", "LockedSkill"),
    "McpAuthRequired": ("siwah.mcp.oauth", "McpAuthRequired"),
    "McpError": ("siwah.mcp.client", "McpError"),
    "McpManager": ("siwah.mcp.client", "McpManager"),
    "McpOAuthError": ("siwah.mcp.oauth", "McpOAuthError"),
    "McpToolInfo": ("siwah.mcp.client", "McpToolInfo"),
    "ModelInfo": ("siwah.core.types", "ModelInfo"),
    "ModelProfile": ("siwah.providers.profiles", "ModelProfile"),
    "ModelRef": ("siwah.config", "ModelRef"),
    "OAuthClient": ("siwah.mcp.oauth", "OAuthClient"),
    "OpenRouterLogin": ("siwah.providers.openrouter_auth", "OpenRouterLogin"),
    "PlainRenderer": ("siwah.cli.plain_ui", "PlainRenderer"),
    "PluginError": ("siwah.plugins", "PluginError"),
    "ProviderError": ("siwah.providers.base", "ProviderError"),
    "ProviderRegistry": ("siwah.providers.registry", "ProviderRegistry"),
    "RoleRouter": ("siwah.providers.registry", "RoleRouter"),
    "SkillCandidate": ("siwah.harness.skill_sources", "SkillCandidate"),
    "SkillLockError": ("siwah.harness.skills_lock", "SkillLockError"),
    "SkillNotFoundError": ("siwah.harness.skill_sources", "SkillNotFoundError"),
    "SkillSourceError": ("siwah.harness.skill_sources", "SkillSourceError"),
    "Store": ("siwah.core.storage", "Store"),
    "TaskBudget": ("siwah.core.task_budget", "TaskBudget"),
    "TuiInstallError": ("siwah.tui_install", "TuiInstallError"),
    "UninstallError": ("siwah.uninstall", "UninstallError"),
    "add_default_providers": ("siwah.config", "add_default_providers"),
    "apply_run": ("siwah.core.cron", "apply_run"),
    "apply_update": ("siwah.update", "apply_update"),
    "audit_event": ("siwah.kernel.audit", "audit_event"),
    "auth_path": ("siwah.paths", "auth_path"),
    "build_uninstall_plan": ("siwah.uninstall", "build_uninstall_plan"),
    "candidate_stats": ("siwah.harness.skill_sources", "candidate_stats"),
    "check_for_update": ("siwah.update", "check_for_update"),
    "config_path": ("siwah.paths", "config_path"),
    "config_warnings": ("siwah.config_audit", "config_warnings"),
    "curate": ("siwah.harness.skill_usage", "curate"),
    "dedupe_memory": ("siwah.harness.memory_review", "dedupe_memory"),
    "default_provider_names": ("siwah.config", "default_provider_names"),
    "delete_state": ("siwah.mcp.oauth", "delete_state"),
    "discover_skills": ("siwah.harness.skill_sources", "discover_skills"),
    "ensure_harness": ("siwah.harness.bootstrap", "ensure_harness"),
    "ensure_home": ("siwah.paths", "ensure_home"),
    "ensure_tui_binary": ("siwah.tui_install", "ensure_tui_binary"),
    "execute_job": ("siwah.core.cron", "execute_job"),
    "execute_plan": ("siwah.uninstall", "execute_plan"),
    "fetch_source": ("siwah.harness.skill_sources", "fetch_source"),
    "format_lessons": ("siwah.harness.lessons", "format_lessons"),
    "harness_dir": ("siwah.paths", "harness_dir"),
    "httpx": ("httpx", None),
    "inspect_home": ("siwah.maintenance", "inspect_home"),
    "install_plugin": ("siwah.plugins", "install_plugin"),
    "install_skill": ("siwah.harness.skill_sources", "install_skill"),
    "launch_tui": ("siwah.cli.launch", "launch_tui"),
    "list_plugins": ("siwah.plugins", "list_plugins"),
    "list_skills": ("siwah.harness.skills", "list_skills"),
    "load_config": ("siwah.config", "load_config"),
    "load_mcp_config": ("siwah.mcp.client", "load_mcp_config"),
    "load_profile": ("siwah.providers.profiles", "load_profile"),
    "make_job_id": ("siwah.core.cron", "make_job_id"),
    "manifest_path": ("siwah.kernel.manifest", "manifest_path"),
    "mcp_config_path": ("siwah.mcp.client", "mcp_config_path"),
    "merge_privacy": ("siwah.providers.profiles", "merge_privacy"),
    "next_run": ("siwah.core.cron", "next_run"),
    "normalize_server": ("siwah.mcp.client", "normalize_server"),
    "oauth_state_path": ("siwah.mcp.oauth", "oauth_state_path"),
    "oauth_status": ("siwah.mcp.oauth", "oauth_status"),
    "parse_schedule": ("siwah.core.cron", "parse_schedule"),
    "parse_source": ("siwah.harness.skill_sources", "parse_source"),
    "plan_lines": ("siwah.uninstall", "plan_lines"),
    "plugin_capabilities": ("siwah.plugins", "plugin_capabilities"),
    "plugin_mcp_servers": ("siwah.plugins", "plugin_mcp_servers"),
    "probe_model": ("siwah.providers.profiles", "probe_model"),
    "project_skills_dir": ("siwah.harness.skills", "project_skills_dir"),
    "prune_orphans": ("siwah.maintenance", "prune_orphans"),
    "read_events": ("siwah.kernel.audit", "read_events"),
    "read_lessons": ("siwah.harness.lessons", "read_lessons"),
    "read_lock": ("siwah.harness.skills_lock", "read_lock"),
    "read_memory": ("siwah.harness.memory", "read_memory"),
    "read_profile": ("siwah.harness.profile", "read_profile"),
    "read_skill": ("siwah.harness.skills", "read_skill"),
    "record_event": ("siwah.harness.skill_usage", "record_event"),
    "redact_secrets": ("siwah.harness.memory", "redact_secrets"),
    "remove_plugin": ("siwah.plugins", "remove_plugin"),
    "remove_skill": ("siwah.harness.skill_sources", "remove_skill"),
    "repo_root": ("siwah.kernel", "repo_root"),
    "review_memory": ("siwah.harness.memory_review", "review_memory"),
    "rollback_to_tag": ("siwah.kernel.snapshot", "rollback_to_tag"),
    "rotate_daemon_log": ("siwah.maintenance", "rotate_daemon_log"),
    "run_daemon": ("siwah.cli.serve", "run_daemon"),
    "run_lock": ("siwah.core.cron", "run_lock"),
    "save_mcp_config": ("siwah.mcp.client", "save_mcp_config"),
    "save_profile": ("siwah.providers.profiles", "save_profile"),
    "search_lessons": ("siwah.harness.lessons", "search_lessons"),
    "set_enabled": ("siwah.plugins", "set_enabled"),
    "set_pinned": ("siwah.harness.skill_usage", "set_pinned"),
    "set_privacy": ("siwah.providers.profiles", "set_privacy"),
    "siwah_home": ("siwah.paths", "siwah_home"),
    "skill_dir": ("siwah.harness.skills_lock", "skill_dir"),
    "skills_dir": ("siwah.harness.skills", "skills_dir"),
    "split_command": ("siwah.mcp.client", "split_command"),
    "state_for": ("siwah.harness.skill_usage", "state_for"),
    "state_path": ("siwah.paths", "state_path"),
    "supports_browser_login": ("siwah.providers.openrouter_auth", "supports_browser_login"),
    "supports_chatgpt_login": ("siwah.providers.openai_responses", "supports_chatgpt_login"),
    "target_root": ("siwah.harness.skill_sources", "target_root"),
    "update_plugin": ("siwah.plugins", "update_plugin"),
    "update_profile": ("siwah.harness.profile", "update_profile"),
    "update_skill": ("siwah.harness.skill_sources", "update_skill"),
    "validate_candidate": ("siwah.harness.skill_sources", "validate_candidate"),
    "verify_all": ("siwah.harness.skill_sources", "verify_all"),
    "verify_manifest": ("siwah.kernel.manifest", "verify_manifest"),
    "verify_skill": ("siwah.harness.skills_lock", "verify_skill"),
    "write_manifest": ("siwah.kernel.manifest", "write_manifest"),
}


def _facade_override(name: str) -> Any:
    facade = sys.modules.get("siwah.cli.main")
    if facade is None:
        return _MISSING
    return facade.__dict__.get(name, _MISSING)


def _chatgpt_connected_impl() -> bool:
    from ..auth import AuthError
    from ..providers.chatgpt_auth import ChatGPTAuth

    try:
        return ChatGPTAuth().connected()
    except AuthError:
        return False


_LOCAL_EXPORTS = {"_chatgpt_connected": _chatgpt_connected_impl}


def __getattr__(name: str) -> Any:
    override = _facade_override(name)
    if override is not _MISSING:
        return override
    local = _LOCAL_EXPORTS.get(name)
    if local is not None:
        return local
    source = _IMPORT_SOURCES.get(name)
    if source is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attribute = source
    module = importlib.import_module(module_name)
    return module if attribute is None else getattr(module, attribute)


if TYPE_CHECKING:
    import httpx as httpx

    from ..auth import AuthError as AuthError
    from ..auth import AuthStore as AuthStore
    from ..config import EFFORT_VALUES as EFFORT_VALUES
    from ..config import Config as Config
    from ..config import ConfigError as ConfigError
    from ..config import ModelRef as ModelRef
    from ..config import add_default_providers as add_default_providers
    from ..config import default_provider_names as default_provider_names
    from ..config import load_config as load_config
    from ..config_audit import config_warnings as config_warnings
    from ..core.cron import CronBusy as CronBusy
    from ..core.cron import CronError as CronError
    from ..core.cron import CronJob as CronJob
    from ..core.cron import CronRun as CronRun
    from ..core.cron import CronStore as CronStore
    from ..core.cron import apply_run as apply_run
    from ..core.cron import execute_job as execute_job
    from ..core.cron import make_job_id as make_job_id
    from ..core.cron import next_run as next_run
    from ..core.cron import parse_schedule as parse_schedule
    from ..core.cron import run_lock as run_lock
    from ..core.storage import Store as Store
    from ..core.task_budget import TaskBudget as TaskBudget
    from ..core.types import ModelInfo as ModelInfo
    from ..harness.bootstrap import ensure_harness as ensure_harness
    from ..harness.lessons import format_lessons as format_lessons
    from ..harness.lessons import read_lessons as read_lessons
    from ..harness.lessons import search_lessons as search_lessons
    from ..harness.memory import read_memory as read_memory
    from ..harness.memory import redact_secrets as redact_secrets
    from ..harness.memory_review import dedupe_memory as dedupe_memory
    from ..harness.memory_review import review_memory as review_memory
    from ..harness.profile import read_profile as read_profile
    from ..harness.profile import update_profile as update_profile
    from ..harness.skill_sources import SkillCandidate as SkillCandidate
    from ..harness.skill_sources import SkillNotFoundError as SkillNotFoundError
    from ..harness.skill_sources import SkillSourceError as SkillSourceError
    from ..harness.skill_sources import candidate_stats as candidate_stats
    from ..harness.skill_sources import discover_skills as discover_skills
    from ..harness.skill_sources import fetch_source as fetch_source
    from ..harness.skill_sources import install_skill as install_skill
    from ..harness.skill_sources import parse_source as parse_source
    from ..harness.skill_sources import remove_skill as remove_skill
    from ..harness.skill_sources import target_root as target_root
    from ..harness.skill_sources import update_skill as update_skill
    from ..harness.skill_sources import validate_candidate as validate_candidate
    from ..harness.skill_sources import verify_all as verify_all
    from ..harness.skill_usage import curate as curate
    from ..harness.skill_usage import record_event as record_event
    from ..harness.skill_usage import set_pinned as set_pinned
    from ..harness.skill_usage import state_for as state_for
    from ..harness.skills import list_skills as list_skills
    from ..harness.skills import project_skills_dir as project_skills_dir
    from ..harness.skills import read_skill as read_skill
    from ..harness.skills import skills_dir as skills_dir
    from ..harness.skills_lock import LockedSkill as LockedSkill
    from ..harness.skills_lock import SkillLockError as SkillLockError
    from ..harness.skills_lock import read_lock as read_lock
    from ..harness.skills_lock import skill_dir as skill_dir
    from ..harness.skills_lock import verify_skill as verify_skill
    from ..kernel import repo_root as repo_root
    from ..kernel.audit import audit_event as audit_event
    from ..kernel.audit import read_events as read_events
    from ..kernel.manifest import manifest_path as manifest_path
    from ..kernel.manifest import verify_manifest as verify_manifest
    from ..kernel.manifest import write_manifest as write_manifest
    from ..kernel.snapshot import rollback_to_tag as rollback_to_tag
    from ..maintenance import inspect_home as inspect_home
    from ..maintenance import prune_orphans as prune_orphans
    from ..maintenance import rotate_daemon_log as rotate_daemon_log
    from ..mcp.client import McpError as McpError
    from ..mcp.client import McpManager as McpManager
    from ..mcp.client import McpToolInfo as McpToolInfo
    from ..mcp.client import load_mcp_config as load_mcp_config
    from ..mcp.client import mcp_config_path as mcp_config_path
    from ..mcp.client import normalize_server as normalize_server
    from ..mcp.client import save_mcp_config as save_mcp_config
    from ..mcp.client import split_command as split_command
    from ..mcp.oauth import McpAuthRequired as McpAuthRequired
    from ..mcp.oauth import McpOAuthError as McpOAuthError
    from ..mcp.oauth import OAuthClient as OAuthClient
    from ..mcp.oauth import delete_state as delete_state
    from ..mcp.oauth import oauth_state_path as oauth_state_path
    from ..mcp.oauth import oauth_status as oauth_status
    from ..paths import auth_path as auth_path
    from ..paths import config_path as config_path
    from ..paths import ensure_home as ensure_home
    from ..paths import harness_dir as harness_dir
    from ..paths import siwah_home as siwah_home
    from ..paths import state_path as state_path
    from ..plugins import PluginError as PluginError
    from ..plugins import install_plugin as install_plugin
    from ..plugins import list_plugins as list_plugins
    from ..plugins import plugin_capabilities as plugin_capabilities
    from ..plugins import plugin_mcp_servers as plugin_mcp_servers
    from ..plugins import remove_plugin as remove_plugin
    from ..plugins import set_enabled as set_enabled
    from ..plugins import update_plugin as update_plugin
    from ..providers.base import ProviderError as ProviderError
    from ..providers.chatgpt_auth import ChatGPTAuth as ChatGPTAuth
    from ..providers.chatgpt_auth import ChatGPTSignInPending as ChatGPTSignInPending
    from ..providers.openai_responses import supports_chatgpt_login as supports_chatgpt_login
    from ..providers.openrouter_auth import OpenRouterLogin as OpenRouterLogin
    from ..providers.openrouter_auth import supports_browser_login as supports_browser_login
    from ..providers.profiles import ModelProfile as ModelProfile
    from ..providers.profiles import load_profile as load_profile
    from ..providers.profiles import merge_privacy as merge_privacy
    from ..providers.profiles import probe_model as probe_model
    from ..providers.profiles import save_profile as save_profile
    from ..providers.profiles import set_privacy as set_privacy
    from ..providers.registry import ProviderRegistry as ProviderRegistry
    from ..providers.registry import RoleRouter as RoleRouter
    from ..tui_install import TuiInstallError as TuiInstallError
    from ..tui_install import ensure_tui_binary as ensure_tui_binary
    from ..uninstall import UninstallError as UninstallError
    from ..uninstall import build_uninstall_plan as build_uninstall_plan
    from ..uninstall import execute_plan as execute_plan
    from ..uninstall import plan_lines as plan_lines
    from ..update import apply_update as apply_update
    from ..update import check_for_update as check_for_update
    from .launch import launch_tui as launch_tui
    from .plain_ui import JsonRenderer as JsonRenderer
    from .plain_ui import PlainRenderer as PlainRenderer
    from .serve import run_daemon as run_daemon

    def _chatgpt_connected() -> bool: ...
