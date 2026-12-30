"""Agent 1: Planner / Supervisor Agent."""

from __future__ import annotations

from typing import Any, Callable

from langchain_core.messages import AIMessage

from backend.core.schemas import TaskItem
from backend.graph.llm import LLMProvider
from backend.graph.state import CADOrchestratorState
from backend.memory.store import ProjectMemoryStore


def _select_next_task(plan: list[TaskItem]) -> TaskItem | None:
    done_ids = {t.id for t in plan if t.status in ("done", "skipped")}
    for task in plan:
        if task.status == "pending" and all(dep in done_ids for dep in task.depends_on):
            return task
    return None


def make_planner_node(
    memory_store: ProjectMemoryStore,
    llm: LLMProvider,
) -> Callable[[CADOrchestratorState], dict[str, Any]]:
    """Create the Planner / Supervisor LangGraph node."""

    def planner_node(state: CADOrchestratorState) -> dict[str, Any]:
        # Initial planning pass when no plan exists yet
        if not state.plan:
            conventions = memory_store.get_conventions()
            lessons = memory_store.search_lessons(query=state.user_prompt, limit=5)
            planned = llm.plan_request(
                user_prompt=state.user_prompt,
                conventions=conventions,
                lessons=lessons,
            )
            plan: list[TaskItem] = planned["plan"]
            llm_meta: dict[str, Any] = planned.get("llm_meta", {})
            live_llm_used = bool(llm_meta.get("live_llm_used", False))
            llm_provider = str(llm_meta.get("llm_provider", llm.provider_name))
            llm_model = str(llm_meta.get("llm_model", llm.model_name))
            fallback_reason = str(llm_meta.get("fallback_reason", ""))
            fallback_note = (
                f" [WARNING: LLM fallback ({llm_provider}/{llm_model}): {fallback_reason}]"
                if fallback_reason
                else ""
            )

            next_task = _select_next_task(plan)
            if next_task is None:
                return {
                    "plan": plan,
                    "active_spec": planned["part_spec"],
                    "mesh_spec": planned["mesh_spec"],
                    "sim_spec": planned["sim_spec"],
                    "cam_spec": planned["cam_spec"],
                    "live_llm_used": live_llm_used,
                    "llm_provider": llm_provider,
                    "llm_model": llm_model,
                    "fallback_reason": fallback_reason,
                    "next_route": "done",
                    "messages": [AIMessage(content=f"Planner: No executable tasks generated.{fallback_note}")],
                }

            updated_plan = [
                t.model_copy(update={"status": "in_progress"}) if t.id == next_task.id else t
                for t in plan
            ]
            return {
                "plan": updated_plan,
                "active_spec": state.active_spec or planned["part_spec"],
                "mesh_spec": state.mesh_spec or planned["mesh_spec"],
                "sim_spec": state.sim_spec or planned["sim_spec"],
                "cam_spec": state.cam_spec or planned["cam_spec"],
                "live_llm_used": live_llm_used,
                "llm_provider": llm_provider,
                "llm_model": llm_model,
                "fallback_reason": fallback_reason,
                "retry_count": state.retry_count,
                "max_retries": state.max_retries,
                "next_route": next_task.agent,
                "messages": [
                    AIMessage(
                        content=(
                            f"Planner: Created {len(updated_plan)}-step plan "
                            f"({', '.join(t.agent for t in updated_plan)}). "
                            f"Routing to '{next_task.agent}' for task {next_task.id}."
                            f"{fallback_note}"
                        )
                    )
                ],
            }

        # Subsequent supervisor passes: pick the next pending task whose dependencies are satisfied
        in_progress = next((t for t in state.plan if t.status == "in_progress"), None)
        if in_progress is not None:
            return {
                "next_route": in_progress.agent,
                "messages": [
                    AIMessage(
                        content=f"Planner: Continuing task {in_progress.id} via '{in_progress.agent}'."
                    )
                ],
            }

        next_task = _select_next_task(state.plan)
        if next_task is None:
            return {
                "next_route": "done",
                "messages": [AIMessage(content="Planner: All planned tasks are complete.")],
            }

        updated_plan = [
            t.model_copy(update={"status": "in_progress"}) if t.id == next_task.id else t
            for t in state.plan
        ]
        return {
            "plan": updated_plan,
            "next_route": next_task.agent,
            "messages": [
                AIMessage(
                    content=f"Planner: Dispatching task {next_task.id} to '{next_task.agent}'."
                )
            ],
        }

    return planner_node
