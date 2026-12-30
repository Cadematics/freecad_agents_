export const API_BASE = import.meta.env.VITE_API_BASE || 'http://localhost:8000';

export interface FaceInfo {
  face_id: number;
  area_mm2: number;
  center: [number, number, number];
  normal?: [number, number, number];
  bbox?: {
    xmin: number; xmax: number;
    ymin: number; ymax: number;
    zmin: number; zmax: number;
  };
}

export interface JobStatus {
  job_id: string;
  case_id: string;
  status: 'queued' | 'running' | 'completed' | 'failed';
  artifact_uri: string | null;
  error_message: string | null;
  updated_at: string;
}

export interface BoundaryCondition {
  face_id: number;
  type: 'fixed_support' | 'force' | 'inlet_velocity' | 'outlet_pressure' | 'temperature' | 'convection';
  value: number;
  unit: string;
}

export interface BenchmarkMetrics {
  benchmark: string;
  solver: string;
  converged: boolean;
  passed_verification: boolean;
  [key: string]: unknown;
}

export interface MeshPreviewStats {
  cell_count: number;
  face_count: number;
  point_count: number;
  sphere_patch_faces: number;
  refinement_level_min: number;
  refinement_level_max: number;
  n_cells_between_levels?: number;
  mesh_ok?: boolean;
  all_edges_truncated?: boolean;
}

export interface MeshPreviewData {
  units?: string;
  bounds_m?: {
    min: [number, number, number];
    max: [number, number, number];
  };
  sphere_m?: {
    cx: number;
    cy: number;
    cz: number;
    radius: number;
  };
  stats: MeshPreviewStats;
  truncated?: boolean;
  outer_edges: number[];
  sphere_edges: number[];
  slice_edges_y: number[];
  slice_edges_z: number[];
  all_edges: number[];
}

export async function triggerSphereMesh(
  caseId: string,
  params: Record<string, unknown> = {}
) {
  const res = await fetch(`${API_BASE}/cases/${caseId}/mesh/wind_tunnel_sphere`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(params),
  });
  if (!res.ok) throw new Error(`Mesh job failed (${res.status}): ${await res.text()}`);
  return res.json() as Promise<{
    job_id: string;
    case_id: string;
    benchmark: string;
    status: string;
  }>;
}

export async function triggerSolve(
  caseId: string,
  benchmark:
    | 'cantilever_beam'
    | 'fin_conduction'
    | 'heatsink_thermal'
    | 'poiseuille_channel'
    | 'wind_tunnel_empty'
    | 'wind_tunnel_sphere',
  params: Record<string, unknown> = {}
) {
  const res = await fetch(`${API_BASE}/cases/${caseId}/solve/${benchmark}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(params),
  });
  if (!res.ok) throw new Error(`Solve failed (${res.status}): ${await res.text()}`);
  return res.json() as Promise<{ job_id: string; case_id: string; benchmark: string; status: string }>;
}

export async function getJobStatus(jobId: string): Promise<JobStatus> {
  const res = await fetch(`${API_BASE}/jobs/${jobId}`);
  if (!res.ok) throw new Error(`Job poll failed (${res.status})`);
  return res.json();
}

export async function getArtifactJson<T = unknown>(jobId: string, filename: string): Promise<T> {
  const res = await fetch(`${API_BASE}/jobs/${jobId}/artifacts/${filename}`);
  if (!res.ok) throw new Error(`Artifact ${filename} not found`);
  return res.json();
}