import { Activity, Cpu, Plus, RefreshCw } from 'lucide-react';
import type { HealthResponse } from '../types';

interface TopBarProps {
  health: HealthResponse | null;
  healthError: string;
  threadId: string;
  knownThreads: string[];
  onSelectThread: (id: string) => void;
  onNewThread: () => void;
  onRefreshHealth: () => void;
}

export function TopBar({
  health,
  healthError,
  threadId,
  knownThreads,
  onSelectThread,
  onNewThread,
  onRefreshHealth,
}: TopBarProps) {
  const apiOnline = Boolean(health && health.status === 'ok');
  const mcpOnline = Boolean(health?.mcp_reachable);

  return (
    <header className="flex items-center justify-between gap-4 border-b border-slate-800 bg-slate-900/95 px-4 py-2.5">
      <div className="flex items-center gap-3">
        <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-sky-500/15 text-sky-400 ring-1 ring-sky-500/30">
          <Cpu className="h-4 w-4" />
        </div>
        <div>
          <h1 className="text-sm font-semibold tracking-wide text-slate-100">
            FreeCAD Agent Workbench
          </h1>
          <p className="text-[11px] text-slate-400">
            Multi-Agent LangGraph CAD / Mesh / FEM / CAM Orchestrator
          </p>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2.5">
        <span
          className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium ring-1 ${
            apiOnline
              ? 'bg-emerald-500/10 text-emerald-300 ring-emerald-500/30'
              : 'bg-rose-500/10 text-rose-300 ring-rose-500/30'
          }`}
          title={healthError || 'FastAPI Backend Health'}
        >
          <span
            className={`h-2 w-2 rounded-full ${apiOnline ? 'bg-emerald-400' : 'bg-rose-400'}`}
          />
          Backend API
        </span>

        <span
          className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium ring-1 ${
            mcpOnline
              ? 'bg-sky-500/10 text-sky-300 ring-sky-500/30'
              : 'bg-amber-500/10 text-amber-300 ring-amber-500/30'
          }`}
        >
          <Activity className="h-3 w-3" />
          FreeCAD MCP :{health?.mcp_port ?? 9875}
          {mcpOnline && health?.freecad_version ? ` (v${health.freecad_version})` : ' (Fallback)'}
        </span>

        {health?.llm_mode && (
          <span className="rounded-full bg-slate-800 px-2.5 py-1 text-[11px] font-mono text-slate-300 ring-1 ring-slate-700">
            LLM: {health.llm_mode}
          </span>
        )}

        <button
          type="button"
          onClick={onRefreshHealth}
          className="rounded-md border border-slate-700 bg-slate-800/80 p-1.5 text-slate-300 hover:border-slate-600 hover:text-white"
          title="Refresh health status"
        >
          <RefreshCw className="h-3.5 w-3.5" />
        </button>

        <div className="h-5 w-px bg-slate-800" />

        <div className="flex items-center gap-1.5">
          <label htmlFor="thread-select" className="text-xs text-slate-400">
            Thread
          </label>
          <select
            id="thread-select"
            value={threadId}
            onChange={(e) => onSelectThread(e.target.value)}
            className="rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1 font-mono text-xs text-slate-200 focus:border-sky-500 focus:outline-none"
          >
            {knownThreads.map((id) => (
              <option key={id} value={id}>
                {id}
              </option>
            ))}
          </select>
          <button
            type="button"
            onClick={onNewThread}
            className="inline-flex items-center gap-1 rounded-md bg-sky-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-sky-500"
          >
            <Plus className="h-3.5 w-3.5" />
            New Thread
          </button>
        </div>
      </div>
    </header>
  );
}
