import { useEffect, useMemo, useRef, useState } from "react";
import { Canvas, useFrame, useThree } from "@react-three/fiber";
import { Edges, Grid, OrbitControls } from "@react-three/drei";
import { Activity, Box, CheckCircle2, Flame } from "lucide-react";
import * as THREE from "three";
import type { OrbitControls as OrbitControlsImpl } from "three-stdlib";
import {
  computeNumFins,
  computeTopClearance,
  type HeatsinkConfig,
} from "../types";

// 10 mm = 1 scene unit (enclosure ~ 10 x 6.5 x 14 units)
const SCALE = 0.1;

export type ThermalDataSource = "surrogate" | "openfoam";
type ViewMode = "heatmap" | "cad";
type CameraPreset = "iso" | "inlet" | "side" | "top";

const CAMERA_PRESETS: Record<
  CameraPreset,
  { position: [number, number, number]; target: [number, number, number] }
> = {
  iso: { position: [14.5, 10.5, -15.5], target: [0, 3.0, 0] },
  inlet: { position: [0, 3.8, -19.5], target: [0, 3.2, 0] },
  side: { position: [19.5, 4.2, 0], target: [0, 3.0, 0] },
  top: { position: [0, 21.5, -0.01], target: [0, 3.0, 0] },
};

const THERMAL_VERTEX_SHADER = /* glsl */ `
  varying vec3 vWorldPos;
  varying vec3 vWorldNormal;

  void main() {
    vec4 worldPosition = modelMatrix * vec4(position, 1.0);
    vWorldPos = worldPosition.xyz;
    vWorldNormal = normalize(mat3(modelMatrix) * normal);
    gl_Position = projectionMatrix * viewMatrix * worldPosition;
  }
`;

