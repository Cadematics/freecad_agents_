import { useCallback, useEffect, useRef, useState } from 'react';
import {
  fetchConventions,
  fetchHealth,
  fetchLessons,
  fetchThread,
  streamRun,
  submitApproval,
  updateConventions,
} from './api';
import { InspectorPanel } from './components/InspectorPanel';
import { PromptPlanPanel } from './components/PromptPlanPanel';
import { TopBar } from './components/TopBar';
import { Viewport3D } from './components/Viewport3D';
import type {
  ArtifactRef,
  FailureLesson,
  HealthResponse,
  InterruptPayload,
  PartSpec,
  RunManifest,
  SSEEventPayload,
  TaskItem,
  ThreadState,
  VerificationReport,
} from './types';

function createThreadId(): string {
  return `thread-${Math.random().toString(16).slice(2, 10)}`;
}

export default function App() {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [healthError, setHealthError] = useState('');
  const [threadId, setThreadId] = useState<string>(() => createThreadId());
  const [knownThreads, setKnownThreads] = useState<string[]>(() => [createThreadId()]);

  const [prompt, setPrompt] = useState(
    'Create an 80x40x6mm bracket with a 5mm hole and export STEP and STL'
  );
  const [preferMcp, setPreferMcp] = useState(true);
  const [isRunning, setIsRunning] = useState(false);
  const [activeNode, setActiveNode] = useState<string | null>(null);
  const [visitedNodes, setVisitedNodes] = useState<string[]>([]);

  const [plan, setPlan] = useState<TaskItem[]>([]);
  const [activeSpec, setActiveSpec] = useState<PartSpec | null>(null);
  const [manifest, setManifest] = useState<RunManifest | null>(null);
  const [artifacts, setArtifacts] = useState<ArtifactRef[]>([]);
  const [verification, setVerification] = useState<VerificationReport | null>(null);
  const [retryCount, setRetryCount] = useState(0);
  const [maxRetries, setMaxRetries] = useState(3);
  const [approvalRequired, setApprovalRequired] = useState(false);
  const [approvalReason, setApprovalReason] = useState('');
  const [interrupts, setInterrupts] = useState<InterruptPayload[]>([]);

  const [conventions, setConventions] = useState<Record<string, unknown>>({});
  const [lessons, setLessons] = useState<FailureLesson[]>([]);
  const [logs, setLogs] = useState<SSEEventPayload[]>([]);

  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    setKnownThreads((prev) => (prev.includes(threadId) ? prev : [threadId, ...prev]));
  }, [threadId]);

  const applyThreadState = useCallback((state: ThreadState) => {
    setPlan(state.plan || []);
    setActiveSpec(state.active_spec || null);
    setManifest(state.latest_manifest || null);
    setArtifacts(state.artifacts || []);
    setVerification(state.verification || null);
    setRetryCount(state.retry_count ?? 0);
    setMaxRetries(state.max_retries ?? 3);
    setApprovalRequired(Boolean(state.approval_required || state.interrupted));
    setApprovalReason(state.approval_reason || '');
    setInterrupts(state.interrupts || []);
  }, []);

  const refreshHealth = useCallback(async () => {
    try {
      const h = await fetchHealth();
      setHealth(h);
      setHealthError('');
    } catch (err) {
      setHealth(null);
      setHealthError(err instanceof Error ? err.message : 'Backend unreachable');
    }
  }, []);

  const refreshMemory = useCallback(async () => {
    try {
      const [convs, lsns] = await Promise.all([fetchConventions(), fetchLessons()]);
      setConventions(convs);
      setLessons(lsns);
    } catch {
      // Ignore while backend is starting
    }
  }, []);

  useEffect(() => {
    void refreshHealth();
    void refreshMemory();
    const timer = window.setInterval(() => {
      void refreshHealth();
    }, 15000);
    return () => window.clearInterval(timer);
  }, [refreshHealth, refreshMemory]);

  const handleSelectThread = async (nextId: string) => {
    setThreadId(nextId);
    setActiveNode(null);
    setVisitedNodes([]);
    try {
      const st = await fetchThread(nextId);
      applyThreadState(st);
      if (st.user_prompt) setPrompt(st.user_prompt);
    } catch {
      setPlan([]);
      setActiveSpec(null);
      setManifest(null);
      setArtifacts([]);
      setVerification(null);
      setApprovalRequired(false);
      setInterrupts([]);
    }
  };

  const handleNewThread = () => {
    const id = createThreadId();
    setThreadId(id);
    setPlan([]);
    setActiveSpec(null);
    setManifest(null);
    setArtifacts([]);
    setVerification(null);
    setRetryCount(0);
    setApprovalRequired(false);
    setApprovalReason('');
    setInterrupts([]);
    setActiveNode(null);
    setVisitedNodes([]);
    setLogs([]);
  };

  const handleRun = async () => {
    if (!prompt.trim() || isRunning) return;
    const controller = new AbortController();
    abortRef.current = controller;

    setIsRunning(true);
    setActiveNode(null);
    setVisitedNodes([]);
    setApprovalRequired(false);
    setInterrupts([]);
    setLogs([]);

    try {
      await streamRun(
        {
          thread_id: threadId,
          prompt: prompt.trim(),
          prefer_mcp: preferMcp,
        },
        (ev) => {
          setLogs((prev) => [...prev, ev]);
          if (ev.event === 'node_start' && ev.node) {
            setActiveNode(ev.node);
            setVisitedNodes((prev) => (prev.includes(ev.node!) ? prev : [...prev, ev.node!]));
          } else if (ev.event === 'node_end') {
            setActiveNode(null);
          } else if (ev.event === 'plan_updated' && ev.plan) {
            setPlan(ev.plan);
          } else if (ev.event === 'artifact_created' && ev.artifact) {
            setArtifacts((prev) => {
              const exists = prev.some(
                (a) =>
                  a.run_id === ev.artifact!.run_id &&
                  a.kind === ev.artifact!.kind &&
                  a.path === ev.artifact!.path
              );
              return exists ? prev : [...prev, ev.artifact!];
            });
          } else if (ev.event === 'verification_result' && ev.verification) {
            setVerification(ev.verification);
          } else if (ev.event === 'approval_required') {
            setApprovalRequired(true);
            setInterrupts(ev.interrupts || []);
          } else if (ev.event === 'run_completed' && ev.state) {
            applyThreadState(ev.state);
          }
        },
        controller.signal
      );
      await refreshMemory();
    } catch (err) {
      if ((err as Error).name !== 'AbortError') {
        setLogs((prev) => [
          ...prev,
          {
            event: 'run_error',
            error: err instanceof Error ? err.message : String(err),
            timestamp: new Date().toLocaleTimeString(),
          },
        ]);
      }
    } finally {
      setIsRunning(false);
      setActiveNode(null);
      abortRef.current = null;
    }
  };

  const handleStop = () => {
    abortRef.current?.abort();
    setIsRunning(false);
    setActiveNode(null);
  };

  const handleApprove = async (approved: boolean) => {
    try {
      const updated = await submitApproval(
        threadId,
        approved,
        approved ? 'Approved via workbench UI' : 'Rejected via workbench UI'
      );
      applyThreadState(updated);
      await refreshMemory();
    } catch (err) {
      setLogs((prev) => [
        ...prev,
        {
          event: 'run_error',
          error: err instanceof Error ? err.message : String(err),
          timestamp: new Date().toLocaleTimeString(),
        },
      ]);
    }
  };

  const handleSaveConventions = async (next: Record<string, unknown>) => {
    const saved = await updateConventions(next);
    setConventions(saved);
  };

  return (
    <div className="flex h-screen flex-col overflow-hidden bg-slate-950 text-slate-100">
      <TopBar
        health={health}
        healthError={healthError}
        threadId={threadId}
        knownThreads={knownThreads}
        onSelectThread={(id) => void handleSelectThread(id)}
        onNewThread={handleNewThread}
        onRefreshHealth={() => void refreshHealth()}
      />

      <main className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[330px_1fr_360px]">
        <PromptPlanPanel
          prompt={prompt}
          onPromptChange={setPrompt}
          preferMcp={preferMcp}
          onPreferMcpChange={setPreferMcp}
          isRunning={isRunning}
          activeNode={activeNode}
          visitedNodes={visitedNodes}
          plan={plan}
          approvalRequired={approvalRequired}
          approvalReason={approvalReason}
          interrupts={interrupts}
          onRun={() => void handleRun()}
          onStop={handleStop}
          onApprove={(ok) => void handleApprove(ok)}
        />

        <Viewport3D artifacts={artifacts} manifest={manifest} />

        <InspectorPanel
          artifacts={artifacts}
          activeSpec={activeSpec}
          verification={verification}
          manifest={manifest}
          retryCount={retryCount}
          maxRetries={maxRetries}
          conventions={conventions}
          lessons={lessons}
          logs={logs}
          onSaveConventions={handleSaveConventions}
        />
      </main>
    </div>
  );
}
