import { AlertCircle, Sparkles } from "lucide-react";
import type { OptimizeCandidate, OptimizeResponse } from "../types";

interface ParetoTableProps {
  optimization: OptimizeResponse | null;
  selectedRank: number | null;
  loading: boolean;
  error: string | null;
  onSelectCandidate: (candidate: OptimizeCandidate) => void;
}

export function ParetoTable({
  optimization,
  selectedRank,
  loading,
  error,
  onSelectCandidate,
}: ParetoTableProps) {
  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/75 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Sparkles className="h-4 w-4 text-amber-400" />
          <h2 className="text-sm font-semibold text-slate-100">
            Top 5 Pareto Candidates
          </h2>
        </div>
        {optimization ? (
          <span className="font-mono text-[11px] text-slate-400">
            Evaluated {optimization.n_evaluated.toLocaleString()} designs · w_th=
            {optimization.thermal_weight.toFixed(2)}
          </span>
        ) : null}
      </div>

      {error ? (
        <div
          role="alert"
          className="mt-3 flex items-start gap-2 rounded-lg border border-rose-500/40 bg-rose-950/40 p-3 text-xs text-rose-200"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
          <span>{error}</span>
        </div>
      ) : null}

      {loading ? (
        <div className="mt-3 space-y-2">
          {Array.from({ length: 5 }).map((_, i) => (
            <div
              key={i}
              className="h-10 animate-pulse rounded-lg border border-slate-800 bg-slate-950/60"
            />
          ))}
        </div>
      ) : optimization && optimization.candidates.length > 0 ? (
        <div className="mt-3 overflow-x-auto rounded-lg border border-slate-800">
          <table className="w-full min-w-[740px] border-collapse text-left text-xs">
            <thead>
              <tr className="border-b border-slate-800 bg-slate-950/90 text-[11px] uppercase tracking-wider text-slate-400">
                <th className="px-3 py-2.5 font-medium">Rank</th>
                <th className="px-3 py-2.5 font-medium">Score</th>
                <th className="px-3 py-2.5 font-medium">Fins</th>
                <th className="px-3 py-2.5 font-medium">H (mm)</th>
                <th className="px-3 py-2.5 font-medium">Gap (mm)</th>
                <th className="px-3 py-2.5 font-medium">Thick (mm)</th>
                <th className="px-3 py-2.5 font-medium">v (m/s)</th>
                <th className="px-3 py-2.5 font-medium">Fan Δx (mm)</th>
                <th className="px-3 py-2.5 font-medium">R_th (°C/W, ±2σ)</th>
                <th className="px-3 py-2.5 font-medium">ΔP (Pa, ±2σ)</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/80 font-mono tabular-nums">
              {optimization.candidates.map((cand) => {
                const isSelected = selectedRank === cand.rank;
                return (
                  <tr
                    key={cand.rank}
                    onClick={() => onSelectCandidate(cand)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        onSelectCandidate(cand);
                      }
                    }}
                    tabIndex={0}
                    role="button"
                    aria-pressed={isSelected}
                    className={`cursor-pointer transition-colors focus-visible:outline-2 focus-visible:outline-sky-400 ${
                      isSelected
                        ? "bg-sky-500/15 text-slate-100"
                        : "bg-slate-950/35 text-slate-300 hover:bg-slate-800/70"
                    }`}
                  >
                    <td className="px-3 py-2.5">
                      <span
                        className={`inline-flex h-5 w-5 items-center justify-center rounded-full text-[11px] font-bold ${
                          cand.rank === 1
                            ? "bg-amber-500/25 text-amber-300"
                            : "bg-slate-800 text-slate-300"
                        }`}
                      >
                        {cand.rank}
                      </span>
                    </td>
                    <td className="px-3 py-2.5 text-slate-200">
                      {cand.score.toFixed(4)}
                    </td>
                    <td className="px-3 py-2.5">{cand.num_fins}</td>
                    <td className="px-3 py-2.5">
                      {cand.config.fin_height_mm.toFixed(1)}
                    </td>
                    <td className="px-3 py-2.5">
                      {cand.config.fin_spacing_mm.toFixed(2)}
                    </td>
                    <td className="px-3 py-2.5">
                      {cand.config.fin_thickness_mm.toFixed(2)}
                    </td>
                    <td className="px-3 py-2.5">
                      {cand.config.inlet_velocity_ms.toFixed(2)}
                    </td>
                    <td className="px-3 py-2.5">
                      {cand.config.fan_offset_x_mm >= 0 ? "+" : ""}
                      {cand.config.fan_offset_x_mm.toFixed(1)}
                    </td>
                    <td className="px-3 py-2.5">
                      <div className="font-semibold text-amber-300">
                        {cand.R_th_C_W.mean.toFixed(4)}
                      </div>
                      <div className="text-[10px] text-slate-400">
                        [{cand.R_th_C_W.lower_2sigma.toFixed(3)},{" "}
                        {cand.R_th_C_W.upper_2sigma.toFixed(3)}]
                      </div>
                    </td>
                    <td className="px-3 py-2.5">
                      <div className="font-semibold text-sky-300">
                        {cand.dP_Pa.mean.toFixed(4)}
                      </div>
                      <div className="text-[10px] text-slate-400">
                        [{cand.dP_Pa.lower_2sigma.toFixed(3)},{" "}
                        {cand.dP_Pa.upper_2sigma.toFixed(3)}]
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <div className="border-t border-slate-800 bg-slate-950/70 px-3 py-1.5 text-[11px] text-slate-400">
            Click any candidate row to load its geometry into the sliders and 3D
            preview.
          </div>
        </div>
      ) : (
        <p className="mt-3 rounded-lg border border-dashed border-slate-800 bg-slate-950/40 p-4 text-xs text-slate-400">
          Adjust <code className="text-amber-300">thermal_weight</code> and
          click <strong className="text-slate-200">Optimize</strong> to find the
          top 5 Pareto-weighted heatsink designs.
        </p>
      )}
    </section>
  );
}