const THERMAL_FRAGMENT_SHADER = /* glsl */ `
  uniform float uScale;
  uniform float uBaseWid;
  uniform float uBaseLen;
  uniform float uBaseThick;
  uniform float uFinHeight;
  uniform float uFinThick;
  uniform float uFanOffsetX;
  uniform float uFanRadius;
  uniform float uInletVel;
  uniform float uTMin;
  uniform float uTMax;

  varying vec3 vWorldPos;
  varying vec3 vWorldNormal;

  float myCosh(float x) {
    return 0.5 * (exp(x) + exp(-x));
  }

  // 5-stop scientific thermal colormap: blue -> cyan -> green -> yellow -> red
  vec3 thermalColormap(float t) {
    float x = clamp(t, 0.0, 1.0);
    vec3 c0 = vec3(0.11, 0.34, 0.94); // Blue
    vec3 c1 = vec3(0.02, 0.76, 0.88); // Cyan
    vec3 c2 = vec3(0.14, 0.80, 0.36); // Green
    vec3 c3 = vec3(0.98, 0.80, 0.08); // Yellow
    vec3 c4 = vec3(0.94, 0.19, 0.16); // Red

    if (x < 0.25) return mix(c0, c1, x / 0.25);
    if (x < 0.50) return mix(c1, c2, (x - 0.25) / 0.25);
    if (x < 0.75) return mix(c2, c3, (x - 0.50) / 0.25);
    return mix(c3, c4, (x - 0.75) / 0.25);
  }

  void main() {
    // Convert scene world coordinates back to CAD millimeters
    vec3 posMm = vWorldPos / uScale;
    float x = posMm.x;
    float y = posMm.y;
    float z = posMm.z; // -baseLen/2 = fan inlet leading edge, +baseLen/2 = outlet edge

    // Normalized spatial coordinates on baseplate footprint
    float nx = clamp(x / max(uBaseWid * 0.5, 1.0), -1.0, 1.0);
    float nz = clamp(z / max(uBaseLen * 0.5, 1.0), -1.0, 1.0);
    float sz = clamp((z + uBaseLen * 0.5) / max(uBaseLen, 1.0), 0.0, 1.0);

    // Convective cooling footprint from circular fan jet (x = uFanOffsetX, z = -encLen/2)
    float dxFan = abs(x - uFanOffsetX) / max(uFanRadius, 1.0);
    float fanJet = exp(-0.68 * dxFan * dxFan);
    float inletProximity = pow(1.0 - sz, 1.15);

    // Velocity-dependent convective strength (h ~ v^0.7)
    float velNorm = clamp((uInletVel - 0.8) / (5.0 - 0.8), 0.0, 1.0);
    float velFactor = pow(max(uInletVel, 0.2) / 2.5, 0.7);
    float localCooling = velFactor * (0.42 + 0.58 * fanJet) * (0.35 + 0.65 * inletProximity);

    // Baseplate spreading: hottest at baseplate center (approaching T_max)
    float r2 = nx * nx * 0.55 + nz * nz * 0.45;
    float thetaBaseSpread = 1.0 - 0.13 * r2;
    float baseFanBias = (0.07 + 0.09 * velNorm) * fanJet * inletProximity;
    float thetaBase = clamp(thetaBaseSpread - baseFanBias, 0.15, 1.0);

    // Mild conduction drop across baseplate thickness
    float baseYFrac = clamp(y / max(uBaseThick, 0.1), 0.0, 1.0);
    float theta = thetaBase - 0.04 * baseYFrac;

    // Vertical fin decay via 1D fin efficiency: cosh(mH * (1 - xi)) / cosh(mH)
    if (y > uBaseThick) {
      float xi = clamp((y - uBaseThick) / max(uFinHeight, 0.1), 0.0, 1.0);
      float hRel = 0.60 + 1.05 * localCooling;
      float mH = 0.043 * uFinHeight * sqrt(hRel / max(uFinThick, 0.4));
      mH = clamp(mH, 0.25, 4.2);

      float finDecay = myCosh(mH * (1.0 - xi)) / myCosh(mH);
      // Extra convective wash on fan-facing leading edge of fins
      float finJetWash = 1.0 - (0.18 + 0.18 * velNorm) * xi * fanJet * inletProximity;
      float thetaRoot = thetaBase - 0.04;
      theta = thetaRoot * finDecay * finJetWash;
    }

    // Map local physical temperature T onto [uTMin, uTMax]
    float dT = max(uTMax - uTMin, 0.1);
    float localTemp = uTMin + clamp(theta, 0.0, 1.0) * dT;
    float tNorm = clamp((localTemp - uTMin) / dT, 0.0, 1.0);

    vec3 baseColor = thermalColormap(tNorm);

    // Subtle studio lighting to preserve 3D fin depth without distorting colormap readability
    vec3 N = normalize(vWorldNormal);
    vec3 L1 = normalize(vec3(0.55, 0.78, -0.45));
    vec3 L2 = normalize(vec3(-0.5, 0.4, 0.6));
    float diff1 = max(dot(N, L1), 0.0);
    float diff2 = max(dot(N, L2), 0.0);
    float hemi = 0.5 + 0.5 * N.y;
    float shade = 0.62 + 0.24 * diff1 + 0.09 * diff2 + 0.07 * hemi;

    vec3 finalColor = clamp(baseColor * shade, 0.0, 1.0);
    gl_FragColor = vec4(finalColor, 1.0);
  }
`;

function CameraRig({
  preset,
  presetTrigger,
}: {
  preset: CameraPreset;
  presetTrigger: number;
}) {
  const controlsRef = useRef<OrbitControlsImpl | null>(null);
  const { camera } = useThree();
  const lastTriggerRef = useRef<number>(-1);

  useFrame(() => {
    if (lastTriggerRef.current === presetTrigger) return;
    lastTriggerRef.current = presetTrigger;
    const cfg = CAMERA_PRESETS[preset];
    camera.position.set(...cfg.position);
    if (controlsRef.current) {
      controlsRef.current.target.set(...cfg.target);
      controlsRef.current.update();
    }
  });

  return (
    <OrbitControls
      ref={controlsRef}
      makeDefault
      enableDamping
      dampingFactor={0.08}
      minDistance={7}
      maxDistance={40}
      target={[0, 3.0, 0]}
    />
  );
}

