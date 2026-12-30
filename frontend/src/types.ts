export interface HealthResponse {
  status: string;
  mcp_reachable: boolean;
  freecad_version: string;
  mcp_host: string;
  mcp_port: number;
  llm_mode: string;
  llm_provider?: string;
  llm_model?: string;
  live_llm_configured?: boolean;
  fallback_reason?: string;
  strict_msgpack: boolean;
}

export interface BoundingBox {
  min: [number, number, number];
  max: [number, number, number];
  size: [number, number, number];
}

export interface PartSpec {
  schema_version: string;
  job_id: string;
  units: string;
  description: string;
  params: Record<string, unknown>;
  exports: string[];
  constraints: Record<string, unknown>;
}

export interface TaskItem {
  id: string;
  agent: string;
  description: string;
  status: 'pending' | 'in_progress' | 'done' | 'failed' | 'skipped';
  depends_on: string[];
}

export interface ArtifactRef {
  kind: string;
  path: string;
  run_id: string;
  sha256: string;
  size_bytes: number;
  filename?: string;
  url?: string;
}

export interface RunManifest {
  run_id: string;
  run_dir: string;
  status: 'ok' | 'error' | 'timeout';
  backend: 'mcp' | 'flatpak_headless';
  bbox: BoundingBox | null;
  exported: Record<string, string>;
  metrics: Record<string, unknown>;
  stderr: string;
  returncode: number;
  timed_out: boolean;
  live_llm_used?: boolean;
  llm_provider?: string;
  llm_model?: string;
  fallback_reason?: string;
}

export interface VerificationReport {
  passed: boolean;
  errors: string[];
  warnings: string[];
  checks: Record<string, boolean>;
}

export interface InterruptPayload {
  type?: string;
  agent?: string;
  reason?: string;
  sim_spec?: Record<string, unknown>;
}

export interface ThreadState {
  thread_id: string;
  user_prompt: string;
  plan: TaskItem[];
  active_spec: PartSpec | null;
  mesh_spec: Record<string, unknown> | null;
  sim_spec: Record<string, unknown> | null;
  cam_spec: Record<string, unknown> | null;
  current_script: string;
  script_path: string;
  latest_manifest: RunManifest | null;
  artifacts: ArtifactRef[];
  verification: VerificationReport | null;
  validation_errors: string[];
  retry_count: number;
  max_retries: number;
  approval_required: boolean;
  approval_reason: string;
  live_llm_used?: boolean;
  llm_provider?: string;
  llm_model?: string;
  fallback_reason?: string;
  interrupted: boolean;
  interrupts: InterruptPayload[];
  messages: Array<{ role: string; content: string }>;
}

export interface FailureLesson {
  id: number;
  job_id: string;
  agent: string;
  error_signature: string;
  fix_note: string;
  created_at: string;
}

export interface SSEEventPayload {
  event: string;
  thread_id?: string;
  node?: string;
  summary?: string;
  plan?: TaskItem[];
  artifact?: ArtifactRef;
  verification?: VerificationReport;
  interrupts?: InterruptPayload[];
  status?: string;
  state?: ThreadState;
  error?: string;
  live_llm_used?: boolean;
  llm_provider?: string;
  llm_model?: string;
  fallback_reason?: string;
  llm_fallback?: boolean;
  timestamp?: string;
}
