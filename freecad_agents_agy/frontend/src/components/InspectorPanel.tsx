import { useState } from 'react';
import {
  CheckCircle2,
  Database,
  Download,
  FileCode2,
  Save,
  Terminal,
  XCircle,
} from 'lucide-react';
import type {
  ArtifactRef,
  FailureLesson,
  PartSpec,
  RunManifest,
  SSEEventPayload,
  VerificationReport,
} from '../types';

type TabKey = 'artifacts' | 'spec' | 'memory' | 'logs';

interface InspectorPanelProps {
  artifacts: ArtifactRef[];
  activeSpec: PartSpec | null;
  verification: VerificationReport | null;
  manifest: RunManifest | null;
  retryCount: number;
  maxRetries: number;
  conventions: Record<string, unknown>;
  lessons: FailureLesson[];
  logs: SSEEventPayload[];
  onSaveConventions: (next: Record<string, unknown>) => Promise<void>;
}

export function InspectorPanel({
  artifacts,
  activeSpec,
  verification,
  manifest,
  retryCount,
  maxRetries,
  conventions,
  lessons,
  logs,
  onSaveConventions,
}: InspectorPanelProps) {
  const [tab, setTab] = useState<TabKey>('artifacts');
  const [newKey, setNewKey] = useState('');
  const [newValue, setNewValue] = useState('');
  const [saving, setSaving] = useState(false);

  const handleAddConvention = async () => {
    if (!newKey.trim()) return;
    setSaving(true);
    try {
      let parsed: unknown = newValue.trim();
      try {
        parsed = JSON.parse(newValue);
      } catch {
        // Keep raw string if not JSON literal
      }
      await onSaveConventions({ ...conventions, [newKey.trim()]: parsed });
      setNewKey('');
      setNewValue('');
    } finally {
      setSaving(false);
    }
  };

  return (
    <aside className="flex h-full flex-col border-l border-slate-800 bg-slate-900/70">
      {/* Tabs */}
      <div className="grid grid-cols-4 border-b border-slate-800 bg-slate-900 text-[11px] font-medium">
        {(
          [
            ['artifacts', 'Artifacts', Download],
            ['spec', 'Spec & Verify', FileCode2],
            ['memory', 'Memory', Database],
            ['logs', 'Logs', Terminal],
          ] as const
        ).map(([key, label, Icon]) => (
          <button
            key={key}
            type="button"
            onClick={() => setTab(key)}
            className={`flex items-center justify-center gap-1 border-b-2 px-2 py-2.5 transition-colors ${
              tab === key
                ? 'border-sky-400 bg-slate-800/70 text-sky-300'
                : 'border-transparent text-slate-400 hover:text-slate-200'
            }`}
          >
            <Icon className="h-3.5 w-3.5" />
            <span className="truncate">{label}</span>
          </button>
        ))}
      </div>

      {/* Tab Body */}
      <div className="flex-1 overflow-y-auto p-3.5 text-xs">
        {tab === 'artifacts' && (
          <div className="space-y-2">
            {artifacts.length === 0 ? (
              <p className="rounded-lg border border-dashed border-slate-800 p-4 text-center text-slate-500">
                No exported artifacts yet.
              </p>
            ) : (
              artifacts.map((art) => (
                <div
                  key={`${art.run_id}-${art.kind}-${art.path}`}
                  className="rounded-lg border border-slate-800 bg-slate-950/70 p-2.5"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="rounded bg-sky-500/15 px-1.5 py-0.5 font-mono text-[11px] uppercase text-sky-300">
                      {art.kind}
                    </span>
                    <span className="font-mono text-[11px] text-slate-400">
                      {(art.size_bytes / 1024).toFixed(1)} KB
                    </span>
                  </div>
                  <div className="mt-1.5 truncate font-mono text-[11px] text-slate-200">
                    {art.filename || art.path.split('/').pop()}
                  </div>
                  <div className="mt-1 truncate font-mono text-[10px] text-slate-500">
                    sha256: {art.sha256 ? `${art.sha256.slice(0, 16)}…` : '—'}
                  </div>
                  {art.url && (
                    <a
                      href={art.url}
                      download={art.filename || undefined}
                      className="mt-2 inline-flex items-center gap-1 rounded bg-slate-800 px-2 py-1 text-[11px] font-medium text-sky-300 hover:bg-slate-700"
                    >
                      <Download className="h-3 w-3" />
                      Download
                    </a>
                  )}
                </div>
              ))
            )}
          </div>
        )}

        {tab === 'spec' && (
          <div className="space-y-3">
            {/* Verification Summary */}
            <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-slate-200">Verification</span>
                {verification ? (
                  <span
                    className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                      verification.passed
                        ? 'bg-emerald-500/15 text-emerald-300'
                        : 'bg-rose-500/15 text-rose-300'
                    }`}
                  >
                    {verification.passed ? (
                      <CheckCircle2 className="h-3 w-3" />
                    ) : (
                      <XCircle className="h-3 w-3" />
                    )}
                    {verification.passed ? 'PASSED' : 'FAILED'}
                  </span>
                ) : (
                  <span className="text-slate-500">Pending</span>
                )}
              </div>

              <div className="mt-2 flex items-center justify-between font-mono text-[11px] text-slate-400">
                <span>
                  Retries: {retryCount} / {maxRetries}
                </span>
                {manifest?.bbox && (
                  <span>
                    BBox: [{manifest.bbox.size.map((v) => v.toFixed(1)).join(', ')}]
                  </span>
                )}
              </div>

              {verification && (
                <div className="mt-2.5 space-y-1">
                  {Object.entries(verification.checks).map(([name, ok]) => (
                    <div
                      key={name}
                      className="flex items-center justify-between rounded bg-slate-900/80 px-2 py-1 font-mono text-[11px]"
                    >
                      <span className="text-slate-300">{name}</span>
                      <span className={ok ? 'text-emerald-400' : 'text-rose-400'}>
                        {ok ? 'PASS' : 'FAIL'}
                      </span>
                    </div>
                  ))}
                  {verification.errors.length > 0 && (
                    <div className="mt-2 rounded bg-rose-950/60 p-2 font-mono text-[11px] text-rose-300">
                      {verification.errors.join('\n')}
                    </div>
                  )}
                </div>
              )}
            </div>

            {/* Active PartSpec JSON */}
            <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3">
              <div className="mb-1.5 font-semibold text-slate-200">Active PartSpec</div>
              <pre className="max-h-72 overflow-auto rounded bg-slate-900 p-2 font-mono text-[11px] text-sky-200">
                {activeSpec ? JSON.stringify(activeSpec, null, 2) : 'No active PartSpec yet.'}
              </pre>
            </div>
          </div>
        )}

        {tab === 'memory' && (
          <div className="space-y-4">
            {/* Conventions */}
            <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3">
              <div className="mb-2 font-semibold text-slate-200">Project Conventions</div>
              <div className="space-y-1.5">
                {Object.entries(conventions).length === 0 ? (
                  <p className="text-slate-500">No conventions stored yet.</p>
                ) : (
                  Object.entries(conventions).map(([k, v]) => (
                    <div
                      key={k}
                      className="flex items-center justify-between gap-2 rounded bg-slate-900 px-2 py-1 font-mono text-[11px]"
                    >
                      <span className="text-sky-300">{k}</span>
                      <span className="truncate text-slate-300">{JSON.stringify(v)}</span>
                    </div>
                  ))
                )}
              </div>

              <div className="mt-3 space-y-1.5 border-t border-slate-800 pt-2.5">
                <input
                  type="text"
                  value={newKey}
                  onChange={(e) => setNewKey(e.target.value)}
                  placeholder="Key (e.g. units)"
                  className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 font-mono text-[11px] text-slate-100"
                />
                <input
                  type="text"
                  value={newValue}
                  onChange={(e) => setNewValue(e.target.value)}
                  placeholder='Value (e.g. "mm" or 0.01)'
                  className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 font-mono text-[11px] text-slate-100"
                />
                <button
                  type="button"
                  disabled={saving || !newKey.trim()}
                  onClick={() => void handleAddConvention()}
                  className="inline-flex w-full items-center justify-center gap-1 rounded bg-sky-600 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-sky-500 disabled:opacity-50"
                >
                  <Save className="h-3.5 w-3.5" />
                  Save Convention
                </button>
              </div>
            </div>

            {/* Failure Lessons */}
            <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3">
              <div className="mb-2 font-semibold text-slate-200">
                Failure Lessons ({lessons.length})
              </div>
              {lessons.length === 0 ? (
                <p className="text-slate-500">No failure lessons recorded yet.</p>
              ) : (
                <div className="space-y-2">
                  {lessons.map((lesson) => (
                    <div
                      key={lesson.id}
                      className="rounded border border-slate-800 bg-slate-900 p-2 text-[11px]"
                    >
                      <div className="flex items-center justify-between font-mono text-[10px] text-amber-300">
                        <span>{lesson.agent}</span>
                        <span className="text-slate-500">{lesson.job_id}</span>
                      </div>
                      <p className="mt-1 text-rose-300">{lesson.error_signature}</p>
                      <p className="mt-1 text-emerald-300/90">Fix: {lesson.fix_note}</p>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        )}

        {tab === 'logs' && (
          <div className="space-y-3">
            {manifest?.stderr && (
              <div className="rounded-lg border border-rose-500/40 bg-rose-950/30 p-2.5">
                <div className="mb-1 font-semibold text-rose-300">FreeCAD stderr</div>
                <pre className="max-h-40 overflow-auto whitespace-pre-wrap font-mono text-[10px] text-rose-200">
                  {manifest.stderr}
                </pre>
              </div>
            )}

            <div className="space-y-1.5">
              {logs.length === 0 ? (
                <p className="rounded-lg border border-dashed border-slate-800 p-4 text-center text-slate-500">
                  SSE stream events will appear here during execution.
                </p>
              ) : (
                logs.map((ev, idx) => (
                  <div
                    key={`${ev.event}-${idx}`}
                    className="rounded border border-slate-800 bg-slate-950/80 p-2 font-mono text-[10px]"
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-semibold text-sky-300">{ev.event}</span>
                      <span className="text-slate-500">{ev.timestamp || ''}</span>
                    </div>
                    {ev.node && <div className="text-slate-400">node: {ev.node}</div>}
                    {ev.summary && <div className="mt-0.5 text-slate-200">{ev.summary}</div>}
                    {ev.error && <div className="mt-0.5 text-rose-300">{ev.error}</div>}
                  </div>
                ))
              )}
            </div>
          </div>
        )}
      </div>
    </aside>
  );
}
