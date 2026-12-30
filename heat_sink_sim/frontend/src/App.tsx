import { useCallback, useEffect, useRef, useState } from "react";
import {
  Activity,
  Cpu,
  Flame,
  RotateCcw,
  SlidersHorizontal,
  Sparkles,
} from "lucide-react";
import {
  API_BASE_URL,
  fetchHealth,
  fetchJobStatus,
  optimizeHeatsink,
  predictHeatsink,
  startSimulation,
} from "./api";
import { ConfigSlider } from "./components/ConfigSlider";
import {
  HeatsinkPreview3D,
  type ThermalDataSource,
} from "./components/HeatsinkPreview3D";
import { ParetoTable } from "./components/ParetoTable";
import { PredictionCard } from "./components/PredictionCard";
import { SimulationCard } from "./components/SimulationCard";
import {
  computeNumFins,
  computeTopClearance,
  DEFAULT_HEATSINK_CONFIG,
  type AdjustableConfigKey,
  type HeatsinkConfig,
  type JobStatusResponse,
  type OptimizeCandidate,
  type OptimizeResponse,
  type PredictResponse,
} from "./types";

type BackendHealthState =
  | { status: "checking" }
  | { status: "online"; modelLoaded: boolean }
  | { status: "offline" };

interface VerifiedThermalState {
  configKey: string;
  tMaxK: number;
}

const HEALTH_POLL_MS = 5000;
const JOB_POLL_MS = 2000;
const PREDICT_DEBOUNCE_MS = 150;

function getConfigSignature(cfg: HeatsinkConfig): string {
  return [
    cfg.fin_height_mm,
    cfg.fin_spacing_mm,
    cfg.fin_thickness_mm,
    cfg.inlet_velocity_ms,
    cfg.fan_offset_x_mm,
    cfg.ambient_temp_k,
    cfg.heat_power_w,
  ]
    .map((v) => Number(v).toFixed(4))
    .join("|");
}

function isAbortError(err: unknown): boolean {
  return (
    (err instanceof DOMException && err.name === "AbortError") ||
    (err instanceof Error && err.name === "AbortError")
  );
}

