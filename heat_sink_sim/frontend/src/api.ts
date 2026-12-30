import type {
  HealthResponse,
  HeatsinkConfig,
  JobStatusResponse,
  OptimizeRequest,
  OptimizeResponse,
  PredictResponse,
  SimulateResponse,
} from "./types";

export const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL?.replace(/\/$/, "") ||
  "http://127.0.0.1:8000";

async function parseErrorDetail(resp: Response): Promise<string> {
  try {
    const body = (await resp.json()) as { detail?: unknown };
    if (typeof body.detail === "string") {
      return body.detail;
    }
    if (Array.isArray(body.detail)) {
      return body.detail
        .map((item) => {
          if (typeof item === "object" && item !== null && "msg" in item) {
            return String((item as { msg: unknown }).msg);
          }
          return JSON.stringify(item);
        })
        .join("; ");
    }
  } catch {
    // Ignore non-JSON error responses
  }
  return `HTTP ${resp.status} ${resp.statusText}`;
}

async function requestJson<T>(
  path: string,
  init?: RequestInit
): Promise<T> {
  const resp = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  });

  if (!resp.ok) {
    throw new Error(await parseErrorDetail(resp));
  }

  return (await resp.json()) as T;
}

export function fetchHealth(signal?: AbortSignal): Promise<HealthResponse> {
  return requestJson<HealthResponse>("/health", { method: "GET", signal });
}

export function predictHeatsink(
  config: HeatsinkConfig,
  signal?: AbortSignal
): Promise<PredictResponse> {
  return requestJson<PredictResponse>("/predict", {
    method: "POST",
    body: JSON.stringify(config),
    signal,
  });
}

export function optimizeHeatsink(
  req: OptimizeRequest
): Promise<OptimizeResponse> {
  return requestJson<OptimizeResponse>("/optimize", {
    method: "POST",
    body: JSON.stringify(req),
  });
}

export function startSimulation(
  config: HeatsinkConfig
): Promise<SimulateResponse> {
  return requestJson<SimulateResponse>("/simulate", {
    method: "POST",
    body: JSON.stringify(config),
  });
}

export function fetchJobStatus(
  jobId: string,
  signal?: AbortSignal
): Promise<JobStatusResponse> {
  return requestJson<JobStatusResponse>(`/jobs/${encodeURIComponent(jobId)}`, {
    method: "GET",
    signal,
  });
}
