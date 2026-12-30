import { Suspense, useEffect, useMemo, useState } from 'react';
import { Canvas, useLoader } from '@react-three/fiber';
import { Center, GizmoHelper, GizmoViewport, Grid, OrbitControls } from '@react-three/drei';
import { Box, Grid as GridIcon, Layers } from 'lucide-react';
import * as THREE from 'three';
import { STLLoader } from 'three/examples/jsm/loaders/STLLoader.js';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import type { ArtifactRef, RunManifest } from '../types';

interface Viewport3DProps {
  artifacts: ArtifactRef[];
  manifest: RunManifest | null;
}

function STLModel({ url, wireframe }: { url: string; wireframe: boolean }) {
  const geometry = useLoader(STLLoader, url);

  const normalizedGeometry = useMemo(() => {
    const geom = geometry.clone();
    geom.computeVertexNormals();
    geom.center();
    return geom;
  }, [geometry]);

  useEffect(() => {
    return () => {
      normalizedGeometry.dispose();
    };
  }, [normalizedGeometry]);

  return (
    <Center>
      <mesh geometry={normalizedGeometry} castShadow receiveShadow>
        <meshStandardMaterial
          color="#38bdf8"
          metalness={0.35}
          roughness={0.35}
          wireframe={wireframe}
        />
      </mesh>
    </Center>
  );
}

function GLBModel({ url, wireframe }: { url: string; wireframe: boolean }) {
  const gltf = useLoader(GLTFLoader, url);

  const clonedScene = useMemo(() => {
    const scene = gltf.scene.clone(true);
    scene.traverse((child) => {
      if ((child as THREE.Mesh).isMesh) {
        const mesh = child as THREE.Mesh;
        mesh.castShadow = true;
        mesh.receiveShadow = true;
        mesh.material = new THREE.MeshStandardMaterial({
          color: '#38bdf8',
          metalness: 0.35,
          roughness: 0.35,
          wireframe,
        });
      }
    });
    return scene;
  }, [gltf.scene, wireframe]);

  return (
    <Center>
      <primitive object={clonedScene} />
    </Center>
  );
}