export default function App() {
  const [config, setConfig] = useState<HeatsinkConfig>(DEFAULT_HEATSINK_CONFIG);
  const [thermalWeight, setThermalWeight] = useState<number>(0.6);

  // Health polling state
  const [health, setHealth] = useState<BackendHealthState>({
    status: "checking",
  });

  // Real-time debounced Predict state
  const [prediction, setPrediction] = useState<PredictResponse | null>(null);
  const [predictLoading, setPredictLoading] = useState(false);
  const [predictError, setPredictError] = useState<string | null>(null);
  const predictAbortRef = useRef<AbortController | null>(null);

  // Optimize state
  const [optimization, setOptimization] = useState<OptimizeResponse | null>(
    null
  );
  const [optimizeLoading, setOptimizeLoading] = useState(false);
  const [optimizeError, setOptimizeError] = useState<string | null>(null);
  const [selectedRank, setSelectedRank] = useState<number | null>(null);

  // OpenFOAM simulation state + verified T_max override
  const [simJob, setSimJob] = useState<JobStatusResponse | null>(null);
  const [simSubmitting, setSimSubmitting] = useState(false);
  const [simPolling, setSimPolling] = useState(false);
  const [simError, setSimError] = useState<string | null>(null);
  const [verifiedThermal, setVerifiedThermal] =
    useState<VerifiedThermalState | null>(null);
  const pollTimerRef = useRef<number | null>(null);
  const activeJobIdRef = useRef<string | null>(null);

  const isBackendOnline = health.status === "online";

  // Poll GET /health every 5 seconds
  useEffect(() => {
    let cancelled = false;

    const checkHealth = async () => {
      const controller = new AbortController();
      const timeout = window.setTimeout(() => controller.abort(), 3500);
      try {
        const res = await fetchHealth(controller.signal);
        if (!cancelled) {
          setHealth({ status: "online", modelLoaded: res.model_loaded });
        }
      } catch {
        if (!cancelled) {
          setHealth({ status: "offline" });
        }
      } finally {
        window.clearTimeout(timeout);
      }
    };

    void checkHealth();
    const intervalId = window.setInterval(checkHealth, HEALTH_POLL_MS);

    return () => {
      cancelled = true;
      window.clearInterval(intervalId);
    };
  }, []);

  // Debounced real-time POST /predict (~150 ms) whenever config changes and backend is online
  useEffect(() => {
    if (!isBackendOnline) return;

    const timerId = window.setTimeout(() => {
      predictAbortRef.current?.abort();
      const controller = new AbortController();
      predictAbortRef.current = controller;

      setPredictLoading(true);
      setPredictError(null);

      void predictHeatsink(config, controller.signal)
        .then((res) => {
          if (!controller.signal.aborted) {
            setPrediction(res);
          }
        })
        .catch((err) => {
          if (controller.signal.aborted || isAbortError(err)) return;
          setPredictError(
            err instanceof Error ? err.message : "Failed to call POST /predict"
          );
        })
        .finally(() => {
          if (!controller.signal.aborted) {
            setPredictLoading(false);
          }
        });
    }, PREDICT_DEBOUNCE_MS);

    return () => {
      window.clearTimeout(timerId);
    };
  }, [config, isBackendOnline]);

  // Cleanup active timers and abort controllers on unmount
  useEffect(() => {
    return () => {
      predictAbortRef.current?.abort();
      if (pollTimerRef.current !== null) {
        window.clearTimeout(pollTimerRef.current);
      }
    };
  }, []);

  const updateConfigField = useCallback(
    (key: AdjustableConfigKey, value: number) => {
      setConfig((prev) => ({ ...prev, [key]: value }));
      setSelectedRank(null);
    },
    []
  );

  const handleReset = () => {
    setConfig(DEFAULT_HEATSINK_CONFIG);
    setThermalWeight(0.6);
    setSelectedRank(null);
  };

  const handlePredict = async () => {
    predictAbortRef.current?.abort();
    const controller = new AbortController();
    predictAbortRef.current = controller;

    setPredictLoading(true);
    setPredictError(null);
    try {
      const res = await predictHeatsink(config, controller.signal);
      if (!controller.signal.aborted) {
        setPrediction(res);
      }
    } catch (err) {
      if (controller.signal.aborted || isAbortError(err)) return;
      setPredictError(
        err instanceof Error ? err.message : "Failed to call POST /predict"
      );
    } finally {
      if (!controller.signal.aborted) {
        setPredictLoading(false);
      }
    }
  };

  const handleOptimize = async () => {
    setOptimizeLoading(true);
    setOptimizeError(null);
    try {
      const res = await optimizeHeatsink({
        thermal_weight: thermalWeight,
        top_k: 5,
      });
      setOptimization(res);
      setSelectedRank(null);
    } catch (err) {
      setOptimizeError(
        err instanceof Error ? err.message : "Failed to call POST /optimize"
      );
    } finally {
      setOptimizeLoading(false);
    }
  };

  const handleSelectCandidate = (candidate: OptimizeCandidate) => {
    setConfig({
      ...DEFAULT_HEATSINK_CONFIG,
      ...candidate.config,
    });
    setSelectedRank(candidate.rank);
  };

  const stopPolling = () => {
    if (pollTimerRef.current !== null) {
      window.clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
    setSimPolling(false);
  };

  const pollJobUntilDone = useCallback((jobId: string) => {
    const tick = async () => {
      if (activeJobIdRef.current !== jobId) return;
      try {
        const status = await fetchJobStatus(jobId);
        if (activeJobIdRef.current !== jobId) return;
        setSimJob(status);

        if (status.status === "done") {
          if (status.kpis?.T_max_K != null) {
            const jobCfg: HeatsinkConfig = {
              ...DEFAULT_HEATSINK_CONFIG,
              ...status.config,
            };
            setVerifiedThermal({
              configKey: getConfigSignature(jobCfg),
              tMaxK: status.kpis.T_max_K,
            });
          }
          stopPolling();
          return;
        }

        if (status.status === "failed") {
          stopPolling();
          return;
        }

        pollTimerRef.current = window.setTimeout(tick, JOB_POLL_MS);
      } catch (err) {
        if (activeJobIdRef.current !== jobId) return;
        setSimError(
          err instanceof Error
            ? err.message
            : `Failed to poll GET /jobs/${jobId}`
        );
        stopPolling();
      }
    };

    setSimPolling(true);
    void tick();
  }, []);

  const handleSimulate = async () => {
    stopPolling();
    setSimSubmitting(true);
    setSimError(null);
    setSimJob(null);

    try {
      const { job_id } = await startSimulation(config);
      activeJobIdRef.current = job_id;
      pollJobUntilDone(job_id);
    } catch (err) {
      setSimError(
        err instanceof Error ? err.message : "Failed to call POST /simulate"
      );
    } finally {
      setSimSubmitting(false);
    }
  };

  const numFins = computeNumFins(config);
  const topClearance = computeTopClearance(config);

  // Derive active thermal scale for 3D heatmap (OpenFOAM verified overrides surrogate when matching current config)
  const currentConfigKey = getConfigSignature(config);
  const isOpenFoamVerified =
    verifiedThermal !== null && verifiedThermal.configKey === currentConfigKey;
  const surrogateTMaxK = prediction
    ? prediction.R_th_C_W.mean * config.heat_power_w + config.ambient_temp_k
    : null;
  const tMinK = config.ambient_temp_k;
  const tMaxK = isOpenFoamVerified
    ? verifiedThermal.tMaxK
    : (surrogateTMaxK ?? config.ambient_temp_k + 25.0);
  const thermalSource: ThermalDataSource = isOpenFoamVerified
    ? "openfoam"
    : "surrogate";
  const hasThermalEstimate = isOpenFoamVerified || surrogateTMaxK !== null;

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      {/* Top Header Bar */}
      <header className="sticky top-0 z-20 border-b border-slate-800/90 bg-slate-950/90 backdrop-blur-md">
        <div className="mx-auto flex max-w-[1520px] flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg border border-sky-500/30 bg-sky-500/10 text-sky-400">
              <Flame className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-base font-bold tracking-tight text-slate-100">
                heat_sink_sim
              </h1>
              <p className="text-xs text-slate-400">
                Conjugate Heat Transfer Surrogate, Pareto Optimizer &amp;
                OpenFOAM Verifier
              </p>
            </div>
          </div>

          <div className="flex items-center gap-3">
            <span className="hidden font-mono text-[11px] text-slate-500 md:inline">
              API: {API_BASE_URL}
            </span>

            {/* Backend Health Status Badge */}
            <div
              role="status"
              aria-live="polite"
              className={`inline-flex items-center gap-2 rounded-full border px-3 py-1 text-xs font-medium ${
                health.status === "online"
                  ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
                  : health.status === "offline"
                    ? "border-rose-500/40 bg-rose-500/10 text-rose-300"
                    : "border-slate-700 bg-slate-800/80 text-slate-300"
              }`}
            >
              <span
                className={`h-2 w-2 rounded-full ${
                  health.status === "online"
                    ? "bg-emerald-400 shadow-[0_0_8px_#34d399]"
                    : health.status === "offline"
                      ? "bg-rose-400"
                      : "animate-pulse bg-slate-400"
                }`}
              />
              {health.status === "online"
                ? "Backend Online"
                : health.status === "offline"
                  ? "Backend Offline"
                  : "Checking Backend…"}
              {health.status === "online" && !health.modelLoaded ? (
                <span className="text-[10px] text-amber-300">
                  (model not loaded)
                </span>
              ) : null}
            </div>
          </div>
        </div>
      </header>

      {/* Main Dashboard Layout */}
      <main className="mx-auto grid max-w-[1520px] grid-cols-1 gap-5 px-4 py-5 sm:px-6 lg:grid-cols-[350px_minmax(0,1fr)]">
        {/* Left Control Panel */}
        <aside className="flex flex-col gap-4 rounded-xl border border-slate-800 bg-slate-900/75 p-4 lg:sticky lg:top-[76px] lg:self-start">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <SlidersHorizontal className="h-4 w-4 text-sky-400" />
              <h2 className="text-sm font-semibold text-slate-100">
                Heatsink Parameters
              </h2>
            </div>
            <button
              type="button"
              onClick={handleReset}
              className="inline-flex items-center gap-1 rounded-md border border-slate-700/80 bg-slate-800/70 px-2 py-1 text-[11px] font-medium text-slate-300 transition hover:border-slate-600 hover:bg-slate-800 hover:text-slate-100"
            >
              <RotateCcw className="h-3 w-3" />
              Reset
            </button>
          </div>

          {/* HeatsinkConfig Sliders */}
          <div className="space-y-4">
            <ConfigSlider
              id="fin_height_mm"
              label="Fin Height (fin_height_mm)"
              unit="mm"
              value={config.fin_height_mm}
              min={15.0}
              max={50.0}
              step={0.5}
              decimals={1}
              onChange={(v) => updateConfigField("fin_height_mm", v)}
            />

            <ConfigSlider
              id="fin_spacing_mm"
              label="Fin Spacing (fin_spacing_mm)"
              unit="mm"
              value={config.fin_spacing_mm}
              min={1.5}
              max={6.0}
              step={0.1}
              decimals={1}
              onChange={(v) => updateConfigField("fin_spacing_mm", v)}
            />

            <ConfigSlider
              id="fin_thickness_mm"
              label="Fin Thickness (fin_thickness_mm)"
              unit="mm"
              value={config.fin_thickness_mm}
              min={0.8}
              max={3.0}
              step={0.1}
              decimals={1}
              onChange={(v) => updateConfigField("fin_thickness_mm", v)}
            />

            <ConfigSlider
              id="inlet_velocity_ms"
              label="Inlet Velocity (inlet_velocity_ms)"
              unit="m/s"
              value={config.inlet_velocity_ms}
              min={0.8}
              max={5.0}
              step={0.1}
              decimals={1}
              onChange={(v) => updateConfigField("inlet_velocity_ms", v)}
            />

            <ConfigSlider
              id="fan_offset_x_mm"
              label="Fan Offset X (fan_offset_x_mm)"
              unit="mm"
              value={config.fan_offset_x_mm}
              min={-25.0}
              max={25.0}
              step={0.5}
              decimals={1}
              hint="0 = centered"
              onChange={(v) => updateConfigField("fan_offset_x_mm", v)}
            />
          </div>

          {/* Derived Geometry Summary */}
          <div className="grid grid-cols-2 gap-2 rounded-lg border border-slate-800 bg-slate-950/70 p-2.5 text-[11px]">
            <div>
              <div className="text-slate-500">Computed Fins</div>
              <div className="font-mono font-semibold text-slate-200">
                {numFins} fins
              </div>
            </div>
            <div>
              <div className="text-slate-500">Top Clearance</div>
              <div className="font-mono font-semibold text-slate-200">
                {topClearance.toFixed(1)} mm
              </div>
            </div>
            <div>
              <div className="text-slate-500">Baseplate</div>
              <div className="font-mono text-slate-300">
                {config.base_len_mm}×{config.base_wid_mm}×{config.base_thick_mm}{" "}
                mm
              </div>
            </div>
            <div>
              <div className="text-slate-500">Enclosure</div>
              <div className="font-mono text-slate-300">
                {config.enc_len_mm}×{config.enc_wid_mm}×{config.enc_height_mm}{" "}
                mm
              </div>
            </div>
          </div>

          {/* Optimizer Thermal Weight Slider */}
          <div className="border-t border-slate-800 pt-4">
            <ConfigSlider
              id="thermal_weight"
              label="Thermal Weight (thermal_weight)"
              unit=""
              value={thermalWeight}
              min={0.0}
              max={1.0}
              step={0.05}
              decimals={2}
              accent="amber"
              hint={`${Math.round(thermalWeight * 100)}% R_th / ${Math.round(
                (1 - thermalWeight) * 100
              )}% ΔP`}
              onChange={setThermalWeight}
            />
          </div>

          {/* Action Buttons */}
          <div className="space-y-2.5 border-t border-slate-800 pt-4">
            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                onClick={handlePredict}
                disabled={predictLoading || !isBackendOnline}
                className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-sky-500 px-3 py-2.5 text-xs font-semibold text-slate-950 shadow-sm transition hover:bg-sky-400 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-400 disabled:cursor-not-allowed disabled:opacity-45"
              >
                <Activity className="h-3.5 w-3.5" />
                {predictLoading ? "Predicting…" : "Predict"}
              </button>

              <button
                type="button"
                onClick={handleOptimize}
                disabled={optimizeLoading || !isBackendOnline}
                className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-amber-400 px-3 py-2.5 text-xs font-semibold text-slate-950 shadow-sm transition hover:bg-amber-300 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-amber-400 disabled:cursor-not-allowed disabled:opacity-45"
              >
                <Sparkles className="h-3.5 w-3.5" />
                {optimizeLoading ? "Optimizing…" : "Optimize"}
              </button>
            </div>

            <button
              type="button"
              onClick={handleSimulate}
              disabled={simSubmitting || simPolling || !isBackendOnline}
              className="inline-flex w-full items-center justify-center gap-2 rounded-lg border border-emerald-500/40 bg-emerald-500/15 px-3 py-2.5 text-xs font-semibold text-emerald-200 transition hover:bg-emerald-500/25 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-400 disabled:cursor-not-allowed disabled:opacity-45"
            >
              <Cpu className="h-3.5 w-3.5" />
              {simSubmitting
                ? "Submitting Job…"
                : simPolling
                  ? "Running OpenFOAM Verification…"
                  : "Verify in OpenFOAM"}
            </button>

            {!isBackendOnline && health.status === "offline" ? (
              <p className="text-center text-[11px] text-rose-300/90">
                Start FastAPI at <code>{API_BASE_URL}</code> to enable actions.
              </p>
            ) : null}
          </div>
        </aside>

        {/* Right Main Content: 3D Preview + Prediction + OpenFOAM + Pareto Table */}
        <div className="flex min-w-0 flex-col gap-5">
          <HeatsinkPreview3D
            config={config}
            tMinK={tMinK}
            tMaxK={tMaxK}
            thermalSource={thermalSource}
            hasThermalEstimate={hasThermalEstimate}
          />

          <div className="grid grid-cols-1 gap-5 xl:grid-cols-2">
            <PredictionCard
              prediction={prediction}
              loading={predictLoading}
              error={predictError}
              ambientTempK={config.ambient_temp_k}
              heatPowerW={config.heat_power_w}
            />

            <SimulationCard
              job={simJob}
              submitting={simSubmitting}
              polling={simPolling}
              error={simError}
              prediction={prediction}
            />
          </div>

          <ParetoTable
            optimization={optimization}
            selectedRank={selectedRank}
            loading={optimizeLoading}
            error={optimizeError}
            onSelectCandidate={handleSelectCandidate}
          />
        </div>
      </main>
    </div>
  );
}