function FanInletAssembly({ config }: { config: HeatsinkConfig }) {
  const rotorRef = useRef<THREE.Group | null>(null);
  const streamRef = useRef<THREE.Group | null>(null);

  const fanRadius = (config.fan_diameter_mm / 2) * SCALE;
  const xPos = config.fan_offset_x_mm * SCALE;
  const yPos = (config.enc_height_mm / 2) * SCALE;
  const zInlet = -(config.enc_len_mm / 2) * SCALE;
  const encLen = config.enc_len_mm * SCALE;

  useFrame((_, delta) => {
    const dt = Math.min(delta, 0.05);
    if (rotorRef.current) {
      rotorRef.current.rotation.z -= dt * (2.2 + config.inlet_velocity_ms * 2.4);
    }
    if (streamRef.current) {
      const children = streamRef.current.children;
      const speed = 1.6 + config.inlet_velocity_ms * 1.4;
      const travel = encLen * 0.82;
      for (let i = 0; i < children.length; i++) {
        const arrow = children[i];
        arrow.position.z += dt * speed;
        if (arrow.position.z > travel) {
          arrow.position.z -= travel;
        }
      }
    }
  });

  const bladeAngles = useMemo(
    () => Array.from({ length: 7 }, (_, i) => (i * Math.PI * 2) / 7),
    []
  );

  const streamOffsets = useMemo(() => {
    const r = fanRadius * 0.52;
    return [
      { x: 0, y: 0, zInit: 0.8 },
      { x: -r, y: r * 0.45, zInit: 3.6 },
      { x: r, y: r * 0.45, zInit: 6.4 },
      { x: -r * 0.65, y: -r * 0.55, zInit: 9.2 },
      { x: r * 0.65, y: -r * 0.55, zInit: 2.2 },
    ];
  }, [fanRadius]);

  return (
    <group position={[xPos, yPos, zInlet]}>
      {/* Circular inlet disk matching cad/build_case.py fan_inlet.stl */}
      <mesh rotation={[Math.PI / 2, 0, 0]} position={[0, 0, -0.06]}>
        <cylinderGeometry args={[fanRadius, fanRadius, 0.12, 48]} />
        <meshStandardMaterial
          color="#38bdf8"
          emissive="#0284c7"
          emissiveIntensity={0.45}
          transparent
          opacity={0.34}
          roughness={0.3}
          metalness={0.2}
          depthWrite={false}
        />
      </mesh>

      {/* Outer circular shroud ring */}
      <mesh position={[0, 0, -0.06]}>
        <torusGeometry args={[fanRadius, 0.11, 16, 48]} />
        <meshStandardMaterial
          color="#38bdf8"
          emissive="#0369a1"
          emissiveIntensity={0.4}
          metalness={0.5}
          roughness={0.3}
        />
      </mesh>

      {/* Spinning fan hub and blades */}
      <group ref={rotorRef} position={[0, 0, -0.1]}>
        <mesh rotation={[Math.PI / 2, 0, 0]}>
          <cylinderGeometry
            args={[fanRadius * 0.24, fanRadius * 0.24, 0.18, 24]}
          />
          <meshStandardMaterial
            color="#1e293b"
            metalness={0.6}
            roughness={0.4}
          />
        </mesh>
        {bladeAngles.map((angle, idx) => (
          <group key={idx} rotation={[0, 0, angle]}>
            <mesh position={[fanRadius * 0.56, 0, 0]} rotation={[0.35, 0, 0]}>
              <boxGeometry args={[fanRadius * 0.68, fanRadius * 0.16, 0.04]} />
              <meshStandardMaterial
                color="#7dd3fc"
                metalness={0.35}
                roughness={0.35}
                transparent
                opacity={0.85}
              />
            </mesh>
          </group>
        ))}
      </group>

      {/* Animated airflow streamlines (+Z direction) */}
      <group ref={streamRef} position={[0, 0, 0.4]}>
        {streamOffsets.map((s, idx) => (
          <mesh
            key={idx}
            position={[s.x, s.y, s.zInit]}
            rotation={[Math.PI / 2, 0, 0]}
          >
            <coneGeometry args={[0.14, 0.55, 10]} />
            <meshBasicMaterial
              color="#38bdf8"
              transparent
              opacity={0.48}
              depthWrite={false}
            />
          </mesh>
        ))}
      </group>
    </group>
  );
}

