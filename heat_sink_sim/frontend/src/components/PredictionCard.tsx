import { Activity, AlertCircle, Gauge, Loader2, Thermometer } from "lucide-react";
import type { PredictResponse, TargetPrediction } from "../types";

interface PredictionCardProps {
  prediction: PredictResponse | null;
  loading: boolean;
  error: string | null;
  ambientTempK: number;
  heatPowerW: number;
}

function MetricBlock({
  label,
  unit,
  metric,
  icon,
  tone,
}: {
  label: string;
  unit: string;
  metric: TargetPrediction;
  icon: React.ReactNode;
  tone: "amber" | "sky";
}) {
  const halfWidth = Math.max(
    metric.upper_2sigma - metric.mean,
    metric.mean - metric.lower_2sigma
  );
  const accentText = tone === "amber" ? "text-amber-300" : "text-sky-300";
  const barFill = tone === "amber" ? "bg-amber-400/75" : "bg-sky-400/75";
  const dotFill = tone === "amber" ? "bg-amber-300" : "bg-sky-300";

  return (
    <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3.5">
      <div className="flex items-center justify-between">
        <span className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-300">
          {icon}
          {label}
        </span>
        <span className="font-mono text-[11px] text-slate-500">
          σ = {metric.std.toFixed(4)}
        </span>
      </div>

      <div className="mt-2 flex items-baseline gap-2">
        <span className={`font-mono text-2xl font-bold tabular-nums ${accentText}`}>
          {metric.mean.toFixed(4)}
        </span>
        <span className="text-xs font-medium text-slate-400">{unit}</span>
      </div>

      <div className="mt-2 space-y-1.5">
        <div className="flex items-center justify-between font-mono text-[11px] text-slate-400">
          <span>±2σ interval</span>
          <span className="text-slate-200">
            [{metric.lower_2sigma.toFixed(4)}, {metric.upper_2sigma.toFixed(4)}]
          </span>
        </div>

        {/* Visual uncertainty band */}
        <div className="relative h-2 w-full overflow-hidden rounded-full bg-slate-800">
          <div
            className={`absolute inset-y-0 left-[18%] right-[18%] rounded-full ${barFill}`}
          />
          <div
            className={`absolute top-1/2 left-1/2 h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full ring-2 ring-slate-950 ${dotFill}`}
          />
        </div>

        <div className="flex items-center justify-between font-mono text-[10px] text-slate-500">
          <span>-2σ: {metric.lower_2sigma.toFixed(3)}</span>
          <span>±{halfWidth.toFixed(3)}</span>
          <span>+2σ: {metric.upper_2sigma.toFixed(3)}</span>
        </div>
      </div>
    </div>
  );
}

export function PredictionCard({
  prediction,
  loading,
  error,
  ambientTempK,
  heatPowerW,
}: PredictionCardProps) {
  const estTMaxK = prediction
    ? prediction.R_th_C_W.mean * heatPowerW + ambientTempK
    : null;

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/75 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Activity className="h-4 w-4 text-sky-400" />
          <h2 className="text-sm font-semibold text-slate-100">
            GP Surrogate Prediction
          </h2>
          <span className="rounded-full border border-sky-500/30 bg-sky-500/10 px-2 py-0.5 text-[10px] font-medium text-sky-300">
            Live (150 ms)
          </span>
        </div>

        <div className="flex items-center gap-2">
          {loading ? (
            <span className="inline-flex items-center gap-1 font-mono text-[11px] text-sky-300">
              <Loader2 className="h-3 w-3 animate-spin" />
              Updating…
            </span>
          ) : estTMaxK != null ? (
            <span className="font-mono text-[11px] text-slate-300 tabular-nums">
              Est. T_max:{" "}
              <strong className="text-rose-300">
                {estTMaxK.toFixed(2)} K
              </strong>{" "}
              <span className="text-slate-400">
                ({(estTMaxK - 273.15).toFixed(1)} °C)
              </span>
            </span>
          ) : null}
        </div>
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

      {loading && !prediction ? (
        <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div className="h-32 animate-pulse rounded-lg border border-slate-800 bg-slate-950/60" />
          <div className="h-32 animate-pulse rounded-lg border border-slate-800 bg-slate-950/60" />
        </div>
      ) : prediction ? (
        <div
          className={`mt-3 grid grid-cols-1 gap-3 transition-opacity duration-150 sm:grid-cols-2 ${
            loading ? "opacity-80" : "opacity-100"
          }`}
        >
          <MetricBlock
            label="Thermal Resistance (R_th)"
            unit="°C/W"
            metric={prediction.R_th_C_W}
            icon={<Thermometer className="h-3.5 w-3.5 text-amber-400" />}
            tone="amber"
          />
          <MetricBlock
            label="Pressure Drop (ΔP)"
            unit="Pa"
            metric={prediction.dP_Pa}
            icon={<Gauge className="h-3.5 w-3.5 text-sky-400" />}
            tone="sky"
          />
        </div>
      ) : (
        <p className="mt-3 rounded-lg border border-dashed border-slate-800 bg-slate-950/40 p-4 text-xs text-slate-400">
          Move any slider or click <strong className="text-slate-200">Predict</strong>{" "}
          to evaluate <code className="text-amber-300">R_th_C_W</code> and{" "}
          <code className="text-sky-300">dP_Pa</code> with ±2σ Gaussian Process
          uncertainty intervals.
        </p>
      )}
    </section>
  );
}
