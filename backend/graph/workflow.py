"""Multi-agent LangGraph workflow assembly for FreeCAD orchestration."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph

from backend.core.config import settings
from backend.graph.agents.cad_builder import make_cad_builder_node
from backend.graph.agents.cam_export import make_cam_export_node
from backend.graph.agents.mesh_prep import make_mesh_prep_node
from backend.graph.agents.planner_supervisor import make_planner_node
from backend.graph.agents.repair import make_repair_node
from backend.graph.agents.simulation import make_simulation_node
from backend.graph.agents.verifier import make_verifier_node
from backend.graph.llm import LLMProvider
from backend.graph.state import CADOrchestratorState
from backend.memory.checkpointer import build_sqlite_checkpointer
from backend.memory.store import ProjectMemoryStore

SPECIALIST_ROUTES = {
    "cad_builder": "cad_builder",
    "mesh_prep": "mesh_prep",
    "simulation": "simulation",
    "cam_export": "cam_export",
    "done": END,
    "end": END,
    "": END,
}

VERIFIER_ROUTES = {
    "repair": "repair",
    "planner": "planner",
    "done": END,
    "end": END,
    "": END,
}

REPAIR_ROUTES = {
    "cad_builder": "cad_builder",
    "mesh_prep": "mesh_prep",
    "simulation": "simulation",
    "cam_export": "cam_export",
    "planner": "planner",
    "done": END,
    "end": END,
    "": END,
}


def _route_from_state(state: CADOrchestratorState) -> str:
    return state.next_route or "done"


def build_workflow(
    checkpointer: BaseCheckpointSaver | None = None,
    memory_store: ProjectMemoryStore | None = None,
    llm_provider: LLMProvider | None = None,
    runs_root: Path | None = None,
    prefer_mcp: bool = True,
) -> Any:
    """Assemble and compile the 7-agent FreeCAD LangGraph StateGraph."""
    store = memory_store or ProjectMemoryStore(settings.MEMORY_DB)
    saver = checkpointer or build_sqlite_checkpointer(settings.CHECKPOINT_DB)
    llm = llm_provider or LLMProvider()

    builder = StateGraph(CADOrchestratorState)

    builder.add_node("planner", make_planner_node(store, llm))
    builder.add_node(
        "cad_builder",
        make_cad_builder_node(store, llm, runs_root=runs_root, prefer_mcp=prefer_mcp),
    )
    builder.add_node("mesh_prep", make_mesh_prep_node(store))
    builder.add_node("simulation", make_simulation_node(store))
    builder.add_node("cam_export", make_cam_export_node(store))
    builder.add_node("verifier", make_verifier_node())
    builder.add_node("repair", make_repair_node(store, llm))

    builder.add_edge(START, "planner")
    builder.add_conditional_edges("planner", _route_from_state, SPECIALIST_ROUTES)

    for specialist in ("cad_builder", "mesh_prep", "simulation", "cam_export"):
        builder.add_edge(specialist, "verifier")

    builder.add_conditional_edges("verifier", _route_from_state, VERIFIER_ROUTES)
    builder.add_conditional_edges("repair", _route_from_state, REPAIR_ROUTES)

    return builder.compile(checkpointer=saver)
