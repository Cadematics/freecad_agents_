import {
  AlertCircle,
  CheckCircle2,
  Clock,
  Cpu,
  Loader2,
  XCircle,
} from "lucide-react";
import type { JobStatusResponse, PredictResponse } from "../types";

interface SimulationCardProps {
  job: JobStatusResponse | null;
  submitting: boolean;
  polling: boolean;
  error: string | null;
  prediction: PredictResponse | null;
}

function StatusPill({ status }: { status: JobStatusResponse["status"] }) {
  switch (status) {
    case "queued":
      return (
        <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-700 bg-slate-800 px-2.5 py-0.5 text-[11px] font-medium text-slate-200">
          <Clock className="h-3 w-3 text-slate-400" />
          Queued
        </span>
      );
    case "running":
      return (
        <span className="inline-flex items-center gap-1.5 rounded-full border border-sky-500/40 bg-sky-500/15 px-2.5 py-0.5 text-[11px] font-medium text-sky-300">
          <Loader2 className="h-3 w-3 animate-spin" />
          Running OpenFOAM
        </span>
      );
    case "done":
      return (
        <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-0.5 text-[11px] font-medium text-emerald-300">
          <CheckCircle2 className="h-3 w-3" />
          Verified (Done)
        </span>
      );
    case "failed":
      return (
        <span className="inline-flex items-center gap-1.5 rounded-full border border-rose-500/40 bg-rose-500/15 px-2.5 py-0.5 text-[11px] font-medium text-rose-300">
          <XCircle className="h-3 w-3" />
          Failed
        </span>
      );
  }
}

export function SimulationCard({
  job,
  submitting,
  polling,
  error,
  prediction,
}: SimulationCardProps) {
  const kpis = job?.kpis;

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/75 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Cpu className="h-4 w-4 text-emerald-400" />
          <h2 className="text-sm font-semibold text-slate-100">
            OpenFOAM CHT Verification
          </h2>
        </div>
        {job ? <StatusPill status={job.status} /> : null}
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

      {submitting && !job ? (
        <div className="mt-3 flex items-center gap-2 rounded-lg border border-slate-800 bg-slate-950/60 p-3.5 text-xs text-slate-300">
          <Loader2 className="h-4 w-4 animate-spin text-sky-400" />
          Submitting CFD verification job to POST /simulate…
        </div>
      ) : job ? (
        <div className="mt-3 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2 font-mono text-[11px] text-slate-400">
            <span>
              Job ID:{" "}
              <span className="text-slate-200">{job.job_id.slice(0, 12)}…</span>
            </span>
            {polling ? (
              <span className="inline-flex items-center gap-1.5 text-sky-300">
                <Loader2 className="h-3 w-3 animate-spin" />
                Polling GET /jobs/{job.job_id.slice(0, 8)}…
              </span>
            ) : job.kpis?.runtime_s != null ? (
              <span className="text-slate-300">
                Runtime: {job.kpis.runtime_s.toFixed(1)} s
              </span>
            ) : null}
          </div>

          {job.error ? (
            <div
              role="alert"
              className="flex items-start gap-2 rounded-lg border border-rose-500/40 bg-rose-950/40 p-3 text-xs text-rose-200"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
              <span>{job.error}</span>
            </div>
          ) : null}

          {kpis ? (
            <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
              <div className="rounded-lg border border-slate-800 bg-slate-950/75 p-3">
                <div className="text-[11px] text-slate-400">CFD R_th</div>
                <div className="mt-1 font-mono text-base font-bold text-amber-300 tabular-nums">
                  {kpis.R_th_C_W != null ? `${kpis.R_th_C_W.toFixed(4)}` : "—"}
                </div>
                <div className="text-[10px] text-slate-500">
                  °C/W
                  {prediction && kpis.R_th_C_W != null
                    ? ` (Δ ${(kpis.R_th_C_W - prediction.R_th_C_W.mean) >= 0 ? "+" : ""}${(
                        kpis.R_th_C_W - prediction.R_th_C_W.mean
                      ).toFixed(4)})`
                    : ""}
                </div>
              </div>

              <div className="rounded-lg border border-slate-800 bg-slate-950/75 p-3">
                <div className="text-[11px] text-slate-400">CFD ΔP</div>
                <div className="mt-1 font-mono text-base font-bold text-sky-300 tabular-nums">
                  {kpis.dP_Pa != null ? `${kpis.dP_Pa.toFixed(4)}` : "—"}
                </div>
                <div className="text-[10px] text-slate-500">
                  Pa
                  {prediction && kpis.dP_Pa != null
                    ? ` (Δ ${(kpis.dP_Pa - prediction.dP_Pa.mean) >= 0 ? "+" : ""}${(
                        kpis.dP_Pa - prediction.dP_Pa.mean
                      ).toFixed(4)})`
                    : ""}
                </div>
              </div>

              <div className="rounded-lg border border-slate-800 bg-slate-950/75 p-3">
                <div className="text-[11px] text-slate-400">T_max</div>
                <div className="mt-1 font-mono text-base font-bold text-slate-100 tabular-nums">
                  {kpis.T_max_K != null ? `${kpis.T_max_K.toFixed(2)} K` : "—"}
                </div>
                <div className="text-[10px] text-slate-500">
                  {kpis.T_max_K != null
                    ? `${(kpis.T_max_K - 273.15).toFixed(1)} °C`
                    : ""}
                </div>
              </div>

              <div className="rounded-lg border border-slate-800 bg-slate-950/75 p-3">
                <div className="text-[11px] text-slate-400">Convergence</div>
                <div
                  className={`mt-1 font-mono text-base font-bold ${
                    kpis.converged ? "text-emerald-300" : "text-rose-300"
                  }`}
                >
                  {kpis.converged ? "Converged" : "Diverged"}
                </div>
                <div className="text-[10px] text-slate-500">
                  {kpis.runtime_s != null
                    ? `${kpis.runtime_s.toFixed(1)} s wall`
                    : "—"}
                </div>
              </div>
            </div>
          ) : null}
        </div>
      ) : (
        <p className="mt-3 rounded-lg border border-dashed border-slate-800 bg-slate-950/40 p-4 text-xs text-slate-400">
          Click <strong className="text-slate-200">Verify in OpenFOAM</strong>{" "}
          to launch a conjugate heat transfer CFD run (<code>POST /simulate</code>
          ) and automatically poll <code>GET /jobs/&#123;job_id&#125;</code>{" "}
          until completion.
        </p>
      )}
    </section>
  );
}
