export interface HeatsinkConfig {
  base_len_mm: number;
  base_wid_mm: number;
  base_thick_mm: number;
  fin_height_mm: number;
  fin_spacing_mm: number;
  fin_thickness_mm: number;
  enc_height_mm: number;
  enc_len_mm: number;
  enc_wid_mm: number;
  fan_diameter_mm: number;
  fan_offset_x_mm: number;
  inlet_velocity_ms: number;
  ambient_temp_k: number;
  heat_power_w: number;
}

export type AdjustableConfigKey =
  | "fin_height_mm"
  | "fin_spacing_mm"
  | "fin_thickness_mm"
  | "inlet_velocity_ms"
  | "fan_offset_x_mm";

export const DEFAULT_HEATSINK_CONFIG: HeatsinkConfig = {
  base_len_mm: 100.0,
  base_wid_mm: 80.0,
  base_thick_mm: 5.0,
  fin_height_mm: 30.0,
  fin_spacing_mm: 3.0,
  fin_thickness_mm: 1.5,
  enc_height_mm: 65.0,
  enc_len_mm: 140.0,
  enc_wid_mm: 100.0,
  fan_diameter_mm: 60.0,
  fan_offset_x_mm: 0.0,
  inlet_velocity_ms: 2.5,
  ambient_temp_k: 298.15,
  heat_power_w: 50.0,
};

export interface HealthResponse {
  status: "ok";
  model_loaded: boolean;
}

export interface TargetPrediction {
  mean: number;
  std: number;
  lower_2sigma: number;
  upper_2sigma: number;
}

export interface IntervalPrediction {
  mean: number;
  lower_2sigma: number;
  upper_2sigma: number;
}

export interface PredictResponse {
  R_th_C_W: TargetPrediction;
  dP_Pa: TargetPrediction;
}

export interface OptimizeRequest {
  thermal_weight: number;
  lock_fan_offset?: number | null;
  lock_velocity?: number | null;
  n_candidates?: number;
  top_k?: number;
  seed?: number;
}

export interface OptimizeCandidate {
  rank: number;
  config: HeatsinkConfig;
  num_fins: number;
  score: number;
  R_th_C_W: IntervalPrediction;
  dP_Pa: IntervalPrediction;
}

export interface OptimizeResponse {
  n_evaluated: number;
  thermal_weight: number;
  locked_params: Record<string, number>;
  transforms: Record<string, string>;
  candidates: OptimizeCandidate[];
}

export interface SimulateResponse {
  job_id: string;
}

export type JobStatus = "queued" | "running" | "done" | "failed";

export interface JobKpis {
  R_th_C_W: number | null;
  dP_Pa: number | null;
  T_max_K: number | null;
  converged: boolean;
  runtime_s: number | null;
}

export interface JobStatusResponse {
  job_id: string;
  status: JobStatus;
  config: HeatsinkConfig;
  run_dir: string;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  kpis: JobKpis | null;
  error: string | null;
}

export function computeNumFins(cfg: HeatsinkConfig): number {
  const pitch = cfg.fin_thickness_mm + cfg.fin_spacing_mm;
  return Math.floor((cfg.base_wid_mm + cfg.fin_spacing_mm + 1e-9) / pitch);
}

export function computeTopClearance(cfg: HeatsinkConfig): number {
  return cfg.enc_height_mm - (cfg.fin_height_mm + cfg.base_thick_mm);
}