export function Viewport3D({ artifacts, manifest }: Viewport3DProps) {
  const [wireframe, setWireframe] = useState(false);
  const [showGrid, setShowGrid] = useState(true);
  const [preferredFormat, setPreferredFormat] = useState<'stl' | 'glb'>('stl');

  const stlArtifact = useMemo(
    () => [...artifacts].reverse().find((a) => a.kind.toLowerCase() === 'stl' && a.url),
    [artifacts]
  );
  const glbArtifact = useMemo(
    () => [...artifacts].reverse().find((a) => a.kind.toLowerCase() === 'glb' && a.url),
    [artifacts]
  );

  const activeModel = useMemo(() => {
    if (preferredFormat === 'glb' && glbArtifact?.url) {
      return { kind: 'glb' as const, url: glbArtifact.url };
    }
    if (stlArtifact?.url) {
      return { kind: 'stl' as const, url: stlArtifact.url };
    }
    if (glbArtifact?.url) {
      return { kind: 'glb' as const, url: glbArtifact.url };
    }
    return null;
  }, [preferredFormat, stlArtifact, glbArtifact]);

  const bbox = manifest?.bbox ?? null;
  const cameraDistance = useMemo(() => {
    if (!bbox) return 140;
    const maxDim = Math.max(...bbox.size, 20);
    return maxDim * 1.9;
  }, [bbox]);

  return (
    <section className="relative flex h-full flex-col bg-slate-950">
      {/* Top Floating Viewport Controls */}
      <div className="pointer-events-none absolute left-3 right-3 top-3 z-10 flex items-center justify-between gap-2">
        <div className="pointer-events-auto flex items-center gap-1.5 rounded-lg border border-slate-800 bg-slate-900/90 px-2.5 py-1.5 backdrop-blur">
          <Box className="h-3.5 w-3.5 text-sky-400" />
          <span className="text-xs font-medium text-slate-200">3D CAD Viewport</span>
          {manifest?.backend && (
            <span className="ml-1 rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] uppercase text-sky-300">
              {manifest.backend}
            </span>
          )}
        </div>

        <div className="pointer-events-auto flex items-center gap-1.5 rounded-lg border border-slate-800 bg-slate-900/90 p-1 backdrop-blur">
          <button
            type="button"
            onClick={() => setWireframe((w) => !w)}
            className={`inline-flex items-center gap-1 rounded px-2 py-1 text-xs ${
              wireframe
                ? 'bg-sky-600 text-white'
                : 'text-slate-300 hover:bg-slate-800 hover:text-white'
            }`}
          >
            <Layers className="h-3.5 w-3.5" />
            Wireframe
          </button>
          <button
            type="button"
            onClick={() => setShowGrid((g) => !g)}
            className={`inline-flex items-center gap-1 rounded px-2 py-1 text-xs ${
              showGrid
                ? 'bg-slate-700 text-white'
                : 'text-slate-400 hover:bg-slate-800 hover:text-white'
            }`}
          >
            <GridIcon className="h-3.5 w-3.5" />
            Grid
          </button>
          {stlArtifact && glbArtifact && (
            <button
              type="button"
              onClick={() => setPreferredFormat((f) => (f === 'stl' ? 'glb' : 'stl'))}
              className="rounded border border-slate-700 px-2 py-1 font-mono text-[11px] uppercase text-slate-300 hover:border-sky-500 hover:text-sky-300"
            >
              {activeModel?.kind ?? preferredFormat}
            </button>
          )}
        </div>
      </div>

      {/* Three.js R3F Canvas */}
      <div className="flex-1">
        <Canvas
          shadows
          camera={{
            position: [cameraDistance * 0.75, cameraDistance * 0.6, cameraDistance * 0.85],
            fov: 40,
            near: 0.1,
            far: 5000,
          }}
        >
          <color attach="background" args={['#070b14']} />
          <ambientLight intensity={0.65} />
          <hemisphereLight args={['#e0f2fe', '#1e293b', 0.6]} />
          <directionalLight position={[120, 180, 120]} intensity={1.25} castShadow />
          <directionalLight position={[-100, -80, -100]} intensity={0.45} />

          {showGrid && (
            <Grid
              args={[300, 300]}
              cellSize={10}
              cellThickness={0.5}
              cellColor="#1e293b"
              sectionSize={50}
              sectionThickness={1}
              sectionColor="#334155"
              fadeDistance={400}
              position={[0, -20, 0]}
            />
          )}

          <axesHelper args={[35]} />

          <Suspense fallback={null}>
            {activeModel?.kind === 'stl' && (
              <STLModel key={activeModel.url} url={activeModel.url} wireframe={wireframe} />
            )}
            {activeModel?.kind === 'glb' && (
              <GLBModel key={activeModel.url} url={activeModel.url} wireframe={wireframe} />
            )}
          </Suspense>

          <OrbitControls makeDefault enableDamping dampingFactor={0.08} />
          <GizmoHelper alignment="bottom-right" margin={[72, 72]}>
            <GizmoViewport axisColors={['#f43f5e', '#22c55e', '#38bdf8']} labelColor="#e2e8f0" />
          </GizmoHelper>
        </Canvas>
      </div>

      {/* Empty State Hint */}
      {!activeModel && (
        <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
          <div className="rounded-xl border border-slate-800/80 bg-slate-900/75 px-5 py-3 text-center backdrop-blur">
            <p className="text-xs font-medium text-slate-300">No 3D CAD mesh loaded yet</p>
            <p className="mt-1 text-[11px] text-slate-500">
              Run a prompt to build geometry in FreeCAD and stream STL/GLB here.
            </p>
          </div>
        </div>
      )}

      {/* Bottom-Left Bounding Box Dimension Readout Overlay */}
      <div className="pointer-events-none absolute bottom-3 left-3 z-10 rounded-lg border border-slate-800 bg-slate-900/90 px-3 py-2 font-mono text-[11px] text-slate-300 backdrop-blur">
        {bbox ? (
          <div className="space-y-0.5">
            <div className="text-[10px] uppercase tracking-wider text-slate-400">
              Bounding Box (mm)
            </div>
            <div className="flex gap-3 text-sky-300">
              <span>X: {bbox.size[0].toFixed(2)}</span>
              <span>Y: {bbox.size[1].toFixed(2)}</span>
              <span>Z: {bbox.size[2].toFixed(2)}</span>
            </div>
            {typeof manifest?.metrics?.volume_mm3 === 'number' && (
              <div className="text-[10px] text-slate-400">
                Vol: {(manifest.metrics.volume_mm3 as number).toFixed(1)} mm³
              </div>
            )}
          </div>
        ) : (
          <span className="text-slate-500">BBox: —</span>
        )}
      </div>
    </section>
  );
}