function HeatsinkAssembly({
  config,
  viewMode,
  tMinK,
  tMaxK,
}: {
  config: HeatsinkConfig;
  viewMode: ViewMode;
  tMinK: number;
  tMaxK: number;
}) {
  const numFins = computeNumFins(config);

  const baseW = config.base_wid_mm * SCALE;
  const baseH = config.base_thick_mm * SCALE;
  const baseL = config.base_len_mm * SCALE;

  const finH = config.fin_height_mm * SCALE;
  const finT = config.fin_thickness_mm * SCALE;

  const encW = config.enc_wid_mm * SCALE;
  const encH = config.enc_height_mm * SCALE;
  const encL = config.enc_len_mm * SCALE;

  // Shared thermal shader material across baseplate & all fins (zero-cost uniform updates)
  const thermalMaterial = useMemo(
    () =>
      new THREE.ShaderMaterial({
        vertexShader: THERMAL_VERTEX_SHADER,
        fragmentShader: THERMAL_FRAGMENT_SHADER,
        uniforms: {
          uScale: { value: SCALE },
          uBaseWid: { value: config.base_wid_mm },
          uBaseLen: { value: config.base_len_mm },
          uBaseThick: { value: config.base_thick_mm },
          uFinHeight: { value: config.fin_height_mm },
          uFinThick: { value: config.fin_thickness_mm },
          uFanOffsetX: { value: config.fan_offset_x_mm },
          uFanRadius: { value: config.fan_diameter_mm / 2 },
          uInletVel: { value: config.inlet_velocity_ms },
          uTMin: { value: tMinK },
          uTMax: { value: tMaxK },
        },
      }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    []
  );

  // Keep shader uniforms synced dynamically with sliders and thermal bounds
  useEffect(() => {
    const u = thermalMaterial.uniforms;
    u.uBaseWid.value = config.base_wid_mm;
    u.uBaseLen.value = config.base_len_mm;
    u.uBaseThick.value = config.base_thick_mm;
    u.uFinHeight.value = config.fin_height_mm;
    u.uFinThick.value = config.fin_thickness_mm;
    u.uFanOffsetX.value = config.fan_offset_x_mm;
    u.uFanRadius.value = config.fan_diameter_mm / 2;
    u.uInletVel.value = config.inlet_velocity_ms;
    u.uTMin.value = tMinK;
    u.uTMax.value = Math.max(tMaxK, tMinK + 0.1);
  }, [thermalMaterial, config, tMinK, tMaxK]);

  useEffect(() => {
    return () => {
      thermalMaterial.dispose();
    };
  }, [thermalMaterial]);

  const finXPositions = useMemo(() => {
    const pitch = config.fin_thickness_mm + config.fin_spacing_mm;
    const arrayWidth =
      numFins * config.fin_thickness_mm + (numFins - 1) * config.fin_spacing_mm;
    const xStart = -arrayWidth / 2;
    const positions: number[] = [];
    for (let i = 0; i < numFins; i++) {
      const centerX = xStart + i * pitch + config.fin_thickness_mm / 2;
      positions.push(centerX * SCALE);
    }
    return positions;
  }, [config.fin_thickness_mm, config.fin_spacing_mm, numFins]);

  const isHeatmap = viewMode === "heatmap";
  const edgeColor = isHeatmap ? "#0f172a" : "#64748b";
  const baseEdgeColor = isHeatmap ? "#0f172a" : "#475569";

  return (
    <group>
      {/* Heat source pad under baseplate (50 W thermal load indicator) */}
      <mesh position={[0, 0.015, 0]}>
        <boxGeometry args={[baseW * 0.96, 0.03, baseL * 0.96]} />
        <meshStandardMaterial
          color="#f97316"
          emissive="#ea580c"
          emissiveIntensity={0.65}
          roughness={0.5}
        />
      </mesh>

      {/* Baseplate */}
      <mesh position={[0, baseH / 2, 0]} castShadow receiveShadow>
        <boxGeometry args={[baseW, baseH, baseL]} />
        {isHeatmap ? (
          <primitive
            object={thermalMaterial}
            attach="material"
            dispose={null}
          />
        ) : (
          <meshStandardMaterial
            color="#cbd5e1"
            metalness={0.78}
            roughness={0.28}
          />
        )}
        <Edges threshold={15} color={baseEdgeColor} />
      </mesh>

      {/* Straight extruded aluminum fins */}
      {finXPositions.map((finX, idx) => (
        <mesh
          key={idx}
          position={[finX, baseH + finH / 2, 0]}
          castShadow
          receiveShadow
        >
          <boxGeometry args={[finT, finH, baseL]} />
          {isHeatmap ? (
            <primitive
              object={thermalMaterial}
              attach="material"
              dispose={null}
            />
          ) : (
            <meshStandardMaterial
              color="#e2e8f0"
              metalness={0.8}
              roughness={0.24}
            />
          )}
          <Edges threshold={15} color={edgeColor} />
        </mesh>
      ))}

      {/* Circular fan inlet on y = -enc_len/2 (Three.js z = -encL/2) */}
      <FanInletAssembly config={config} />

      {/* Outlet face indicator on y = +enc_len/2 (Three.js z = +encL/2) */}
      <mesh position={[0, encH / 2, encL / 2 + 0.03]}>
        <planeGeometry args={[encW * 0.96, encH * 0.96]} />
        <meshBasicMaterial
          color="#f59e0b"
          transparent
          opacity={0.06}
          side={THREE.DoubleSide}
          depthWrite={false}
        />
        <Edges color="#f59e0b" />
      </mesh>

      {/* Translucent enclosure box */}
      <mesh position={[0, encH / 2, 0]} renderOrder={2}>
        <boxGeometry args={[encW, encH, encL]} />
        <meshStandardMaterial
          color="#38bdf8"
          transparent
          opacity={0.09}
          roughness={0.15}
          metalness={0.1}
          side={THREE.DoubleSide}
          depthWrite={false}
        />
        <Edges color="#38bdf8" />
      </mesh>
    </group>
  );
}

interface HeatsinkPreview3DProps {
  config: HeatsinkConfig;
  tMinK: number;
  tMaxK: number;
  thermalSource: ThermalDataSource;
  hasThermalEstimate: boolean;
}

export function HeatsinkPreview3D({
  config,
  tMinK,
  tMaxK,
  thermalSource,
  hasThermalEstimate,
}: HeatsinkPreview3DProps) {
  const [preset, setPreset] = useState<CameraPreset>("iso");
  const [presetTrigger, setPresetTrigger] = useState(0);
  const [viewMode, setViewMode] = useState<ViewMode>("heatmap");

  const numFins = computeNumFins(config);
  const clearance = computeTopClearance(config);
  const tMidK = (tMinK + tMaxK) * 0.5;

  const selectPreset = (next: CameraPreset) => {
    setPreset(next);
    setPresetTrigger((n) => n + 1);
  };

  return (
    <section
      aria-label="Live 3D heatsink preview"
      className="relative h-[400px] lg:h-[450px] w-full overflow-hidden rounded-xl border border-slate-800 bg-gradient-to-b from-slate-900 to-slate-950"
    >
      {/* Top-left telemetry & source badge */}
      <div className="pointer-events-none absolute left-3 top-3 z-10 flex max-w-[60%] flex-wrap items-center gap-1.5">
        <span className="rounded-md border border-slate-700/80 bg-slate-900/85 px-2.5 py-1 text-xs font-medium text-slate-200 backdrop-blur-sm">
          3D Live CAD Preview
        </span>
        <span className="rounded-md border border-slate-800 bg-slate-900/80 px-2 py-1 font-mono text-[11px] text-slate-300 backdrop-blur-sm">
          {numFins} fins · H={config.fin_height_mm.toFixed(1)} mm · gap=
          {clearance.toFixed(1)} mm
        </span>
        <span className="rounded-md border border-sky-500/30 bg-sky-950/70 px-2 py-1 font-mono text-[11px] text-sky-300 backdrop-blur-sm">
          Fan Δx={config.fan_offset_x_mm >= 0 ? "+" : ""}
          {config.fan_offset_x_mm.toFixed(1)} mm · v=
          {config.inlet_velocity_ms.toFixed(1)} m/s
        </span>
      </div>

      {/* Top-right view mode toggle & camera preset selector */}
      <div className="absolute right-3 top-3 z-10 flex flex-wrap items-center justify-end gap-2">
        {/* Thermal Heatmap vs Aluminum CAD toggle */}
        <div
          role="group"
          aria-label="3D visualization mode"
          className="inline-flex items-center rounded-lg border border-slate-700/80 bg-slate-900/90 p-0.5 backdrop-blur-sm"
        >
          <button
            type="button"
            aria-pressed={viewMode === "heatmap"}
            onClick={() => setViewMode("heatmap")}
            className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-[11px] font-medium transition ${
              viewMode === "heatmap"
                ? "bg-gradient-to-r from-sky-500/25 via-amber-500/25 to-rose-500/25 text-slate-100 ring-1 ring-amber-400/40"
                : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
            }`}
          >
            <Flame className="h-3 w-3 text-rose-400" />
            Thermal Heatmap
          </button>
          <button
            type="button"
            aria-pressed={viewMode === "cad"}
            onClick={() => setViewMode("cad")}
            className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-[11px] font-medium transition ${
              viewMode === "cad"
                ? "bg-slate-700/80 text-slate-100 ring-1 ring-slate-500/50"
                : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
            }`}
          >
            <Box className="h-3 w-3 text-slate-300" />
            Aluminum CAD
          </button>
        </div>

        {/* Camera Presets */}
        <div className="flex items-center gap-0.5 rounded-lg border border-slate-700/80 bg-slate-900/90 p-0.5 backdrop-blur-sm">
          {(
            [
              ["iso", "Iso"],
              ["inlet", "Inlet"],
              ["side", "Side"],
              ["top", "Top"],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              onClick={() => selectPreset(key)}
              className={`rounded-md px-2 py-1 text-[11px] font-medium transition ${
                preset === key
                  ? "bg-sky-500/20 text-sky-300"
                  : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
              }`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {/* Bottom HUD: Thermal Color Legend Bar (in Heatmap mode) or CAD Legend */}
      <div className="pointer-events-none absolute bottom-3 left-3 right-3 z-10 flex flex-wrap items-end justify-between gap-2 text-[11px] text-slate-400">
        {viewMode === "heatmap" ? (
          <div className="w-full max-w-[360px] rounded-lg border border-slate-700/80 bg-slate-950/88 px-3 py-2 backdrop-blur-md">
            <div className="mb-1.5 flex items-center justify-between gap-2">
              <span className="text-[11px] font-semibold text-slate-200">
                Temperature Scale
              </span>
              {thermalSource === "openfoam" ? (
                <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-semibold text-emerald-300">
                  <CheckCircle2 className="h-3 w-3" />
                  OpenFOAM Verified
                </span>
              ) : (
                <span className="inline-flex items-center gap-1 rounded-full border border-amber-500/35 bg-amber-500/10 px-2 py-0.5 text-[10px] font-semibold text-amber-300">
                  <Activity className="h-3 w-3" />
                  {hasThermalEstimate
                    ? "Surrogate Estimate"
                    : "Surrogate Estimate (default)"}
                </span>
              )}
            </div>

            {/* 5-stop gradient bar matching shader: blue -> cyan -> green -> yellow -> red */}
            <div
              className="h-2.5 w-full rounded-full ring-1 ring-slate-700/80"
              style={{
                background:
                  "linear-gradient(to right, #1c57f0 0%, #05c2e0 25%, #24cc5c 50%, #facc14 75%, #f03029 100%)",
              }}
            />

            <div className="mt-1.5 flex items-start justify-between font-mono text-[10px] tabular-nums">
              <div className="text-left">
                <div className="font-semibold text-sky-300">
                  {tMinK.toFixed(1)} K
                </div>
                <div className="text-slate-400">
                  {(tMinK - 273.15).toFixed(1)} °C (T_min)
                </div>
              </div>
              <div className="text-center">
                <div className="text-slate-300">{tMidK.toFixed(1)} K</div>
                <div className="text-slate-500">
                  {(tMidK - 273.15).toFixed(1)} °C
                </div>
              </div>
              <div className="text-right">
                <div className="font-semibold text-rose-300">
                  {tMaxK.toFixed(1)} K
                </div>
                <div className="text-slate-400">
                  {(tMaxK - 273.15).toFixed(1)} °C (T_max)
                </div>
              </div>
            </div>
          </div>
        ) : (
          <div className="flex items-center gap-3 rounded-md border border-slate-800/90 bg-slate-950/75 px-2.5 py-1 backdrop-blur-sm">
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2 w-2 rounded-full bg-sky-400" />
              Fan Inlet &amp; Enclosure
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2 w-2 rounded-full bg-slate-300" />
              Aluminum Fins
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2 w-2 rounded-full bg-amber-500" />
              Outlet / 50 W Heat Source
            </span>
          </div>
        )}

        <span className="hidden sm:inline rounded-md border border-slate-800/90 bg-slate-950/75 px-2 py-1 text-slate-400 backdrop-blur-sm">
          Drag to orbit · Scroll to zoom · Right-drag to pan
        </span>
      </div>

      <Canvas
        shadows
        dpr={[1, 2]}
        camera={{
          position: [14.5, 10.5, -15.5],
          fov: 36,
          near: 0.1,
          far: 120,
        }}
      >
        <color attach="background" args={["#090e17"]} />
        <ambientLight intensity={0.6} />
        <hemisphereLight args={["#dbeafe", "#1e293b", 0.65]} />
        <directionalLight
          position={[14, 20, -12]}
          intensity={1.35}
          castShadow
          shadow-mapSize-width={1024}
          shadow-mapSize-height={1024}
        />
        <directionalLight position={[-12, 10, 14]} intensity={0.55} />

        <HeatsinkAssembly
          config={config}
          viewMode={viewMode}
          tMinK={tMinK}
          tMaxK={tMaxK}
        />

        <Grid
          position={[0, -0.02, 0]}
          args={[34, 34]}
          cellSize={1}
          cellThickness={0.5}
          cellColor="#1e293b"
          sectionSize={5}
          sectionThickness={0.9}
          sectionColor="#334155"
          fadeDistance={36}
          fadeStrength={1.2}
        />

        <CameraRig preset={preset} presetTrigger={presetTrigger} />
      </Canvas>
    </section>
  );
}
