import { useEffect, useState } from 'react';
import { Play, Layers, Terminal, CheckCircle2, XCircle, Loader2, Grid3x3 } from 'lucide-react';
import { CadViewport } from './components/CadViewport';
import { BoundaryConditionPanel } from './components/BoundaryConditionPanel';
import {
  triggerSolve,
  triggerSphereMesh,
  getJobStatus,
  getArtifactJson,
  type BoundaryCondition,
  type BenchmarkMetrics,
  type MeshPreviewData,
} from './api/simosim';

export interface FieldResult {
  field_name: string;
  unit: string;
  min: number;
  max: number;
  node_count: number;
  positions: [number, number, number][];
  values: number[];
  vectors?: [number, number, number][];
}

export interface WindTunnelConfig {
  length_m: number;
  width_m: number;
  height_m: number;
  nx: number;
  ny: number;
  nz: number;
}

export interface SphereConfig {
  cx_m: number;
  cy_m: number;
  cz_m: number;
  radius_m: number;
  refinement_level_min: number;
  refinement_level_max: number;
  n_cells_between_levels: number;
}

const DEFAULT_CASE_ID = 'bef52fac-0929-4695-b331-493e2f6586a7';

export default function App() {
  const [caseId, setCaseId] = useState(DEFAULT_CASE_ID);
  const [benchmark, setBenchmark] = useState<
    | 'heatsink_thermal'
    | 'fin_conduction'
    | 'poiseuille_channel'
    | 'wind_tunnel_empty'
    | 'wind_tunnel_sphere'
    | 'cantilever_beam'
  >('heatsink_thermal');
  const [selectedFaceId, setSelectedFaceId] = useState<number | null>(null);
  const [boundaryConditions, setBoundaryConditions] = useState<BoundaryCondition[]>([]);
  const [showContour, setShowContour] = useState(false);

  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [activeJobKind, setActiveJobKind] = useState<'solve' | 'mesh' | null>(null);
  const [jobState, setJobState] = useState<string>('idle');
  const [logs, setLogs] = useState<string[]>(['Workbench ready. Connected to http://localhost:8000']);
  const [metrics, setMetrics] = useState<BenchmarkMetrics | null>(null);
  const [fieldResult, setFieldResult] = useState<FieldResult | null>(null);
  const [pressureResult, setPressureResult] = useState<FieldResult | null>(null);
  const [meshPreview, setMeshPreview] = useState<MeshPreviewData | null>(null);
  const [cfdField, setCfdField] = useState<'velocity' | 'pressure'>('velocity');

  const [tunnelConfig, setTunnelConfig] = useState<WindTunnelConfig>({
    length_m: 0.10,
    width_m: 0.02,
    height_m: 0.02,
    nx: 30,
    ny: 10,
    nz: 10,
  });

  const [sphereConfig, setSphereConfig] = useState<SphereConfig>({
    cx_m: 0.035,
    cy_m: 0.010,
    cz_m: 0.010,
    radius_m: 0.004,
    refinement_level_min: 1,
    refinement_level_max: 2,
    n_cells_between_levels: 2,
  });

  const isWindTunnelBenchmark =
    benchmark === 'wind_tunnel_empty' || benchmark === 'wind_tunnel_sphere';
  const isJobBusy = jobState === 'running' || jobState === 'queued';

  const appendLog = (msg: string) => {
    setLogs((prev) => [...prev, `[${new Date().toLocaleTimeString()}] ${msg}`]);
  };

  const handleSaveBC = (bc: BoundaryCondition) => {
    setBoundaryConditions((prev) => [...prev.filter((x) => x.face_id !== bc.face_id), bc]);
    appendLog(`Assigned ${bc.type} (${bc.value} ${bc.unit}) to Face #${bc.face_id}`);
  };

  const handleDeleteBC = (faceId: number) => {
    setBoundaryConditions((prev) => prev.filter((x) => x.face_id !== faceId));
    appendLog(`Removed BC from Face #${faceId}`);
  };

  const buildSphereParams = (): Record<string, unknown> => ({
    boundary_conditions: boundaryConditions,
    length_m: tunnelConfig.length_m,
    width_m: tunnelConfig.width_m,
    height_m: tunnelConfig.height_m,
    nx: tunnelConfig.nx,
    ny: tunnelConfig.ny,
    nz: tunnelConfig.nz,
    sphere_cx_m: sphereConfig.cx_m,
    sphere_cy_m: sphereConfig.cy_m,
    sphere_cz_m: sphereConfig.cz_m,
    sphere_radius_m: sphereConfig.radius_m,
    sphere: {
      cx: sphereConfig.cx_m,
      cy: sphereConfig.cy_m,
      cz: sphereConfig.cz_m,
      r: sphereConfig.radius_m,
    },
    refinement_level_min: sphereConfig.refinement_level_min,
    refinement_level_max: sphereConfig.refinement_level_max,
    n_cells_between_levels: sphereConfig.n_cells_between_levels,
  });

  const handleGenerateMesh = async () => {
    if (benchmark !== 'wind_tunnel_sphere') return;
    try {
      setShowContour(false);
      setFieldResult(null);
      setPressureResult(null);
      setMetrics(null);
      setJobState('queued');
      setActiveJobKind('mesh');

      const params = buildSphereParams();
      appendLog(
        `Generating snappyHexMesh for case ${caseId.slice(0, 8)} ` +
          `(${tunnelConfig.nx}×${tunnelConfig.ny}×${tunnelConfig.nz}, ` +
          `levels ${sphereConfig.refinement_level_min}..${sphereConfig.refinement_level_max}, ` +
          `nCellsBetweenLevels=${sphereConfig.n_cells_between_levels})...`
      );

      const res = await triggerSphereMesh(caseId, params);
      setActiveJobId(res.job_id);
      appendLog(`Mesh job queued: ${res.job_id}`);
    } catch (err) {
      setJobState('failed');
      setActiveJobKind(null);
      appendLog(`Mesh error: ${(err as Error).message}`);
    }
  };

  const handleRunSolve = async () => {
    // Do not run without at least one assigned face BC on the real 3D heat sink
    if (benchmark === 'heatsink_thermal' && boundaryConditions.length === 0) {
      setShowContour(false);
      setFieldResult(null);
      setPressureResult(null);
      setMetrics(null);
      setJobState('idle');
      appendLog('No face boundary conditions assigned. Select a face and assign a BC first.');
      return;
    }

    try {
      setMetrics(null);
      setFieldResult(null);
      setPressureResult(null);
      setJobState('queued');
      setActiveJobKind('solve');

      // Map assigned UI boundary conditions into solver params
      const params: Record<string, unknown> =
        benchmark === 'wind_tunnel_sphere'
          ? buildSphereParams()
          : { boundary_conditions: boundaryConditions };

      if (benchmark === 'wind_tunnel_empty') {
        params.length_m = tunnelConfig.length_m;
        params.width_m = tunnelConfig.width_m;
        params.height_m = tunnelConfig.height_m;
        params.nx = tunnelConfig.nx;
        params.ny = tunnelConfig.ny;
        params.nz = tunnelConfig.nz;
      }

      const inletBC = boundaryConditions.find((bc) => bc.type === 'inlet_velocity');
      if (inletBC && inletBC.value > 0) {
        params.inlet_velocity_m_s = inletBC.value;
      }

      const tempBCs = boundaryConditions.filter((bc) => bc.type === 'temperature');
      if (tempBCs.length > 0) {
        params.t_base_k = tempBCs[0].value;
      }
      if (tempBCs.length > 1) {
        params.t_ambient_k = tempBCs[1].value;
      }

      const convBC = boundaryConditions.find((bc) => bc.type === 'convection');
      if (convBC && convBC.value > 0) {
        params.h_w_m2k = convBC.value;
      }

      appendLog(
        `Dispatching ${benchmark} for case ${caseId.slice(0, 8)}` +
          (isWindTunnelBenchmark
            ? ` (${tunnelConfig.length_m}×${tunnelConfig.width_m}×${tunnelConfig.height_m} m, ${tunnelConfig.nx}×${tunnelConfig.ny}×${tunnelConfig.nz} mesh)`
            : '') +
          (benchmark === 'wind_tunnel_sphere'
            ? ` [sphere c=(${sphereConfig.cx_m}, ${sphereConfig.cy_m}, ${sphereConfig.cz_m}) m, r=${sphereConfig.radius_m} m, lvl ${sphereConfig.refinement_level_min}..${sphereConfig.refinement_level_max}]`
            : '') +
          (params.t_base_k ? ` (T_base = ${params.t_base_k} K)` : '') +
          (params.inlet_velocity_m_s ? ` (U_in = ${params.inlet_velocity_m_s} m/s)` : '') +
          '...'
      );

      const res = await triggerSolve(caseId, benchmark, params);
      setActiveJobId(res.job_id);
      appendLog(`Job queued: ${res.job_id}`);
    } catch (err) {
      setJobState('failed');
      setActiveJobKind(null);
      appendLog(`Error: ${(err as Error).message}`);
    }
  };

  useEffect(() => {
    if (!activeJobId || jobState === 'completed' || jobState === 'failed') return;

    const timer = setInterval(async () => {
      try {
        const status = await getJobStatus(activeJobId);
        setJobState(status.status);
        appendLog(`Job ${activeJobId.slice(0, 8)} -> ${status.status}`);

        if (status.status === 'completed') {
          try {
            const m = await getArtifactJson<BenchmarkMetrics>(activeJobId, 'metrics.json');
            setMetrics(m);
            appendLog(`metrics.json loaded (passed_verification=${String(m.passed_verification)})`);
          } catch {
            appendLog('No metrics.json for this job');
          }

          if (benchmark === 'wind_tunnel_sphere') {
            try {
              const mp = await getArtifactJson<MeshPreviewData>(activeJobId, 'mesh_preview.json');
              setMeshPreview(mp);
              appendLog(
                `mesh_preview.json loaded (${mp.stats.cell_count} cells, ${mp.stats.sphere_patch_faces} sphere faces)`
              );
            } catch {
              appendLog('No mesh_preview.json for this job');
            }
          }

          if (activeJobKind !== 'mesh') {
            try {
              const f = await getArtifactJson<FieldResult>(activeJobId, 'field_result.json');
              setFieldResult(f);
              appendLog(`field_result.json loaded (${f.node_count} nodes: ${f.min}–${f.max} ${f.unit})`);
            } catch {
              appendLog('No field_result.json for this job (using fallback preview)');
            }

            if (benchmark === 'wind_tunnel_empty' || benchmark === 'wind_tunnel_sphere') {
              try {
                const p = await getArtifactJson<FieldResult>(activeJobId, 'pressure_result.json');
                setPressureResult(p);
                appendLog(`pressure_result.json loaded (${p.node_count} nodes: ${p.min}–${p.max} ${p.unit})`);
              } catch {
                appendLog('No pressure_result.json for this job');
              }
            }

            setShowContour(true);
          }

          clearInterval(timer);
        } else if (status.status === 'failed') {
          appendLog(`Job failed: ${status.error_message || 'Unknown error'}`);
          clearInterval(timer);
        }
      } catch (err) {
        appendLog(`Poll error: ${(err as Error).message}`);
      }
    }, 1500);

    return () => clearInterval(timer);
  }, [activeJobId, activeJobKind, jobState, benchmark]);

  const activeFieldResult =
    isWindTunnelBenchmark && cfdField === 'pressure' && pressureResult
      ? pressureResult
      : fieldResult;

  const contourLabel =
    benchmark === 'cantilever_beam'
      ? 'von Mises Stress'
      : benchmark === 'fin_conduction' || benchmark === 'heatsink_thermal'
      ? 'Temperature (K)'
      : isWindTunnelBenchmark
      ? cfdField === 'pressure'
        ? 'Kinematic Pressure (m²/s²)'
        : 'Velocity Magnitude (m/s)'
      : 'Pressure Drop (Pa)';

  return (
    <div className="flex h-screen flex-col overflow-hidden bg-[#0b0f17] text-slate-100">
      {/* Top Toolbar */}
      <header className="flex items-center justify-between border-b border-slate-800 bg-slate-950 px-4 py-2.5">
        <div className="flex items-center gap-3">
          <span className="text-sm font-bold tracking-wider text-cyan-400">SIMOSIM</span>
          <span className="text-xs text-slate-500">Phase 4 Workbench</span>
        </div>

        <div className="flex items-center gap-2">
          <input
            value={caseId}
            onChange={(e) => setCaseId(e.target.value)}
            placeholder="Case ID"
            className="w-64 rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-slate-200"
          />
          <select
            value={benchmark}
            onChange={(e) => {
              const next = e.target.value as typeof benchmark;
              setBenchmark(next);
              setShowContour(false);
              setFieldResult(null);
              setPressureResult(null);
              setMeshPreview(null);
              setMetrics(null);
              setSelectedFaceId(null);
              setJobState('idle');
              setActiveJobKind(null);
              appendLog(`Switched benchmark to ${next}`);
            }}
            className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-slate-200"
          >
            <option value="heatsink_thermal">Heat Sink: 3D Thermal (Real Mesh)</option>
            <option value="wind_tunnel_empty">CFD: Empty Wind Tunnel (OpenFOAM)</option>
            <option value="wind_tunnel_sphere">CFD: Wind Tunnel + Sphere (OpenFOAM)</option>
            <option value="fin_conduction">Heat: 1D Fin Conduction</option>
            <option value="poiseuille_channel">CFD: Poiseuille Channel</option>
            <option value="cantilever_beam">FEA: Cantilever Beam</option>
          </select>

          {isWindTunnelBenchmark && (
            <div className="flex items-center rounded border border-slate-700 bg-slate-900 p-0.5 text-xs">
              <button
                onClick={() => setCfdField('velocity')}
                className={`rounded px-2 py-0.5 transition ${
                  cfdField === 'velocity'
                    ? 'bg-cyan-600 text-white'
                    : 'text-slate-300 hover:bg-slate-800'
                }`}
              >
                Velocity
              </button>
              <button
                onClick={() => setCfdField('pressure')}
                disabled={!pressureResult}
                className={`rounded px-2 py-0.5 transition disabled:opacity-40 ${
                  cfdField === 'pressure'
                    ? 'bg-cyan-600 text-white'
                    : 'text-slate-300 hover:bg-slate-800'
                }`}
              >
                Pressure
              </button>
            </div>
          )}

          <button
            onClick={() => setShowContour((s) => !s)}
            className={`flex items-center gap-1 rounded border px-2.5 py-1 text-xs ${
              showContour
                ? 'border-cyan-500 bg-cyan-500/20 text-cyan-300'
                : 'border-slate-700 bg-slate-900 text-slate-300'
            }`}
          >
            <Layers className="h-3.5 w-3.5" />
            Contour
          </button>

          {benchmark === 'wind_tunnel_sphere' && (
            <button
              onClick={handleGenerateMesh}
              disabled={isJobBusy}
              className="flex items-center gap-1.5 rounded border border-amber-500/60 bg-amber-500/15 px-3 py-1 text-xs font-semibold text-amber-300 hover:bg-amber-500/25 disabled:opacity-50"
            >
              {isJobBusy && activeJobKind === 'mesh' ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Grid3x3 className="h-3.5 w-3.5" />
              )}
              Generate Mesh
            </button>
          )}

          <button
            onClick={handleRunSolve}
            disabled={
              isJobBusy ||
              (benchmark === 'heatsink_thermal' && boundaryConditions.length === 0)
            }
            className="flex items-center gap-1.5 rounded bg-cyan-600 px-3 py-1 text-xs font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
          >
            {isJobBusy && activeJobKind === 'solve' ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Play className="h-3.5 w-3.5" />
            )}
            Run Solve
          </button>
        </div>
      </header>

      {/* Main Workspace */}
      <div className="flex flex-1 overflow-hidden">
        <div className="flex-1">
          <CadViewport
            benchmark={benchmark}
            selectedFaceId={selectedFaceId}
            onSelectFace={setSelectedFaceId}
            boundaryConditions={boundaryConditions}
            showContour={showContour}
            contourMetricLabel={contourLabel}
            fieldResult={activeFieldResult}
            velocityFieldResult={fieldResult}
            meshPreview={meshPreview}
            tunnelConfig={tunnelConfig}
            onChangeTunnelConfig={setTunnelConfig}
            sphereConfig={sphereConfig}
            onChangeSphereConfig={setSphereConfig}
            onGenerateMesh={handleGenerateMesh}
            isJobBusy={isJobBusy}
          />
        </div>
        <BoundaryConditionPanel
          selectedFaceId={selectedFaceId}
          boundaryConditions={boundaryConditions}
          onSaveBC={handleSaveBC}
          onDeleteBC={handleDeleteBC}
        />
      </div>

      {/* Bottom Log & Metrics Drawer */}
      <footer className="flex h-44 border-t border-slate-800 bg-slate-950">
        <div className="flex-1 overflow-y-auto border-r border-slate-800 p-3 font-mono text-[11px] text-slate-300">
          <div className="mb-1.5 flex items-center gap-1.5 text-slate-400">
            <Terminal className="h-3.5 w-3.5" />
            <span>Solver Stream &amp; Residuals</span>
          </div>
          {logs.map((line, idx) => (
            <div key={idx} className="leading-5">
              {line}
            </div>
          ))}
        </div>

        <div className="w-96 overflow-y-auto p-3 text-xs">
          <div className="mb-2 flex items-center justify-between">
            <span className="font-semibold text-slate-300">Verification Metrics</span>
            {metrics &&
              (metrics.passed_verification ? (
                <span className="flex items-center gap-1 text-emerald-400">
                  <CheckCircle2 className="h-3.5 w-3.5" /> Passed
                </span>
              ) : (
                <span className="flex items-center gap-1 text-rose-400">
                  <XCircle className="h-3.5 w-3.5" /> Failed
                </span>
              ))}
          </div>

          {meshPreview && (
            <div className="mb-2 grid grid-cols-2 gap-1.5 rounded border border-amber-500/30 bg-amber-500/10 px-2 py-1.5 text-[11px]">
              <div>
                <span className="text-slate-400">Cells: </span>
                <span className="font-mono font-semibold text-amber-200">
                  {meshPreview.stats.cell_count.toLocaleString()}
                </span>
              </div>
              <div>
                <span className="text-slate-400">Sphere Faces: </span>
                <span className="font-mono font-semibold text-amber-200">
                  {meshPreview.stats.sphere_patch_faces.toLocaleString()}
                </span>
              </div>
            </div>
          )}

          {metrics ? (
            <pre className="rounded bg-slate-900 p-2 text-[11px] text-cyan-200">
              {JSON.stringify(metrics, null, 2)}
            </pre>
          ) : (
            <div className="text-slate-500">
              Run Generate Mesh or Run Solve to populate metrics.json
            </div>
          )}
        </div>
      </footer>
    </div>
  );
}
