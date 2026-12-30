import type {
  FailureLesson,
  HealthResponse,
  SSEEventPayload,
  ThreadState,
} from './types';

export interface RunRequestPayload {
  thread_id?: string;
  prompt: string;
  prefer_mcp?: boolean;
  max_retries?: number;
  approval_required?: boolean;
}

async function handleJson<T>(res: Response): Promise<T> {
  if (!res.ok) {
    const text = await res.text();
    throw new Error(`HTTP ${res.status}: ${text || res.statusText}`);
  }
  return (await res.json()) as T;
}

export async function fetchHealth(): Promise<HealthResponse> {
  const res = await fetch('/api/health');
  return handleJson<HealthResponse>(res);
}

export async function fetchThread(threadId: string): Promise<ThreadState> {
  const res = await fetch(`/api/threads/${encodeURIComponent(threadId)}`);
  return handleJson<ThreadState>(res);
}

export async function submitApproval(
  threadId: string,
  approved: boolean,
  note = ''
): Promise<ThreadState> {
  const res = await fetch(`/api/threads/${encodeURIComponent(threadId)}/approve`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ approved, note }),
  });
  return handleJson<ThreadState>(res);
}

export async function fetchConventions(): Promise<Record<string, unknown>> {
  const res = await fetch('/api/memory/conventions');
  const data = await handleJson<{ conventions: Record<string, unknown> }>(res);
  return data.conventions || {};
}

export async function updateConventions(
  conventions: Record<string, unknown>
): Promise<Record<string, unknown>> {
  const res = await fetch('/api/memory/conventions', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ conventions }),
  });
  const data = await handleJson<{ conventions: Record<string, unknown> }>(res);
  return data.conventions || {};
}

export async function fetchLessons(query = ''): Promise<FailureLesson[]> {
  const params = query ? `?query=${encodeURIComponent(query)}` : '';
  const res = await fetch(`/api/memory/lessons${params}`);
  const data = await handleJson<{ lessons: FailureLesson[] }>(res);
  return data.lessons || [];
}

export async function streamRun(
  payload: RunRequestPayload,
  onEvent: (event: SSEEventPayload) => void,
  signal?: AbortSignal
): Promise<void> {
  const res = await fetch('/api/runs/stream', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    signal,
  });

  if (!res.ok || !res.body) {
    const text = await res.text().catch(() => '');
    throw new Error(`Stream request failed (${res.status}): ${text || res.statusText}`);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  const flushBlock = (block: string) => {
    const lines = block.split(/\r?\n/);
    let eventName = 'message';
    const dataLines: string[] = [];
    for (const line of lines) {
      if (line.startsWith('event:')) {
        eventName = line.slice(6).trim();
      } else if (line.startsWith('data:')) {
        dataLines.push(line.slice(5).trim());
      }
    }
    if (dataLines.length > 0) {
      try {
        const parsed = JSON.parse(dataLines.join('\n')) as SSEEventPayload;
        onEvent({
          ...parsed,
          event: parsed.event || eventName,
          timestamp: new Date().toLocaleTimeString(),
        });
      } catch {
        onEvent({
          event: eventName,
          error: dataLines.join('\n'),
          timestamp: new Date().toLocaleTimeString(),
        });
      }
    }
  };

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    let sepIndex = buffer.indexOf('\n\n');
    while (sepIndex !== -1) {
      const block = buffer.slice(0, sepIndex).trim();
      buffer = buffer.slice(sepIndex + 2);
      if (block) {
        flushBlock(block);
      }
      sepIndex = buffer.indexOf('\n\n');
    }
  }

  if (buffer.trim()) {
    flushBlock(buffer.trim());
  }
}
