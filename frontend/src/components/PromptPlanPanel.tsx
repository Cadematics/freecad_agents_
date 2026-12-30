import {
  AlertTriangle,
  CheckCircle2,
  Circle,
  Loader2,
  Play,
  ShieldCheck,
  Square,
  XCircle,
} from 'lucide-react';
import type { InterruptPayload, TaskItem } from '../types';

const PIPELINE_AGENTS = [
  'planner',
  'cad_builder',
  'mesh_prep',
  'simulation',
  'cam_export',
  'verifier',
  'repair',
] as const;

interface PromptPlanPanelProps {
  prompt: string;
  onPromptChange: (val: string) => void;
  preferMcp: boolean;
  onPreferMcpChange: (val: boolean) => void;
  isRunning: boolean;
  activeNode: string | null;
  visitedNodes: string[];
  plan: TaskItem[];
  approvalRequired: boolean;
  approvalReason: string;
  interrupts: InterruptPayload[];
  onRun: () => void;
  onStop: () => void;
  onApprove: (approved: boolean) => void;
}

const PRESETS = [
  {
    label: '80×40×6 Bracket',
    prompt: 'Create an 80x40x6mm bracket with a 5mm hole and export STEP and STL',
  },
  {
    label: 'Plate + Drawing',
    prompt: 'Create a 120x60x8mm mounting plate with a 6mm hole, techdraw 2D drawing and export STEP STL GLB',
  },
  {
    label: 'Fine Mesh + FEM Gate',
    prompt: 'Create an 80x40x6mm bracket with a 5mm hole, fine 1.5mm mesh, run static FEM stress simulation and export STL',
  },
];

