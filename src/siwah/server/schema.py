"""HTTP and SSE schemas. These are the source for the generated TypeScript types."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..core.questions import Question
from ..core.types import ToolCall


class Capabilities(BaseModel):
    sse_resume: bool = True
    permission_modes: list[str] = Field(default_factory=lambda: ["ask", "auto-edit", "yolo"])
    permission_profile: str = "default"
    features: list[str] = Field(default_factory=list)


class SessionExportResponse(BaseModel):
    filename: str
    content: str
    warnings: list[str]


class BuddyStatus(BaseModel):
    enabled: bool = False
    visible: bool = True
    notifications: bool = False
    muted: bool = False
    notification_frequency: Literal["low", "normal", "high"] = "normal"
    style: Literal["minimal", "sprite"] = "minimal"
    read_only: bool = True


class BuddyHistoryItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4_000)


class BuddyChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=8_000)
    selected_context: str | None = Field(default=None, max_length=8_000)
    history: list[BuddyHistoryItem] = Field(default_factory=list, max_length=12)


class BuddyChatResponse(BaseModel):
    reply: str
    provider: str
    model: str
    read_only: bool = True
    handoff_available: bool = True


class MetaResponse(BaseModel):
    name: str = "siwah"
    version: str
    protocol: str = "0.1"
    daemon_started_at: str
    default_effort: str | None = None
    config_warnings: list[str] | None = None
    capabilities: Capabilities
    buddy: BuddyStatus | None = None


class CreateSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cwd: str | None = None
    model: str | None = None
    mode: Literal["build", "plan"] = "build"
    title: str | None = None


class QueuedPromptSummary(BaseModel):
    id: str
    preview: str
    attachment_count: int
    blocked_reason: str | None = None


class PromptQueue(BaseModel):
    event_seq: int
    items: list[QueuedPromptSummary]


class SessionResponse(BaseModel):
    id: str
    title: str | None = None
    cwd: str
    model: str | None = None
    mode: str
    status: str
    created_at: str
    updated_at: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    last_event_seq: int | None = None
    prompt_queue: PromptQueue | None = None


class SessionListResponse(BaseModel):
    sessions: list[SessionResponse]


class MessageDiff(BaseModel):
    path: str
    patch: str


class MessageAttachment(BaseModel):
    mime: str
    data: str = Field(max_length=16_000_000)
    name: str | None = None


class QueuedPromptResponse(BaseModel):
    id: str
    content: str
    attachments: list[MessageAttachment]


class ToolCallOutcome(BaseModel):
    status: Literal["ok", "error", "cancelled", "skipped"]
    error: str | None = None
    duration_ms: float | None = None


class MessageView(BaseModel):
    id: str
    seq: int
    role: str
    content: str | None = None
    reasoning: str | None = None
    attachments: list[MessageAttachment] = Field(default_factory=list)
    tool_calls: list[ToolCall] = Field(default_factory=list)
    tool_call_id: str | None = None
    tool_outputs: dict[str, str] = Field(default_factory=dict)
    tool_edited: dict[str, bool] = Field(default_factory=dict)
    tool_outcomes: dict[str, ToolCallOutcome] = Field(default_factory=dict)
    diffs: list[MessageDiff] = Field(default_factory=list)
    created_at: str
    delivery: Literal["unapplied"] | None = None


class MessageListResponse(BaseModel):
    messages: list[MessageView]


class ContextSection(BaseModel):
    name: str
    tokens: int = 0
    detail: str = ""


class BranchSummaryResponse(BaseModel):
    session_id: str
    title: str | None = None
    forked_from: str | None = None
    branch_root: str | None = None
    fork_point_seq: int | None = None
    messages: int = 0
    summary: str = ""
    tokens: int = 0


class ContextBreakdownResponse(BaseModel):
    sections: list[ContextSection] = Field(default_factory=list)
    total: int = 0
    context_window: int | None = None
    context_percent: float | None = None
    provider_input_tokens: int | None = None
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cache_hit_percent: float | None = None
    uncached_input_tokens: int | None = None
    cost: float = 0.0
    allowance: float = 0.0


class UsageResponse(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cache_hit_percent: float | None = None
    uncached_input_tokens: int | None = None
    avg_input_tokens: float | None = None
    allowance: float = 0.0
    cost: float = 0.0
    allowance_steps: int | None = None
    cost_steps: int | None = None
    list_cost: float = 0.0
    steps: int = 0
    context_window: int | None = None
    context_tokens: int | None = None
    context_percent: float | None = None


class McpServerStatus(BaseModel):
    name: str
    transport: str
    description: str = ""
    enabled: bool = True
    valid: bool = True
    status: str
    tools: list[str] = Field(default_factory=list)
    latency_ms: float | None = None
    error: str | None = None


class McpStatusResponse(BaseModel):
    servers: list[McpServerStatus] = Field(default_factory=list)


class UpdateSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str | None = None
    mode: Literal["build", "plan"] | None = None
    title: str | None = None
    effort: Literal["minimal", "low", "medium", "high", "xhigh", "max", "off"] | None = None


class EffortRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    effort: Literal["minimal", "low", "medium", "high", "xhigh", "max", "off"] | None = None


class EffortResponse(BaseModel):
    effort: str | None = None


class PermissionModeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["ask", "auto-edit", "yolo"]


class PermissionModeResponse(BaseModel):
    mode: str


class ForkSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = None
    checkpoint_id: str | None = None


class ForkSessionResponse(BaseModel):
    session: SessionResponse


class FileListResponse(BaseModel):
    files: list[str] = Field(default_factory=list)


class SkillInfo(BaseModel):
    name: str
    description: str = ""


class SkillListResponse(BaseModel):
    skills: list[SkillInfo] = Field(default_factory=list)


class SkillContentResponse(SkillInfo):
    content: str = ""
    path: str | None = None


class MemoryFileInfo(BaseModel):
    path: str
    content: str = ""
    exists: bool = False


class MemoryResponse(BaseModel):
    user: MemoryFileInfo
    project: MemoryFileInfo
    quick: MemoryFileInfo


class LearningSkill(BaseModel):
    name: str
    description: str = ""
    state: str = "active"
    use_count: int = 0
    created_by: str = "unknown"


class LearningLesson(BaseModel):
    cue: str
    lesson: str
    confidence: str = "medium"
    source: str = "user"
    created: str = ""


class LearningGraphResponse(BaseModel):
    skills: list[LearningSkill] = Field(default_factory=list)
    lessons: list[LearningLesson] = Field(default_factory=list)


class InitMemoryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cwd: str


class InitMemoryResponse(BaseModel):
    path: str
    created: bool
    content: str


class QuickNoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1)


class QuickNoteResponse(BaseModel):
    path: str
    changed: bool


class TeamTaskView(BaseModel):
    id: str
    title: str
    description: str = ""
    status: str = "todo"
    owner: str | None = None
    result: str = ""
    created_at: str = ""
    updated_at: str = ""


class TeamMemberView(BaseModel):
    name: str
    session_id: str
    role: str = "general"
    task_id: str | None = None
    status: str = "running"
    created_at: str = ""


class TeamMessageView(BaseModel):
    id: str
    sender_id: str = ""
    sender_name: str = ""
    recipient: str = ""
    text: str = ""
    created_at: str = ""
    read: bool = False


class TeamBoardResponse(BaseModel):
    team_id: str
    tasks: list[TeamTaskView] = Field(default_factory=list)
    members: list[TeamMemberView] = Field(default_factory=list)
    messages: list[TeamMessageView] = Field(default_factory=list)


class TaskView(BaseModel):
    id: str
    type: str
    parent_session_id: str
    child_session_id: str | None = None
    originating_tool_call_id: str | None = None
    title: str = ""
    description: str = ""
    status: Literal["pending", "running", "completed", "failed", "cancelled"]
    progress_message: str | None = None
    created_at: str
    started_at: str | None = None
    updated_at: str
    completed_at: str | None = None
    output_reference: dict[str, Any] = Field(default_factory=dict)
    output_preview: str | None = None
    error: str | None = None
    cancel_supported: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)


class TaskListResponse(BaseModel):
    tasks: list[TaskView] = Field(default_factory=list)


class TaskOutputResponse(BaseModel):
    task_id: str
    kind: str
    available: bool
    text: str = ""
    offset: int = 0
    bytes: int = 0
    truncated: bool = False
    complete: bool = True
    preview: str | None = None
    child_session_id: str | None = None
    output_reference: dict[str, Any] = Field(default_factory=dict)


class AuthProviderStatus(BaseModel):
    provider: str
    api: str = "openai_chat"
    scheme: str = "bearer"
    env: str | None = None
    env_set: bool = False
    file_set: bool = False
    browser_login: bool | None = None
    browser_method: Literal["chatgpt", "openrouter"] | None = None


class AuthStatusResponse(BaseModel):
    providers: list[AuthProviderStatus] = Field(default_factory=list)


class AuthLoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str
    api_key: str = Field(min_length=1)


class AuthBrowserStartResponse(BaseModel):
    flow_id: str
    url: str


class AuthBrowserFinishRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    flow_id: str = Field(min_length=1, max_length=128)
    code: str | None = Field(default=None, min_length=1, max_length=2048)


class AuthBrowserStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: str | None = Field(default=None, min_length=1, max_length=2048)


class ChatGPTAccount(BaseModel):
    client_id: str
    label: str
    active: bool
    connected: bool


class ChatGPTAccountsResponse(BaseModel):
    accounts: list[ChatGPTAccount]


class ChatGPTSignOutResponse(BaseModel):
    revoked: bool


class ShellRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    command: str = Field(min_length=1)
    approved: bool = False
    timeout_s: float = 120.0


class ShellResponse(BaseModel):
    ok: bool
    output: str = ""
    exit_code: int | None = None
    permission_required: bool = False
    preview: str | None = None


class RunTimingResponse(BaseModel):
    run_id: str
    durations: dict[str, float]


class SendMessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = ""
    steer_run_id: str | None = None
    attachments: list[MessageAttachment] = Field(default_factory=list)

    @model_validator(mode="after")
    def _content_or_attachment(self) -> SendMessageRequest:
        if not self.content.strip() and not self.attachments:
            raise ValueError("content or attachments is required")
        if self.steer_run_id is not None and (not self.content.strip() or self.attachments):
            raise ValueError("Steering requires text without attachments")
        return self


class SendMessageResponse(BaseModel):
    session_id: str
    run_id: str
    event_id: int
    status: str = "running"
    message_id: str | None = None


class PermissionDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["once", "session", "always", "deny"]
    reason: str | None = None


class QuestionRequest(Question):
    request_id: str
    tool_call_id: str | None = None
    subagent: str | None = Field(
        default=None, description="Child subagent name when a child asked the question."
    )
    session_id: str | None = Field(
        default=None, description="Child subagent session ID when a child asked the question."
    )
    task_call_id: str | None = Field(
        default=None, description="Parent task tool call ID for a child subagent question."
    )


class QuestionReply(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    answer: str | None = Field(default=None, max_length=4000)
    dismissed: bool = False

    @model_validator(mode="after")
    def one_choice(self) -> QuestionReply:
        if self.dismissed == (self.answer is not None):
            raise ValueError("Supply an answer or dismiss the question")
        return self


class PermissionDecisionResponse(BaseModel):
    request_id: str
    decision: str
    accepted: bool


class ModelSummary(BaseModel):
    id: str
    name: str | None = None
    context_window: int | None = None
    max_output: int | None = None
    supports_tools: bool | None = None
    supports_reasoning: bool | None = None
    efforts: list[str] = Field(default_factory=list)
    native_api: str | None = None
    privacy: dict[str, Any] = Field(default_factory=dict)
    pricing: dict[str, Any] = Field(default_factory=dict)


class ProviderModels(BaseModel):
    provider: str
    models: list[ModelSummary] = Field(default_factory=list)
    error: str | None = None


class ModelCatalogResponse(BaseModel):
    providers: list[ProviderModels] = Field(default_factory=list)
    roles: dict[str, str] = Field(default_factory=dict)


class EventData(BaseModel):
    """Typed envelope for SSE data. The event type selects the fields."""

    model_config = ConfigDict(extra="allow")


class EventEnvelope(BaseModel):
    v: int = 1
    id: str
    seq: int
    type: str
    session_id: str
    turn_id: str | None = None
    ts: str
    data: dict[str, Any] = Field(default_factory=dict)


class EventSchemaResponse(BaseModel):
    """Schema introspection: the event envelope shape used by the SSE stream."""

    events: list[EventEnvelope] = Field(default_factory=list)


class ErrorDetail(BaseModel):
    code: str
    message: str
    retryable: bool = False
    details: dict[str, Any] | None = None


class ErrorResponse(BaseModel):
    error: ErrorDetail


class CheckpointSummary(BaseModel):
    id: str
    label: str | None = None
    commit: str | None = None
    created_at: str


class CheckpointListResponse(BaseModel):
    checkpoints: list[CheckpointSummary] = Field(default_factory=list)


class ChangeFile(BaseModel):
    path: str
    old_path: str | None = None
    status: str
    patch: str
    truncated: bool = False


class ChangesResponse(BaseModel):
    scope: str
    files: list[ChangeFile]
    base: str | None = None
    end: str | None = None
    available: bool
    truncated: bool = False


class SelectedUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    action: Literal["choices", "preview", "apply"]
    base: str = Field(min_length=1, max_length=100)
    end: str = Field(min_length=1, max_length=100)
    path: str = Field(min_length=1, max_length=4096)
    hunk: int | None = Field(default=None, ge=0)
    token: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class SelectedUndoResponse(BaseModel):
    hunks: list[str] = Field(default_factory=list)
    patch: str | None = None
    token: str | None = None
    checkpoint_id: str | None = None


class CheckpointCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str | None = None


class RewindRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    checkpoint_id: str | None = None
    steps: int = 1
    confirm: bool = False


class RewindResponse(BaseModel):
    ok: bool = True
    checkpoint: CheckpointSummary


class CompactResponse(BaseModel):
    summary: str
    through_seq: int
    before_tokens: int
    after_tokens: int


class PlanResponse(BaseModel):
    path: str
    content: str = ""
    exists: bool = False


class ToolOutputResponse(BaseModel):
    tool_call_id: str
    name: str
    output: str = ""
    handle: str | None = None


class CommandInfo(BaseModel):
    name: str
    description: str
    body: str


class CommandListResponse(BaseModel):
    commands: list[CommandInfo] = Field(default_factory=list)


class UpdateStatusResponse(BaseModel):
    current: str
    latest: str | None = None
    available: bool = False
    repo: str | None = None
    branch: str | None = None
    source: str | None = None
    commits_behind: int = 0
    checked_at: str = ""
    error: str | None = None
    can_apply: bool = False
    detail: str | None = None


class UpdateApplyResponse(BaseModel):
    ok: bool
    from_version: str
    to_version: str | None = None
    detail: str = ""
    restart_required: bool = False
    steps: list[str] = Field(default_factory=list)


class OkResponse(BaseModel):
    ok: bool = True
