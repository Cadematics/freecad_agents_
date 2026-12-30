"""Agent 2: CAD Builder Agent."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from langchain_core.messages import AIMessage

from backend.core.schemas import ArtifactRef, PartSpec
from backend.graph.llm import LLMProvider
from backend.graph.state import CADOrchestratorState
from backend.mcp_bridge.executor import run_freecad_job
from backend.memory.store import ProjectMemoryStore


def _merge_artifacts(existing: list[ArtifactRef], new_refs: list[ArtifactRef]) -> list[ArtifactRef]:
    seen: dict[tuple[str, str, str], ArtifactRef] = {
        (a.run_id, a.kind, a.path): a for a in existing
    }
    for ref in new_refs:
        seen[(ref.run_id, ref.kind, ref.path)] = ref
    return list(seen.values())


def make_cad_builder_node(
    memory_store: ProjectMemoryStore,
    llm: LLMProvider,
    runs_root: Path | None = None,
    prefer_mcp: bool = True,
) -> Callable[[CADOrchestratorState], dict[str, Any]]:
    """Create the CAD Builder LangGraph node."""

    def cad_builder_node(state: CADOrchestratorState) -> dict[str, Any]:
        spec = state.active_spec or PartSpec(description=state.user_prompt or "Parametric CAD part")
        lessons = memory_store.search_lessons(query=spec.description, agent="cad_builder", limit=5)

        script_code = state.current_script.strip()
        if not script_code:
            gen = llm.generate_cad_script_with_meta(spec=spec, lessons=lessons)
            script_code = str(gen["script"])
            live_llm_used = bool(gen.get("live_llm_used", False))
            llm_provider = str(gen.get("llm_provider", llm.provider_name))
            llm_model = str(gen.get("llm_model", llm.model_name))
            cad_fallback = str(gen.get("fallback_reason", ""))
            if state.fallback_reason and cad_fallback and state.fallback_reason != cad_fallback:
                fallback_reason = f"planner: {state.fallback_reason}; cad_builder: {cad_fallback}"
            else:
                fallback_reason = cad_fallback or state.fallback_reason
        else:
            live_llm_used = bool(state.live_llm_used)
            llm_provider = state.llm_provider or llm.provider_name
            llm_model = state.llm_model or llm.model_name
            fallback_reason = state.fallback_reason

        manifest, new_artifacts = run_freecad_job(
            spec=spec,
            script_code=script_code,
            prefer_mcp=prefer_mcp,
            runs_root=runs_root,
        )

        updated_metrics = dict(manifest.metrics)
        updated_metrics["live_llm_used"] = live_llm_used
        updated_metrics["llm_provider"] = llm_provider
        updated_metrics["llm_model"] = llm_model
        if fallback_reason:
            updated_metrics["llm_fallback"] = True
            updated_metrics["fallback_reason"] = fallback_reason

        manifest = manifest.model_copy(
            update={
                "live_llm_used": live_llm_used,
                "llm_provider": llm_provider,
                "llm_model": llm_model,
                "fallback_reason": fallback_reason,
                "metrics": updated_metrics,
            }
        )
        manifest_path = Path(manifest.run_dir) / "manifest.json"
        if manifest_path.parent.exists():
            manifest_path.write_text(manifest.model_dump_json(indent=2), encoding="utf-8")

        if new_artifacts and state.thread_id:
            memory_store.register_artifacts(state.thread_id, new_artifacts)

        script_path = str(Path(manifest.run_dir) / "work" / "script.py")
        merged_artifacts = _merge_artifacts(state.artifacts, new_artifacts)

        bbox_str = f"{manifest.bbox.size}" if manifest.bbox else "none"
        llm_tag = f"{llm_provider}/{llm_model}" if llm_model else llm_provider
        fallback_note = f" [WARNING: LLM fallback: {fallback_reason}]" if fallback_reason else ""
        msg = (
            f"CAD Builder: Executed run {manifest.run_id} via {manifest.backend} "
            f"(status={manifest.status}, bbox={bbox_str}, artifacts={len(new_artifacts)}, "
            f"live_llm_used={live_llm_used}, llm={llm_tag}).{fallback_note}"
        )

        return {
            "active_spec": spec,
            "current_script": script_code,
            "script_path": script_path,
            "latest_manifest": manifest,
            "artifacts": merged_artifacts,
            "live_llm_used": live_llm_used,
            "llm_provider": llm_provider,
            "llm_model": llm_model,
            "fallback_reason": fallback_reason,
            "messages": [AIMessage(content=msg)],
        }

    return cad_builder_node