export function PromptPlanPanel({
  prompt,
  onPromptChange,
  preferMcp,
  onPreferMcpChange,
  isRunning,
  activeNode,
  visitedNodes,
  plan,
  approvalRequired,
  approvalReason,
  interrupts,
  onRun,
  onStop,
  onApprove,
}: PromptPlanPanelProps) {
  const effectiveReason =
    interrupts[0]?.reason ||
    approvalReason ||
    'Expensive simulation or downstream operation requires human approval.';

  const renderStatusIcon = (status: string, isActive: boolean) => {
    if (isActive || status === 'in_progress') {
      return <Loader2 className="h-4 w-4 animate-spin text-sky-400" />;
    }
    if (status === 'done') {
      return <CheckCircle2 className="h-4 w-4 text-emerald-400" />;
    }
    if (status === 'failed') {
      return <XCircle className="h-4 w-4 text-rose-400" />;
    }
    return <Circle className="h-4 w-4 text-slate-600" />;
  };

  return (
    <aside className="flex h-full flex-col border-r border-slate-800 bg-slate-900/70">
      {/* Prompt Composer */}
      <div className="border-b border-slate-800 p-3.5">
        <div className="mb-2 flex items-center justify-between">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
            CAD Prompt Composer
          </h2>
          <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs text-slate-300">
            <input
              type="checkbox"
              checked={preferMcp}
              onChange={(e) => onPreferMcpChange(e.target.checked)}
              className="h-3.5 w-3.5 rounded border-slate-600 bg-slate-800 text-sky-500 focus:ring-sky-500"
            />
            prefer_mcp
          </label>
        </div>

        <textarea
          rows={4}
          value={prompt}
          onChange={(e) => onPromptChange(e.target.value)}
          placeholder="Describe a parametric CAD part, mesh, FEM analysis, or export..."
          className="w-full resize-none rounded-lg border border-slate-700 bg-slate-950 p-2.5 text-xs leading-relaxed text-slate-100 placeholder-slate-500 focus:border-sky-500 focus:outline-none"
        />

        <div className="mt-2 flex flex-wrap gap-1.5">
          {PRESETS.map((preset) => (
            <button
              key={preset.label}
              type="button"
              onClick={() => onPromptChange(preset.prompt)}
              className="rounded border border-slate-700/80 bg-slate-800/70 px-2 py-0.5 text-[11px] text-slate-300 hover:border-sky-500/50 hover:text-sky-300"
            >
              {preset.label}
            </button>
          ))}
        </div>

        <div className="mt-3 flex gap-2">
          {!isRunning ? (
            <button
              type="button"
              onClick={onRun}
              disabled={!prompt.trim()}
              className="flex flex-1 items-center justify-center gap-1.5 rounded-lg bg-sky-600 px-3 py-2 text-xs font-semibold text-white hover:bg-sky-500 disabled:cursor-not-allowed disabled:opacity-50"
            >
              <Play className="h-3.5 w-3.5 fill-current" />
              Run Multi-Agent Pipeline
            </button>
          ) : (
            <button
              type="button"
              onClick={onStop}
              className="flex flex-1 items-center justify-center gap-1.5 rounded-lg bg-rose-600 px-3 py-2 text-xs font-semibold text-white hover:bg-rose-500"
            >
              <Square className="h-3.5 w-3.5 fill-current" />
              Cancel Stream
            </button>
          )}
        </div>
      </div>

      {/* HITL Approval Banner */}
      {approvalRequired && (
        <div className="border-b border-amber-500/40 bg-amber-500/10 p-3.5">
          <div className="flex items-start gap-2">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
            <div className="min-w-0 flex-1">
              <p className="text-xs font-semibold text-amber-200">
                Approval Required (HITL Gate)
              </p>
              <p className="mt-1 text-[11px] leading-snug text-amber-100/80">
                {effectiveReason}
              </p>
              <div className="mt-2.5 flex gap-2">
                <button
                  type="button"
                  onClick={() => onApprove(true)}
                  className="inline-flex items-center gap-1 rounded-md bg-emerald-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-emerald-500"
                >
                  <ShieldCheck className="h-3.5 w-3.5" />
                  Approve
                </button>
                <button
                  type="button"
                  onClick={() => onApprove(false)}
                  className="inline-flex items-center gap-1 rounded-md bg-rose-600/80 px-2.5 py-1 text-xs font-medium text-white hover:bg-rose-500"
                >
                  <XCircle className="h-3.5 w-3.5" />
                  Reject
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Agent Pipeline Overview + Task Timeline */}
      <div className="flex-1 overflow-y-auto p-3.5">
        <div className="mb-3">
          <h3 className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
            Agent Pipeline Nodes
          </h3>
          <div className="flex flex-wrap gap-1.5">
            {PIPELINE_AGENTS.map((agent) => {
              const isActive = activeNode === agent;
              const wasVisited = visitedNodes.includes(agent);
              return (
                <span
                  key={agent}
                  className={`rounded-md px-2 py-0.5 font-mono text-[11px] ring-1 ${
                    isActive
                      ? 'bg-sky-500/20 text-sky-300 ring-sky-400'
                      : wasVisited
                        ? 'bg-emerald-500/15 text-emerald-300 ring-emerald-500/40'
                        : 'bg-slate-900 text-slate-500 ring-slate-800'
                  }`}
                >
                  {agent}
                </span>
              );
            })}
          </div>
        </div>

        <h3 className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
          Task Plan Timeline
        </h3>

        {plan.length === 0 ? (
          <div className="rounded-lg border border-dashed border-slate-800 p-4 text-center text-xs text-slate-500">
            Submit a prompt to generate a multi-agent execution plan.
          </div>
        ) : (
          <ol className="space-y-2">
            {plan.map((task) => {
              const isActive = activeNode === task.agent || task.status === 'in_progress';
              return (
                <li
                  key={task.id}
                  className={`rounded-lg border p-2.5 transition-colors ${
                    isActive
                      ? 'border-sky-500/60 bg-sky-500/10'
                      : task.status === 'done'
                        ? 'border-emerald-500/30 bg-slate-900/90'
                        : task.status === 'failed'
                          ? 'border-rose-500/40 bg-rose-500/10'
                          : 'border-slate-800 bg-slate-950/60'
                  }`}
                >
                  <div className="flex items-start gap-2">
                    <div className="mt-0.5 shrink-0">
                      {renderStatusIcon(task.status, isActive)}
                    </div>
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono text-xs font-semibold text-slate-200">
                          {task.id} · {task.agent}
                        </span>
                        <span
                          className={`rounded px-1.5 py-0.5 text-[10px] font-medium uppercase ${
                            task.status === 'done'
                              ? 'bg-emerald-500/20 text-emerald-300'
                              : task.status === 'in_progress'
                                ? 'bg-sky-500/20 text-sky-300'
                                : task.status === 'failed'
                                  ? 'bg-rose-500/20 text-rose-300'
                                  : 'bg-slate-800 text-slate-400'
                          }`}
                        >
                          {task.status === 'in_progress' ? 'running' : task.status}
                        </span>
                      </div>
                      <p className="mt-1 text-[11px] leading-snug text-slate-400">
                        {task.description}
                      </p>
                    </div>
                  </div>
                </li>
              );
            })}
          </ol>
        )}
      </div>
    </aside>
  );
}
