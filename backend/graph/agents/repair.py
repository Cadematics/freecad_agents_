"""Agent 7: Repair Agent."""

from __future__ import annotations

from typing import Any, Callable

from langchain_core.messages import AIMessage

from backend.core.schemas import PartSpec
from backend.graph.llm import LLMProvider
from backend.graph.state import CADOrchestratorState
from backend.memory.store import ProjectMemoryStore


def make_repair_node(
    memory_store: ProjectMemoryStore,
    llm: LLMProvider,
) -> Callable[[CADOrchestratorState], dict[str, Any]]:
    """Create the Repair LangGraph node with bounded retries and failure-lesson logging."""

    def repair_node(state: CADOrchestratorState) -> dict[str, Any]:
        active_task = next((t for t in state.plan if t.status == "in_progress"), None)
        failed_agent = active_task.agent if active_task is not None else "cad_builder"
        spec = state.active_spec or PartSpec(description=state.user_prompt or "Parametric CAD part")
        errors = list(state.validation_errors)
        if not errors and state.verification is not None:
            errors = list(state.verification.errors)

        traceback_text = ""
        if state.latest_manifest is not None and state.latest_manifest.stderr:
            traceback_text = state.latest_manifest.stderr.strip()

        if state.retry_count >= state.max_retries:
            error_signature = ("; ".join(errors) if errors else "Unknown verification failure")[:240]
            memory_store.record_failure_lesson(
                job_id=spec.job_id,
                agent=failed_agent,
                error_signature=error_signature,
                fix_note=f"Stopped after reaching max retries ({state.max_retries}).",
            )
            updated_plan = [
                t.model_copy(update={"status": "failed"}) if t.status == "in_progress" else t
                for t in state.plan
            ]
            return {
                "plan": updated_plan,
                "next_route": "done",
                "messages": [
                    AIMessage(
                        content=(
                            f"Repair: Reached max retries ({state.max_retries}) for '{failed_agent}'. "
                            f"Stopping cleanly. Last error: {error_signature}"
                        )
                    )
                ],
            }

        lessons = memory_store.search_lessons(
            query=" ".join(errors[:2]),
            agent=failed_agent,
            limit=5,
        )
        proposal = llm.propose_repair(
            spec=spec,
            current_script=state.current_script,
            errors=errors,
            lessons=lessons,
            traceback_text=traceback_text,
        )

        # Always record the failure lesson in long-term SQLite project memory
        memory_store.record_failure_lesson(
            job_id=spec.job_id,
            agent=failed_agent,
            error_signature=proposal["error_signature"],
            fix_note=proposal["fix_note"],
        )

        live_llm_used = bool(proposal.get("live_llm_used", False))
        llm_provider = str(proposal.get("llm_provider", llm.provider_name))
        llm_model = str(proposal.get("llm_model", llm.model_name))
        fallback_reason = str(proposal.get("fallback_reason", ""))
        fallback_note = (
            f" [WARNING: LLM fallback ({llm_provider}/{llm_model}): {fallback_reason}]"
            if fallback_reason
            else ""
        )

        next_retry = state.retry_count + 1
        return {
            "current_script": proposal["patched_script"],
            "retry_count": next_retry,
            "validation_errors": [],
            "live_llm_used": live_llm_used,
            "llm_provider": llm_provider,
            "llm_model": llm_model,
            "fallback_reason": fallback_reason,
            "next_route": failed_agent,
            "messages": [
                AIMessage(
                    content=(
                        f"Repair: Recorded failure lesson and patched script (attempt {next_retry}/{state.max_retries}). "
                        f"Routing back to '{failed_agent}'. Fix: {proposal['fix_note']}{fallback_note}"
                    )
                )
            ],
        }

    return repair_node
