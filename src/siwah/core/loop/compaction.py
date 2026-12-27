"""Automatic context compaction policy and tracking for a run."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ...tools.base import ToolContext
from ...tools.filestate import sync_file_read_visibility
from ..context import ContextManager, ContextState
from ..storage import Session
from ..task_budget import TaskBudget, TaskBudgetExceeded
from ..types import Message, ToolSpec
from .models import EventSink

if TYPE_CHECKING:
    from .agent import AgentLoop

MAX_AUTO_COMPACTIONS = 12
MAX_COMPACTION_NO_PROGRESS = 2
MAX_COMPACTION_FAILURES = 2


class CompactionTracker:
    """Track compaction budget, progress, and failures across a run."""

    def __init__(
        self,
        *,
        agent: AgentLoop,
        session: Session,
        context: ToolContext,
        context_manager: ContextManager,
        emit: EventSink,
        tools: list[ToolSpec],
        model_ref: str | None,
        task_budget: TaskBudget | None,
        include_reasoning: bool,
    ) -> None:
        self.agent = agent
        self.session = session
        self.context = context
        self.context_manager = context_manager
        self.emit = emit
        self.tools = tools
        self.model_ref = model_ref
        self.task_budget = task_budget
        self.include_reasoning = include_reasoning
        self.compactions = 0
        self.no_progress = 0
        self.failures = 0

    def can_auto_compact(self, tokens: int, context_window: int | None) -> bool:
        return (
            self.compactions < MAX_AUTO_COMPACTIONS
            and self.no_progress < MAX_COMPACTION_NO_PROGRESS
            and self.failures < MAX_COMPACTION_FAILURES
            and self.context_manager.should_compact(tokens, context_window)
        )

    @property
    def can_attempt_reactive(self) -> bool:
        return self.compactions < MAX_AUTO_COMPACTIONS

    async def compact(
        self,
        messages: list[Message],
        *,
        before_tokens: int,
        context_window: int | None,
        pruned: int,
    ) -> tuple[list[Message], ContextState] | None:
        try:
            compacted_messages = await self.agent._compact(
                self.session,
                messages,
                self.context,
                self.context_manager,
                self.emit,
                model_ref=self.model_ref,
                task_budget=self.task_budget,
            )
        except TaskBudgetExceeded:
            raise
        except Exception:
            self.failures += 1
            return None
        self.compactions += 1
        sync_file_read_visibility(compacted_messages, self.context.file_states)
        new_state = self.context_manager.state(
            compacted_messages,
            system_prompt=compacted_messages[0].content or "",
            tools=self.tools,
            context_window=context_window,
            pruned=pruned,
            compacted=True,
            include_reasoning=self.include_reasoning,
        )
        if new_state.tokens < before_tokens:
            self.no_progress = 0
            self.failures = 0
        else:
            self.no_progress += 1
        return compacted_messages, new_state
