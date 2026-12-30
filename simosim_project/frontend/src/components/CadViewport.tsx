import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Canvas, useFrame } from '@react-three/fiber';
import {
  OrbitControls,
  Grid,
  Center,
  GizmoHelper,
  GizmoViewcube,
  TransformControls,
} from '@react-three/drei';
import { STLLoader } from 'three/examples/jsm/loaders/STLLoader.js';
import * as THREE from 'three';
import type { OrbitControls as OrbitControlsImpl } from 'three-stdlib';
import type { BoundaryCondition, MeshPreviewData } from '../api/simosim';
import type { FieldResult, SphereConfig, WindTunnelConfig } from '../App';
import {
  buildDomainTransform,
  computeSliceStreamlines,
  createInteractiveSliceBuffers,
  sampleRainbowColor,
  SpatialFieldIndex,
  updateInteractiveSliceGeometry,
  type DomainTransform,
  type SlicePlaneTransform,
  type SphereMeters,
  type StreamlineColorMode,
  type StreamlineOptions,
  type StreamlineSeedMode,
} from '../utils/cfdFieldMath';

// Make Z the global up axis for Camera, OrbitControls, and GizmoViewcube
THREE.Object3D.DEFAULT_UP.set(0, 0, 1);

interface FaceManifestItem {
  face_id: number;
  area_mm2: number;
  center: [number, number, number];
  bbox: {
    min: [number, number, number];
    max: [number, number, number];
  };
}

interface CadViewportProps {
  caseId?: string;
  benchmark?: string;
  selectedFaceId: number | null;
  onSelectFace: (faceId: number | null) => void;
  boundaryConditions: BoundaryCondition[];
  showContour: boolean;
  contourMetricLabel: string;
  fieldResult?: FieldResult | null;
  velocityFieldResult?: FieldResult | null;
  meshPreview?: MeshPreviewData | null;
  tunnelConfig?: WindTunnelConfig;
  onChangeTunnelConfig?: (cfg: WindTunnelConfig) => void;
  sphereConfig?: SphereConfig;
  onChangeSphereConfig?: (cfg: SphereConfig) => void;
  onGenerateMesh?: () => void;
  isJobBusy?: boolean;
}

type CfdViewMode = 'slice' | 'solid' | 'points';
type GizmoMode = 'translate' | 'rotate' | 'scale';
type SlicePreset = 'y-mid' | 'z-mid' | 'x-mid';

interface MeshLayerVisibility {
  outerDomain: boolean;
  spherePatch: boolean;
  centerSliceMesh: boolean;
  allEdges: boolean;
}

const DEFAULT_CASE_ID = 'bef52fac-0929-4695-b331-493e2f6586a7';
const SCALE_MIN_K = 293.15;
const SCALE_DEFAULT_MAX_K = 400.0;

const DEFAULT_TUNNEL_CONFIG: WindTunnelConfig = {
  length_m: 0.10,
  width_m: 0.02,
  height_m: 0.02,
  nx: 30,
  ny: 10,
  nz: 10,
};

const DEFAULT_SPHERE_CONFIG: SphereConfig = {
  cx_m: 0.035,
  cy_m: 0.010,
  cz_m: 0.010,
  radius_m: 0.004,
  refinement_level_min: 1,
  refinement_level_max: 2,
  n_cells_between_levels: 2,
};

/**
 * Generate structured nx x ny x nz hex mesh grid lines on all 6 outer faces of a box.
 */
function buildStructuredMeshLines(
  lx: number,
  ly: number,
  lz: number,
  nx: number,
  ny: number,
  nz: number
): THREE.BufferGeometry {
  const hx = lx * 0.5;
  const hy = ly * 0.5;
  const hz = lz * 0.5;
  const pts: number[] = [];

  const pushSeg = (
    x1: number,
    y1: number,
    z1: number,
    x2: number,
    y2: number,
    z2: number
  ) => {
    pts.push(x1, y1, z1, x2, y2, z2);
  };

  for (let j = 0; j <= ny; j++) {
    const y = -hy + (j / ny) * ly;
    pushSeg(-hx, y, -hz, hx, y, -hz);
    pushSeg(-hx, y, hz, hx, y, hz);
  }
  for (let k = 0; k <= nz; k++) {
    const z = -hz + (k / nz) * lz;
    pushSeg(-hx, -hy, z, hx, -hy, z);
    pushSeg(-hx, hy, z, hx, hy, z);
  }

  for (let i = 0; i <= nx; i++) {
    const x = -hx + (i / nx) * lx;
    pushSeg(x, -hy, -hz, x, hy, -hz);
    pushSeg(x, -hy, hz, x, hy, hz);
  }
  for (let k = 0; k <= nz; k++) {
    const z = -hz + (k / nz) * lz;
    pushSeg(-hx, -hy, z, -hx, hy, z);
    pushSeg(hx, -hy, z, hx, hy, z);
  }

  for (let i = 0; i <= nx; i++) {
    const x = -hx + (i / nx) * lx;
    pushSeg(x, -hy, -hz, x, -hy, hz);
    pushSeg(x, hy, -hz, x, hy, hz);
  }
  for (let j = 0; j <= ny; j++) {
    const y = -hy + (j / ny) * ly;
    pushSeg(-hx, y, -hz, -hx, y, hz);
    pushSeg(hx, y, -hz, hx, y, hz);
  }

  const geom = new THREE.BufferGeometry();
  geom.setAttribute('position', new THREE.Float32BufferAttribute(pts, 3));
  return geom;
}

/**
 * Convert a flat [x1,y1,z1,x2,y2,z2,...] array in physical meters into a
 * single THREE.BufferGeometry in normalized viewport space for THREE.LineSegments.
 */
function buildLineGeometryFromMeters(
  flatMeters: number[],
  domain: DomainTransform
): THREE.BufferGeometry | null {
  if (!flatMeters || flatMeters.length < 6) return null;
  const out = new Float32Array(flatMeters.length);
  const { cx, cy, cz, scale } = domain;
  for (let i = 0; i < flatMeters.length; i += 3) {
    out[i] = (flatMeters[i] - cx) * scale;
    out[i + 1] = (flatMeters[i + 1] - cy) * scale;
    out[i + 2] = (flatMeters[i + 2] - cz) * scale;
  }
  const geom = new THREE.BufferGeometry();
  geom.setAttribute('position', new THREE.BufferAttribute(out, 3));
  return geom;
}

/**
 * Renders the parsed snappyHexMesh polyMesh wireframe layers using one
 * THREE.LineSegments draw call per enabled layer.
 */
const RefinedMeshOverlay: React.FC<{
  meshPreview: MeshPreviewData;
  domain: DomainTransform;
  layers: MeshLayerVisibility;
}> = ({ meshPreview, domain, layers }) => {
  const outerGeom = useMemo(
    () => buildLineGeometryFromMeters(meshPreview.outer_edges, domain),
    [meshPreview.outer_edges, domain]
  );

  const sphereGeom = useMemo(
    () => buildLineGeometryFromMeters(meshPreview.sphere_edges, domain),
    [meshPreview.sphere_edges, domain]
  );

  const centerSliceGeom = useMemo(() => {
    const sy = meshPreview.slice_edges_y || [];
    const sz = meshPreview.slice_edges_z || [];
    if (sy.length + sz.length < 6) return null;
    const combined = new Float32Array(sy.length + sz.length);
    const { cx, cy, cz, scale } = domain;
    let offset = 0;
    for (let i = 0; i < sy.length; i += 3) {
      combined[offset++] = (sy[i] - cx) * scale;
      combined[offset++] = (sy[i + 1] - cy) * scale;
      combined[offset++] = (sy[i + 2] - cz) * scale;
    }
    for (let i = 0; i < sz.length; i += 3) {
      combined[offset++] = (sz[i] - cx) * scale;
      combined[offset++] = (sz[i + 1] - cy) * scale;
      combined[offset++] = (sz[i + 2] - cz) * scale;
    }
    const geom = new THREE.BufferGeometry();
    geom.setAttribute('position', new THREE.BufferAttribute(combined, 3));
    return geom;
  }, [meshPreview.slice_edges_y, meshPreview.slice_edges_z, domain]);

  const allGeom = useMemo(
    () => buildLineGeometryFromMeters(meshPreview.all_edges, domain),
    [meshPreview.all_edges, domain]
  );

  useEffect(() => {
    return () => {
      outerGeom?.dispose();
      sphereGeom?.dispose();
      centerSliceGeom?.dispose();
      allGeom?.dispose();
    };
  }, [outerGeom, sphereGeom, centerSliceGeom, allGeom]);

  return (
    <group>
      {layers.allEdges && allGeom && (
        <lineSegments geometry={allGeom}>
          <lineBasicMaterial color="#94a3b8" transparent opacity={0.22} depthWrite={false} />
        </lineSegments>
      )}
      {layers.outerDomain && outerGeom && (
        <lineSegments geometry={outerGeom}>
          <lineBasicMaterial color="#64748b" transparent opacity={0.52} depthWrite={false} />
        </lineSegments>
      )}
      {layers.centerSliceMesh && centerSliceGeom && (
        <lineSegments geometry={centerSliceGeom}>
          <lineBasicMaterial color="#22d3ee" transparent opacity={0.82} />
        </lineSegments>
      )}
      {layers.spherePatch && sphereGeom && (
        <lineSegments geometry={sphereGeom}>
          <lineBasicMaterial color="#fbbf24" transparent opacity={0.96} />
        </lineSegments>
      )}
    </group>
  );
};

/**
 * Map every STL triangle to its exact CAD face_id from faces.json
 * by matching the triangle's centroid (in original mm coordinates) against each face's bbox.
 */
function buildTriToFaceIdFromManifest(
  geom: THREE.BufferGeometry,
  origScale: number,
  faces: FaceManifestItem[]
): Int32Array {
  const pos = geom.attributes.position;
  const triCount = pos.count / 3;
  const triToFaceId = new Int32Array(triCount);

  const tol = 0.08;
  const invScale = 1.0 / origScale;

  for (let t = 0; t < triCount; t++) {
    const i0 = t * 3;
    const cx = ((pos.getX(i0) + pos.getX(i0 + 1) + pos.getX(i0 + 2)) / 3) * invScale;
    const cy = ((pos.getY(i0) + pos.getY(i0 + 1) + pos.getY(i0 + 2)) / 3) * invScale;
    const cz = ((pos.getZ(i0) + pos.getZ(i0 + 1) + pos.getZ(i0 + 2)) / 3) * invScale;

    let bestId = 1;
    let bestDist = Infinity;

    for (let f = 0; f < faces.length; f++) {
      const face = faces[f];
      const [x0, y0, z0] = face.bbox.min;
      const [x1, y1, z1] = face.bbox.max;

      const inBox =
        cx >= x0 - tol && cx <= x1 + tol &&
        cy >= y0 - tol && cy <= y1 + tol &&
        cz >= z0 - tol && cz <= z1 + tol;

      if (inBox) {
        const dx = Math.max(0, x0 - cx, cx - x1);
        const dy = Math.max(0, y0 - cy, cy - y1);
        const dz = Math.max(0, z0 - cz, cz - z1);
        const dist = dx + dy + dz;
        if (dist < bestDist) {
          bestDist = dist;
          bestId = face.face_id;
        }
      }
    }

    triToFaceId[t] = bestId;
  }

  return triToFaceId;
}

const RealModel: React.FC<{
  url: string;
  caseId: string;
  showContour: boolean;
  selectedFaceId: number | null;
  bcFaceIds: Set<number>;
  fieldResult?: FieldResult | null;
  onSelectFace: (faceId: number | null) => void;
}> = ({ url, caseId, showContour, selectedFaceId, bcFaceIds, fieldResult, onSelectFace }) => {
  const [geometry, setGeometry] = useState<THREE.BufferGeometry | null>(null);
  const [origScale, setOrigScale] = useState<number>(1);
  const [facesManifest, setFacesManifest] = useState<FaceManifestItem[] | null>(null);
  const [triToFaceId, setTriToFaceId] = useState<Int32Array | null>(null);

  useEffect(() => {
    fetch(`http://localhost:8000/cases/${caseId}/faces`)
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (data && Array.isArray(data.faces)) {
          setFacesManifest(data.faces);
        }
      })
      .catch((err) => console.error('Failed to load faces.json:', err));
  }, [caseId]);

  useEffect(() => {
    const loader = new STLLoader();
    loader.load(
      url,
      (geom) => {
        geom.computeVertexNormals();
        geom.computeBoundingBox();

        const box = geom.boundingBox!;
        const size = new THREE.Vector3();
        box.getSize(size);
        const maxDim = Math.max(size.x, size.y, size.z) || 1;
        const scale = 3.0 / maxDim;
        geom.scale(scale, scale, scale);
        geom.computeBoundingBox();

        const pos = geom.attributes.position;
        const colors = new Float32Array(pos.count * 3);
        geom.setAttribute('color', new THREE.BufferAttribute(colors, 3));

        setOrigScale(scale);
        setGeometry(geom);
      },
      undefined,
      (err) => console.error('Failed to load STL:', err)
    );
  }, [url]);

  useEffect(() => {
    if (!geometry || !facesManifest) return;
    setTriToFaceId(buildTriToFaceIdFromManifest(geometry, origScale, facesManifest));
  }, [geometry, origScale, facesManifest]);

  useEffect(() => {
    if (!geometry || !triToFaceId) return;

    const pos = geometry.attributes.position;
    const colorAttr = geometry.attributes.color as THREE.BufferAttribute;
    const colors = colorAttr.array as Float32Array;
    const triCount = triToFaceId.length;

    const hasField = Boolean(
      showContour &&
      fieldResult &&
      fieldResult.positions &&
      fieldResult.values &&
      fieldResult.positions.length === fieldResult.values.length &&
      fieldResult.values.length > 0
    );

    const baseColor = new THREE.Color('#64748b');
    const selectedColor = new THREE.Color('#22d3ee');
    const bcColor = new THREE.Color('#3b82f6');
    const tmpColor = new THREE.Color();

    if (hasField) {
      const nPos = fieldResult!.positions;
      const nVal = fieldResult!.values;

      const fMin = SCALE_MIN_K;
      const fMax = Math.max(SCALE_DEFAULT_MAX_K, fieldResult!.max);
      const fSpan = fMax - fMin || 1;

      let fx0 = Infinity, fy0 = Infinity, fz0 = Infinity;
      let fx1 = -Infinity, fy1 = -Infinity, fz1 = -Infinity;
      for (let i = 0; i < nPos.length; i++) {
        const [px, py, pz] = nPos[i];
        if (px < fx0) fx0 = px; if (px > fx1) fx1 = px;
        if (py < fy0) fy0 = py; if (py > fy1) fy1 = py;
        if (pz < fz0) fz0 = pz; if (pz > fz1) fz1 = pz;
      }

      const fcx = (fx0 + fx1) * 0.5;
      const fcy = (fy0 + fy1) * 0.5;
      const fcz = (fz0 + fz1) * 0.5;
      const fMaxDim = Math.max(fx1 - fx0, fy1 - fy0, fz1 - fz0) || 1;
      const fScale = 3.0 / fMaxDim;

      const sCenter = new THREE.Vector3();
      geometry.boundingBox!.getCenter(sCenter);

      const scaledNodes = new Float32Array(nPos.length * 3);
      for (let i = 0; i < nPos.length; i++) {
        scaledNodes[i * 3] = (nPos[i][0] - fcx) * fScale + sCenter.x;
        scaledNodes[i * 3 + 1] = (nPos[i][1] - fcy) * fScale + sCenter.y;
        scaledNodes[i * 3 + 2] = (nPos[i][2] - fcz) * fScale + sCenter.z;
      }

      for (let t = 0; t < triCount; t++) {
        const fId = triToFaceId[t];
        const i0 = t * 3;
        if (fId === selectedFaceId) {
          for (let k = 0; k < 3; k++) {
            const vi = i0 + k;
            colors[vi * 3] = selectedColor.r;
            colors[vi * 3 + 1] = selectedColor.g;
            colors[vi * 3 + 2] = selectedColor.b;
          }
          continue;
        }
        for (let k = 0; k < 3; k++) {
          const vi = i0 + k;
          const vx = pos.getX(vi), vy = pos.getY(vi), vz = pos.getZ(vi);
          let bestIdx = 0;
          let bestD2 = Infinity;
          for (let i = 0; i < nPos.length; i++) {
            const dx = vx - scaledNodes[i * 3];
            const dy = vy - scaledNodes[i * 3 + 1];
            const dz = vz - scaledNodes[i * 3 + 2];
            const d2 = dx * dx + dy * dy + dz * dz;
            if (d2 < bestD2) {
              bestD2 = d2;
              bestIdx = i;
            }
          }
          sampleRainbowColor(nVal[bestIdx], fMin, fSpan, tmpColor);
          colors[vi * 3] = tmpColor.r;
          colors[vi * 3 + 1] = tmpColor.g;
          colors[vi * 3 + 2] = tmpColor.b;
        }
      }
      colorAttr.needsUpdate = true;
      return;
    }

    for (let t = 0; t < triCount; t++) {
      const fId = triToFaceId[t];
      const i0 = t * 3;
      const c =
        fId === selectedFaceId
          ? selectedColor
          : bcFaceIds.has(fId)
          ? bcColor
          : baseColor;
      for (let k = 0; k < 3; k++) {
        const vi = i0 + k;
        colors[vi * 3] = c.r;
        colors[vi * 3 + 1] = c.g;
        colors[vi * 3 + 2] = c.b;
      }
    }
    colorAttr.needsUpdate = true;
  }, [geometry, triToFaceId, selectedFaceId, bcFaceIds, showContour, fieldResult]);

  if (!geometry) return null;

  return (
    <Center>
      <mesh
        geometry={geometry}
        onClick={(e) => {
          e.stopPropagation();
          if (e.faceIndex !== undefined && e.faceIndex !== null && triToFaceId) {
            onSelectFace(triToFaceId[e.faceIndex]);
          }
        }}
      >
        <meshStandardMaterial vertexColors roughness={0.35} metalness={0.25} />
      </mesh>
    </Center>
  );
};

/**
 * Dynamic 6-face tunnel shell scaled to match domain transform.
 * Face IDs match OpenFOAM blockMeshDict face definitions:
 * 1: -X (x=0), 2: +X (x=Lx), 3: -Y (y=0), 4: +Y (y=Ly), 5: -Z (z=0), 6: +Z (z=Lz)
 */
const EmptyWindTunnelShell: React.FC<{
  selectedFaceId: number | null;
  boundaryConditions: BoundaryCondition[];
  onSelectFace: (faceId: number | null) => void;
  tunnelStyle: 'wireframe' | 'solid';
  tunnelOpacity: number;
  tunnelConfig: WindTunnelConfig;
  domain: DomainTransform;
  sphereConfig?: SphereConfig | null;
  meshPreview?: MeshPreviewData | null;
  meshLayers: MeshLayerVisibility;
  showMesh: boolean;
}> = ({
  selectedFaceId,
  boundaryConditions,
  onSelectFace,
  tunnelStyle,
  tunnelOpacity,
  tunnelConfig,
  domain,
  sphereConfig,
  meshPreview,
  meshLayers,
  showMesh,
}) => {
  const { faces, edgesGeom, meshLinesGeom, sphereRender } = useMemo(() => {
    const sx = domain.lx * domain.scale;
    const sy = domain.ly * domain.scale;
    const sz = domain.lz * domain.scale;

    const dynamicFaces: {
      id: number;
      label: string;
      pos: [number, number, number];
      rot: [number, number, number];
      size: [number, number];
    }[] = [
      { id: 1, label: '-X', pos: [-sx / 2, 0, 0], rot: [0, -Math.PI / 2, 0], size: [sz, sy] },
      { id: 2, label: '+X', pos: [sx / 2, 0, 0], rot: [0, Math.PI / 2, 0], size: [sz, sy] },
      { id: 3, label: '-Y', pos: [0, -sy / 2, 0], rot: [Math.PI / 2, 0, 0], size: [sx, sz] },
      { id: 4, label: '+Y', pos: [0, sy / 2, 0], rot: [-Math.PI / 2, 0, 0], size: [sx, sz] },
      { id: 5, label: '-Z', pos: [0, 0, -sz / 2], rot: [Math.PI, 0, 0], size: [sx, sy] },
      { id: 6, label: '+Z', pos: [0, 0, sz / 2], rot: [0, 0, 0], size: [sx, sy] },
    ];

    const sphereVis = sphereConfig
      ? {
          pos: [
            (sphereConfig.cx_m - domain.cx) * domain.scale,
            (sphereConfig.cy_m - domain.cy) * domain.scale,
            (sphereConfig.cz_m - domain.cz) * domain.scale,
          ] as [number, number, number],
          radius: Math.max(0.005, sphereConfig.radius_m * domain.scale),
        }
      : null;

    return {
      faces: dynamicFaces,
      edgesGeom: new THREE.EdgesGeometry(new THREE.BoxGeometry(sx, sy, sz)),
      meshLinesGeom: buildStructuredMeshLines(
        sx,
        sy,
        sz,
        Math.max(1, tunnelConfig.nx),
        Math.max(1, tunnelConfig.ny),
        Math.max(1, tunnelConfig.nz)
      ),
      sphereRender: sphereVis,
    };
  }, [domain, tunnelConfig.nx, tunnelConfig.ny, tunnelConfig.nz, sphereConfig]);

  useEffect(() => {
    return () => {
      edgesGeom.dispose();
      meshLinesGeom.dispose();
    };
  }, [edgesGeom, meshLinesGeom]);

  const bcByFace = useMemo(() => {
    const map = new Map<number, BoundaryCondition>();
    for (const bc of boundaryConditions) map.set(bc.face_id, bc);
    return map;
  }, [boundaryConditions]);

  const useRefinedMesh = Boolean(showMesh && meshPreview);

  return (
    <group>
      <lineSegments geometry={edgesGeom}>
        <lineBasicMaterial color="#38bdf8" transparent opacity={0.85} />
      </lineSegments>

      {useRefinedMesh && meshPreview ? (
        <RefinedMeshOverlay meshPreview={meshPreview} domain={domain} layers={meshLayers} />
      ) : (
        showMesh && (
          <lineSegments geometry={meshLinesGeom}>
            <lineBasicMaterial color="#94a3b8" transparent opacity={0.35} />
          </lineSegments>
        )
      )}

      {sphereRender && (
        <mesh position={sphereRender.pos}>
          {/* Slightly inset when sphere wireframe patch is active to avoid z-fighting */}
          <sphereGeometry
            args={[
              useRefinedMesh && meshLayers.spherePatch
                ? sphereRender.radius * 0.985
                : sphereRender.radius,
              32,
              32,
            ]}
          />
          <meshStandardMaterial
            color="#64748b"
            roughness={0.4}
            metalness={0.35}
            transparent={useRefinedMesh && meshLayers.spherePatch}
            opacity={useRefinedMesh && meshLayers.spherePatch ? 0.55 : 1.0}
          />
        </mesh>
      )}

      {faces.map((face) => {
        const isSelected = selectedFaceId === face.id;
        const bc = bcByFace.get(face.id);

        let color = '#1e293b';
        let opacity = tunnelStyle === 'wireframe' ? 0.0 : tunnelOpacity;

        if (isSelected) {
          color = '#22d3ee';
          opacity = Math.max(0.55, tunnelOpacity);
        } else if (bc?.type === 'inlet_velocity') {
          color = '#22c55e';
          opacity = Math.max(0.45, tunnelOpacity);
        } else if (bc?.type === 'outlet_pressure') {
          color = '#f97316';
          opacity = Math.max(0.45, tunnelOpacity);
        } else if (bc) {
          color = '#3b82f6';
          opacity = Math.max(0.35, tunnelOpacity);
        }

        return (
          <mesh
            key={face.id}
            position={face.pos}
            rotation={face.rot}
            onClick={(e) => {
              e.stopPropagation();
              onSelectFace(face.id);
            }}
          >
            <planeGeometry args={face.size} />
            <meshStandardMaterial
              color={color}
              transparent
              opacity={opacity}
              side={THREE.DoubleSide}
              depthWrite={false}
            />
          </mesh>
        );
      })}
    </group>
  );
};

/**
 * Uniformly samples velocity direction arrows on a 3D grid inside the tunnel bounding box,
 * skipping points inside the sphere obstacle.
 */
const VelocityArrows: React.FC<{
  scaledNodes: Float32Array;
  vectors: [number, number, number][];
  lx: number;
  ly: number;
  lz: number;
  sphereObstacle?: { center: [number, number, number]; radius: number } | null;
}> = ({ scaledNodes, vectors, lx, ly, lz, sphereObstacle }) => {
  const arrows = useMemo(() => {
    const n = vectors.length;
    if (!n || scaledNodes.length !== n * 3) return [];

    const nx = 8;
    const ny = 3;
    const nz = 3;
    const list: { origin: THREE.Vector3; dir: THREE.Vector3; length: number }[] = [];

    for (let ix = 0; ix < nx; ix++) {
      const tx = ((ix + 0.5) / nx - 0.5) * lx * 0.9;
      for (let iy = 0; iy < ny; iy++) {
        const ty = ((iy + 0.5) / ny - 0.5) * ly * 0.78;
        for (let iz = 0; iz < nz; iz++) {
          const tz = ((iz + 0.5) / nz - 0.5) * lz * 0.78;

          if (sphereObstacle) {
            const sdx = tx - sphereObstacle.center[0];
            const sdy = ty - sphereObstacle.center[1];
            const sdz = tz - sphereObstacle.center[2];
            if (Math.hypot(sdx, sdy, sdz) < sphereObstacle.radius * 1.15) {
              continue;
            }
          }

          let bestIdx = 0;
          let bestD2 = Infinity;
          for (let i = 0; i < n; i++) {
            const dx = tx - scaledNodes[i * 3];
            const dy = ty - scaledNodes[i * 3 + 1];
            const dz = tz - scaledNodes[i * 3 + 2];
            const d2 = dx * dx + dy * dy + dz * dz;
            if (d2 < bestD2) {
              bestD2 = d2;
              bestIdx = i;
            }
          }

          const [vx, vy, vz] = vectors[bestIdx];
          const mag = Math.hypot(vx, vy, vz);
          if (mag < 1e-6) continue;

          list.push({
            origin: new THREE.Vector3(tx, ty, tz),
            dir: new THREE.Vector3(vx / mag, vy / mag, vz / mag),
            length: 0.24,
          });
        }
      }
    }
    return list;
  }, [scaledNodes, vectors, lx, ly, lz, sphereObstacle]);

  return (
    <group>
      {arrows.map((a, idx) => (
        <arrowHelper key={idx} args={[a.dir, a.origin, a.length, 0xffffff, 0.08, 0.045]} />
      ))}
    </group>
  );
};

/**
 * Helper: compute default preset transform for the interactive slice plane.
 */
function buildPresetSliceTransform(
  preset: SlicePreset,
  domain: DomainTransform,
  sphere: SphereMeters | null
): SlicePlaneTransform {
  const lxVp = domain.lx * domain.scale;
  const lyVp = domain.ly * domain.scale;
  const lzVp = domain.lz * domain.scale;

  const q = new THREE.Quaternion();
  if (preset === 'y-mid') {
    const yVp = sphere ? (sphere.cy - domain.cy) * domain.scale : 0;
    q.setFromEuler(new THREE.Euler(Math.PI / 2, 0, 0));
    return {
      centerVp: [0, yVp, 0],
      quaternion: [q.x, q.y, q.z, q.w],
      widthVp: lxVp,
      heightVp: lzVp,
    };
  }
  if (preset === 'z-mid') {
    const zVp = sphere ? (sphere.cz - domain.cz) * domain.scale : 0;
    q.setFromEuler(new THREE.Euler(0, 0, 0));
    return {
      centerVp: [0, 0, zVp],
      quaternion: [q.x, q.y, q.z, q.w],
      widthVp: lxVp,
      heightVp: lyVp,
    };
  }
  // x-mid
  const xVp = sphere ? (sphere.cx - domain.cx) * domain.scale : 0;
  q.setFromEuler(new THREE.Euler(0, Math.PI / 2, 0));
  return {
    centerVp: [xVp, 0, 0],
    quaternion: [q.x, q.y, q.z, q.w],
    widthVp: lzVp,
    heightVp: lyVp,
  };
}

/**
 * Single interactive 3D slice plane with Translate/Rotate/Scale gizmo,
 * real-time IDW resampling (throttled via requestAnimationFrame),
 * sphere cutout masking, and RK4 in-plane streamlines.
 */
const InteractiveSlicePlane: React.FC<{
  activeSpatialIndex: SpatialFieldIndex;
  velocitySpatialIndex: SpatialFieldIndex | null;
  domain: DomainTransform;
  sphere: SphereMeters | null;
  fMin: number;
  fMax: number;
  vMin: number;
  vMax: number;
  gizmoMode: GizmoMode;
  showGizmo: boolean;
  sliceResolution: number;
  sliceOpacity: number;
  resetSignal: { preset: SlicePreset; nonce: number };
  streamlineOptions: StreamlineOptions;
  onGizmoDragChange: (dragging: boolean) => void;
}> = ({
  activeSpatialIndex,
  velocitySpatialIndex,
  domain,
  sphere,
  fMin,
  fMax,
  vMin,
  vMax,
  gizmoMode,
  showGizmo,
  sliceResolution,
  sliceOpacity,
  resetSignal,
  streamlineOptions,
  onGizmoDragChange,
}) => {
  const [groupObj, setGroupObj] = useState<THREE.Group | null>(null);
  const groupRef = useRef<THREE.Group | null>(null);
  const rafRef = useRef<number | null>(null);
  const lastMatrixRef = useRef<Float32Array>(new Float32Array(16));
  const hasSampledMatrixRef = useRef<boolean>(false);

  // Reusable scratch objects for zero-allocation world-space matrix decomposition
  const worldPosRef = useRef(new THREE.Vector3());
  const worldQuatRef = useRef(new THREE.Quaternion());
  const worldScaleRef = useRef(new THREE.Vector3());

  const setGroupNode = useCallback((node: THREE.Group | null) => {
    groupRef.current = node;
    setGroupObj(node);
  }, []);

  const initialPreset = useMemo(
    () => buildPresetSliceTransform(resetSignal.preset, domain, sphere),
    // Only used for initial ref creation; resets handled explicitly in effect below
    // eslint-disable-next-line react-hooks/exhaustive-deps
    []
  );
  const planeTransformRef = useRef<SlicePlaneTransform>(initialPreset);

  const sliceBuffers = useMemo(
    () => createInteractiveSliceBuffers(sliceResolution),
    [sliceResolution]
  );

  const borderGeom = useMemo(
    () => new THREE.EdgesGeometry(new THREE.PlaneGeometry(1, 1)),
    []
  );

  const streamlineGeom = useMemo(() => {
    const geom = new THREE.BufferGeometry();
    geom.setAttribute('position', new THREE.Float32BufferAttribute([], 3));
    geom.setAttribute('color', new THREE.Float32BufferAttribute([], 3));
    geom.setDrawRange(0, 0);
    return geom;
  }, []);

  useEffect(() => {
    return () => {
      sliceBuffers.geometry.dispose();
    };
  }, [sliceBuffers]);

  useEffect(() => {
    return () => {
      borderGeom.dispose();
      streamlineGeom.dispose();
    };
  }, [borderGeom, streamlineGeom]);

  const updateStreamlineGeometry = useCallback(
    (positions: Float32Array, colors: Float32Array) => {
      const vertexCount = positions.length / 3;
      const existingPos = streamlineGeom.getAttribute('position') as THREE.BufferAttribute | undefined;
      const existingCol = streamlineGeom.getAttribute('color') as THREE.BufferAttribute | undefined;

      if (
        existingPos &&
        existingCol &&
        existingPos.array.length >= positions.length &&
        existingCol.array.length >= colors.length &&
        positions.length > 0
      ) {
        (existingPos.array as Float32Array).set(positions);
        (existingCol.array as Float32Array).set(colors);
        existingPos.needsUpdate = true;
        existingCol.needsUpdate = true;
      } else {
        const nextPos = new THREE.BufferAttribute(positions, 3);
        const nextCol = new THREE.BufferAttribute(colors, 3);
        nextPos.needsUpdate = true;
        nextCol.needsUpdate = true;
        streamlineGeom.setAttribute('position', nextPos);
        streamlineGeom.setAttribute('color', nextCol);
      }

      streamlineGeom.setDrawRange(0, vertexCount);
      if (vertexCount > 0) {
        streamlineGeom.computeBoundingSphere();
      }
    },
    [streamlineGeom]
  );

  /**
   * Read the slice plane's exact world-space center, quaternion, and half-extents
   * directly from the transformed Object3D's matrixWorld.
   */
  const syncPlaneTransformFromObject = useCallback((): boolean => {
    const grp = groupRef.current;
    if (!grp) return false;

    // Keep local plane scale positive in X/Y and flat (1) in local Z
    const clampedX = Math.max(0.15, Math.abs(grp.scale.x));
    const clampedY = Math.max(0.15, Math.abs(grp.scale.y));
    if (grp.scale.x !== clampedX || grp.scale.y !== clampedY || grp.scale.z !== 1) {
      grp.scale.set(clampedX, clampedY, 1);
    }

    grp.updateMatrixWorld(true);
    grp.matrixWorld.decompose(worldPosRef.current, worldQuatRef.current, worldScaleRef.current);

    const wp = worldPosRef.current;
    const wq = worldQuatRef.current.normalize();
    const ws = worldScaleRef.current;

    planeTransformRef.current = {
      centerVp: [wp.x, wp.y, wp.z],
      quaternion: [wq.x, wq.y, wq.z, wq.w],
      widthVp: Math.max(0.02, Math.abs(ws.x)),
      heightVp: Math.max(0.02, Math.abs(ws.y)),
    };

    lastMatrixRef.current.set(grp.matrixWorld.elements);
    hasSampledMatrixRef.current = true;
    return true;
  }, []);

  const recomputeNow = useCallback(() => {
    const currentPlane = planeTransformRef.current;

    updateInteractiveSliceGeometry(
      sliceBuffers,
      activeSpatialIndex,
      domain,
      currentPlane,
      sphere,
      fMin,
      fMax
    );

    if (streamlineOptions.enabled && velocitySpatialIndex && velocitySpatialIndex.vectors) {
      const { positions, colors } = computeSliceStreamlines(
        velocitySpatialIndex,
        domain,
        currentPlane,
        sphere,
        streamlineOptions,
        vMin,
        vMax
      );
      updateStreamlineGeometry(positions, colors);
    } else {
      updateStreamlineGeometry(new Float32Array(0), new Float32Array(0));
    }
  }, [
    sliceBuffers,
    activeSpatialIndex,
    velocitySpatialIndex,
    domain,
    sphere,
    fMin,
    fMax,
    vMin,
    vMax,
    streamlineOptions,
    updateStreamlineGeometry,
  ]);

  const syncAndRecomputeNow = useCallback(() => {
    syncPlaneTransformFromObject();
    recomputeNow();
  }, [syncPlaneTransformFromObject, recomputeNow]);

  // Apply preset transforms on mount, domain change, or explicit Reset button click
  useEffect(() => {
    const presetTf = buildPresetSliceTransform(resetSignal.preset, domain, sphere);
    planeTransformRef.current = presetTf;

    const grp = groupRef.current;
    if (grp) {
      grp.position.set(presetTf.centerVp[0], presetTf.centerVp[1], presetTf.centerVp[2]);
      grp.quaternion.set(
        presetTf.quaternion[0],
        presetTf.quaternion[1],
        presetTf.quaternion[2],
        presetTf.quaternion[3]
      );
      grp.scale.set(presetTf.widthVp, presetTf.heightVp, 1);
      syncPlaneTransformFromObject();
    }

    recomputeNow();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [groupObj, resetSignal.preset, resetSignal.nonce, domain.lx, domain.ly, domain.lz]);

  // Recompute whenever field, resolution, sphere, or streamline parameters change
  useEffect(() => {
    syncPlaneTransformFromObject();
    recomputeNow();
  }, [syncPlaneTransformFromObject, recomputeNow]);

  // Cleanup any pending animation frame on unmount (and reset ref so StrictMode remounts never stall)
  useEffect(() => {
    return () => {
      if (rafRef.current !== null) {
        cancelAnimationFrame(rafRef.current);
        rafRef.current = null;
      }
    };
  }, []);

  const scheduleResample = useCallback(() => {
    if (rafRef.current !== null) return;
    rafRef.current = requestAnimationFrame(() => {
      rafRef.current = null;
      syncAndRecomputeNow();
    });
  }, [syncAndRecomputeNow]);

  // Per-frame world-matrix guard guarantees live slice + streamline resampling even if
  // TransformControls mutates the Object3D without emitting an event
  useFrame(() => {
    const grp = groupRef.current;
    if (!grp) return;
    grp.updateMatrixWorld(true);
    const curr = grp.matrixWorld.elements;
    const prev = lastMatrixRef.current;

    let changed = !hasSampledMatrixRef.current;
    if (!changed) {
      for (let i = 0; i < 16; i++) {
        if (Math.abs(curr[i] - prev[i]) > 1e-6) {
          changed = true;
          break;
        }
      }
    }

    if (changed) {
      syncAndRecomputeNow();
    }
  });

  return (
    <>
      <group ref={setGroupNode}>
        <mesh geometry={sliceBuffers.geometry} frustumCulled={false} renderOrder={1}>
          <meshBasicMaterial
            vertexColors
            transparent
            opacity={sliceOpacity}
            side={THREE.DoubleSide}
            depthWrite={sliceOpacity >= 0.99}
          />
        </mesh>
        <lineSegments geometry={borderGeom} frustumCulled={false}>
          <lineBasicMaterial color="#38bdf8" transparent opacity={0.65} />
        </lineSegments>
      </group>

      {groupObj && (
        <TransformControls
          object={groupObj}
          mode={gizmoMode}
          space="local"
          size={0.75}
          enabled={showGizmo}
          showX={showGizmo}
          showY={showGizmo}
          showZ={showGizmo && gizmoMode !== 'scale'}
          onObjectChange={scheduleResample}
          onChange={scheduleResample}
          onMouseDown={() => onGizmoDragChange(true)}
          onMouseUp={() => {
            onGizmoDragChange(false);
            scheduleResample();
          }}
        />
      )}

      {streamlineOptions.enabled && (
        <lineSegments geometry={streamlineGeom} frustumCulled={false} renderOrder={2}>
          <lineBasicMaterial vertexColors />
        </lineSegments>
      )}
    </>
  );
};

const CfdFieldViewer: React.FC<{
  fieldResult: FieldResult;
  velocityFieldResult?: FieldResult | null;
  mode: CfdViewMode;
  tunnelStyle: 'wireframe' | 'solid';
  tunnelOpacity: number;
  showArrows: boolean;
  showMesh: boolean;
  tunnelConfig: WindTunnelConfig;
  domain: DomainTransform;
  sphereConfig?: SphereConfig | null;
  meshPreview?: MeshPreviewData | null;
  meshLayers: MeshLayerVisibility;
  gizmoMode: GizmoMode;
  showGizmo: boolean;
  sliceResolution: number;
  sliceOpacity: number;
  resetSignal: { preset: SlicePreset; nonce: number };
  streamlineOptions: StreamlineOptions;
  onGizmoDragChange: (dragging: boolean) => void;
}> = ({
  fieldResult,
  velocityFieldResult,
  mode,
  tunnelStyle,
  tunnelOpacity,
  showArrows,
  showMesh,
  tunnelConfig,
  domain,
  sphereConfig,
  meshPreview,
  meshLayers,
  gizmoMode,
  showGizmo,
  sliceResolution,
  sliceOpacity,
  resetSignal,
  streamlineOptions,
  onGizmoDragChange,
}) => {
  const activeSpatialIndex = useMemo(
    () => new SpatialFieldIndex(fieldResult.positions, fieldResult.values, fieldResult.vectors),
    [fieldResult]
  );

  const velocitySpatialIndex = useMemo(() => {
    const src = velocityFieldResult && velocityFieldResult.vectors ? velocityFieldResult : fieldResult;
    if (!src.vectors) return null;
    if (src === fieldResult) return activeSpatialIndex;
    return new SpatialFieldIndex(src.positions, src.values, src.vectors);
  }, [velocityFieldResult, fieldResult, activeSpatialIndex]);

  const base = useMemo(() => {
    const n = fieldResult.positions.length;
    const fMin = fieldResult.min;
    const fMax = fieldResult.max;
    const fSpan = fMax - fMin || 1;

    const lx = domain.lx * domain.scale;
    const ly = domain.ly * domain.scale;
    const lz = domain.lz * domain.scale;

    const scaledNodes = new Float32Array(n * 3);
    const pointColors = new Float32Array(n * 3);
    const tmp = new THREE.Color();

    for (let i = 0; i < n; i++) {
      const pxM = fieldResult.positions[i][0] * 0.001;
      const pyM = fieldResult.positions[i][1] * 0.001;
      const pzM = fieldResult.positions[i][2] * 0.001;

      scaledNodes[i * 3] = (pxM - domain.cx) * domain.scale;
      scaledNodes[i * 3 + 1] = (pyM - domain.cy) * domain.scale;
      scaledNodes[i * 3 + 2] = (pzM - domain.cz) * domain.scale;

      sampleRainbowColor(fieldResult.values[i], fMin, fSpan, tmp);
      pointColors[i * 3] = tmp.r;
      pointColors[i * 3 + 1] = tmp.g;
      pointColors[i * 3 + 2] = tmp.b;
    }

    const pointsGeom = new THREE.BufferGeometry();
    pointsGeom.setAttribute('position', new THREE.BufferAttribute(scaledNodes, 3));
    pointsGeom.setAttribute('color', new THREE.BufferAttribute(pointColors, 3));

    const boxGeom = new THREE.BoxGeometry(lx, ly, lz, 28, 10, 10);
    const bPos = boxGeom.attributes.position;
    const bCol = new Float32Array(bPos.count * 3);
    const invScale = 1.0 / domain.scale;
    const sample = { valid: false, value: 0, vx: 0, vy: 0, vz: 0 };

    for (let v = 0; v < bPos.count; v++) {
      const pxM = bPos.getX(v) * invScale + domain.cx;
      const pyM = bPos.getY(v) * invScale + domain.cy;
      const pzM = bPos.getZ(v) * invScale + domain.cz;
      const val = activeSpatialIndex.sampleIDW(pxM, pyM, pzM, sample) ? sample.value : fMin;
      sampleRainbowColor(val, fMin, fSpan, tmp);
      bCol[v * 3] = tmp.r;
      bCol[v * 3 + 1] = tmp.g;
      bCol[v * 3 + 2] = tmp.b;
    }
    boxGeom.setAttribute('color', new THREE.BufferAttribute(bCol, 3));

    const edgesGeom = new THREE.EdgesGeometry(new THREE.BoxGeometry(lx, ly, lz));

    return { lx, ly, lz, fMin, fMax, fSpan, scaledNodes, pointsGeom, boxGeom, edgesGeom };
  }, [fieldResult, domain, activeSpatialIndex]);

  useEffect(() => {
    return () => {
      base.pointsGeom.dispose();
      base.boxGeom.dispose();
      base.edgesGeom.dispose();
    };
  }, [base]);

  const sphereMeters: SphereMeters | null = useMemo(() => {
    if (!sphereConfig) return null;
    return {
      cx: sphereConfig.cx_m,
      cy: sphereConfig.cy_m,
      cz: sphereConfig.cz_m,
      radius: sphereConfig.radius_m,
    };
  }, [sphereConfig]);

  const sphereObstacle = useMemo(() => {
    if (!sphereMeters) return null;
    return {
      center: [
        (sphereMeters.cx - domain.cx) * domain.scale,
        (sphereMeters.cy - domain.cy) * domain.scale,
        (sphereMeters.cz - domain.cz) * domain.scale,
      ] as [number, number, number],
      radius: Math.max(0.005, sphereMeters.radius * domain.scale),
    };
  }, [sphereMeters, domain]);

  const structuredMeshLinesGeom = useMemo(
    () =>
      buildStructuredMeshLines(
        base.lx,
        base.ly,
        base.lz,
        Math.max(1, tunnelConfig.nx),
        Math.max(1, tunnelConfig.ny),
        Math.max(1, tunnelConfig.nz)
      ),
    [base.lx, base.ly, base.lz, tunnelConfig.nx, tunnelConfig.ny, tunnelConfig.nz]
  );

  useEffect(() => {
    return () => {
      structuredMeshLinesGeom.dispose();
    };
  }, [structuredMeshLinesGeom]);

  const arrowSource =
    velocityFieldResult && velocityFieldResult.vectors ? velocityFieldResult : fieldResult;

  const vMin = arrowSource.min;
  const vMax = arrowSource.max;
  const useRefinedMesh = Boolean(showMesh && meshPreview);

  return (
    <group>
      <lineSegments geometry={base.edgesGeom}>
        <lineBasicMaterial color="#475569" transparent opacity={0.75} />
      </lineSegments>

      {useRefinedMesh && meshPreview ? (
        <RefinedMeshOverlay meshPreview={meshPreview} domain={domain} layers={meshLayers} />
      ) : (
        showMesh && (
          <lineSegments geometry={structuredMeshLinesGeom}>
            <lineBasicMaterial color="#cbd5e1" transparent opacity={0.28} />
          </lineSegments>
        )
      )}

      {tunnelStyle === 'solid' && mode !== 'solid' && (
        <mesh>
          <boxGeometry args={[base.lx, base.ly, base.lz]} />
          <meshStandardMaterial
            color="#1e293b"
            transparent
            opacity={Math.min(tunnelOpacity, 0.45)}
            depthWrite={false}
          />
        </mesh>
      )}

      {mode === 'points' && (
        <points geometry={base.pointsGeom}>
          <pointsMaterial size={0.055} vertexColors sizeAttenuation />
        </points>
      )}

      {mode === 'solid' && (
        <mesh geometry={base.boxGeom}>
          <meshStandardMaterial
            vertexColors
            transparent={tunnelOpacity < 1}
            opacity={tunnelOpacity}
            roughness={0.45}
            metalness={0.1}
          />
        </mesh>
      )}

      {mode === 'slice' && (
        <InteractiveSlicePlane
          activeSpatialIndex={activeSpatialIndex}
          velocitySpatialIndex={velocitySpatialIndex}
          domain={domain}
          sphere={sphereMeters}
          fMin={base.fMin}
          fMax={base.fMax}
          vMin={vMin}
          vMax={vMax}
          gizmoMode={gizmoMode}
          showGizmo={showGizmo}
          sliceResolution={sliceResolution}
          sliceOpacity={sliceOpacity}
          resetSignal={resetSignal}
          streamlineOptions={streamlineOptions}
          onGizmoDragChange={onGizmoDragChange}
        />
      )}

      {sphereObstacle && (
        <mesh position={sphereObstacle.center}>
          <sphereGeometry
            args={[
              useRefinedMesh && meshLayers.spherePatch
                ? sphereObstacle.radius * 0.985
                : sphereObstacle.radius,
              32,
              32,
            ]}
          />
          <meshStandardMaterial color="#cbd5e1" roughness={0.35} metalness={0.35} />
        </mesh>
      )}

      {showArrows && arrowSource.vectors && (
        <VelocityArrows
          scaledNodes={base.scaledNodes}
          vectors={arrowSource.vectors}
          lx={base.lx}
          ly={base.ly}
          lz={base.lz}
          sphereObstacle={sphereObstacle}
        />
      )}
    </group>
  );
};

export const CadViewport: React.FC<CadViewportProps> = ({
  caseId = DEFAULT_CASE_ID,
  benchmark,
  selectedFaceId,
  onSelectFace,
  boundaryConditions,
  showContour,
  contourMetricLabel,
  fieldResult,
  velocityFieldResult,
  meshPreview,
  tunnelConfig = DEFAULT_TUNNEL_CONFIG,
  onChangeTunnelConfig,
  sphereConfig = DEFAULT_SPHERE_CONFIG,
  onChangeSphereConfig,
  onGenerateMesh,
  isJobBusy = false,
}) => {
  const orbitRef = useRef<OrbitControlsImpl | null>(null);

  const [cfdViewMode, setCfdViewMode] = useState<CfdViewMode>('slice');
  const [tunnelStyle, setTunnelStyle] = useState<'wireframe' | 'solid'>('wireframe');
  const [tunnelOpacity, setTunnelOpacity] = useState<number>(0.3);
  const [showArrows, setShowArrows] = useState<boolean>(false);
  const [showMesh, setShowMesh] = useState<boolean>(true);

  const [meshLayers, setMeshLayers] = useState<MeshLayerVisibility>({
    outerDomain: true,
    spherePatch: true,
    centerSliceMesh: true,
    allEdges: false,
  });

  // Interactive slice plane gizmo, opacity & resolution controls
  const [gizmoMode, setGizmoMode] = useState<GizmoMode>('translate');
  const [showGizmo, setShowGizmo] = useState<boolean>(true);
  const [sliceResolution, setSliceResolution] = useState<number>(50);
  const [sliceOpacity, setSliceOpacity] = useState<number>(0.75);
  const [resetSignal, setResetSignal] = useState<{ preset: SlicePreset; nonce: number }>({
    preset: 'y-mid',
    nonce: 0,
  });

  // RK4 Streamline controls
  const defaultStepSizeM = useMemo(
    () => Number((Math.max(tunnelConfig.length_m, tunnelConfig.width_m, tunnelConfig.height_m) / 80).toFixed(5)),
    [tunnelConfig.length_m, tunnelConfig.width_m, tunnelConfig.height_m]
  );
  const [streamlineOpen, setStreamlineOpen] = useState<boolean>(true);
  const [streamlineOptions, setStreamlineOptions] = useState<StreamlineOptions>({
    enabled: true,
    seedCount: 16,
    seedMode: 'rake',
    stepSizeM: 0.00125,
    maxSteps: 120,
    colorMode: 'solid',
  });

  // Automatically keep default stepSizeM reasonable if domain size changes significantly
  useEffect(() => {
    setStreamlineOptions((prev) => ({ ...prev, stepSizeM: defaultStepSizeM }));
  }, [defaultStepSizeM]);

  // Turn Mesh view on automatically whenever a fresh mesh_preview.json arrives
  useEffect(() => {
    if (meshPreview) {
      setShowMesh(true);
    }
  }, [meshPreview]);

  const handleGizmoDragChange = useCallback((dragging: boolean) => {
    if (orbitRef.current) {
      orbitRef.current.enabled = !dragging;
    }
  }, []);

  const isWindTunnel = benchmark === 'wind_tunnel_empty' || benchmark === 'wind_tunnel_sphere';
  const hasSphere = benchmark === 'wind_tunnel_sphere';
  const hasCfdField = Boolean(
    showContour &&
      fieldResult &&
      (fieldResult.field_name === 'velocity_magnitude' ||
        fieldResult.field_name === 'kinematic_pressure')
  );

  // Unified physical-meters -> viewport transform shared by shell, refined mesh, sphere, slice & streamlines
  const domain = useMemo(() => {
    if (meshPreview?.bounds_m?.max && hasSphere) {
      const [bx, by, bz] = meshPreview.bounds_m.max;
      return buildDomainTransform(bx, by, bz);
    }
    return buildDomainTransform(tunnelConfig.length_m, tunnelConfig.width_m, tunnelConfig.height_m);
  }, [meshPreview, hasSphere, tunnelConfig.length_m, tunnelConfig.width_m, tunnelConfig.height_m]);

  const bcFaceIds = useMemo(
    () => new Set(boundaryConditions.map((bc) => bc.face_id)),
    [boundaryConditions]
  );

  const formatLegendValue = (val: number) => {
    if (!fieldResult) return '';
    if (fieldResult.field_name === 'kinematic_pressure') {
      return `${val.toFixed(4)} ${fieldResult.unit}`;
    }
    if (fieldResult.field_name === 'velocity_magnitude') {
      return `${val.toFixed(2)} ${fieldResult.unit}`;
    }
    return `${val.toFixed(1)} ${fieldResult.unit}`;
  };

  const triggerSlicePreset = (preset: SlicePreset) => {
    setResetSignal((prev) => ({ preset, nonce: prev.nonce + 1 }));
  };

  return (
    <div className="relative h-full w-full bg-[#0b0f17]">
      <Canvas
        camera={{ position: [3.2, -3.2, 2.2], up: [0, 0, 1], fov: 45 }}
        onPointerMissed={() => onSelectFace(null)}
      >
        <color attach="background" args={['#0b0f17']} />
        <ambientLight intensity={0.65} />
        <directionalLight position={[5, -5, 8]} intensity={1.2} />
        <directionalLight position={[-5, 5, 3]} intensity={0.5} />

        <axesHelper args={[2.5]} />

        {isWindTunnel ? (
          hasCfdField && fieldResult ? (
            <CfdFieldViewer
              fieldResult={fieldResult}
              velocityFieldResult={velocityFieldResult}
              mode={cfdViewMode}
              tunnelStyle={tunnelStyle}
              tunnelOpacity={tunnelOpacity}
              showArrows={showArrows}
              showMesh={showMesh}
              tunnelConfig={tunnelConfig}
              domain={domain}
              sphereConfig={hasSphere ? sphereConfig : null}
              meshPreview={hasSphere ? meshPreview : null}
              meshLayers={meshLayers}
              gizmoMode={gizmoMode}
              showGizmo={showGizmo}
              sliceResolution={sliceResolution}
              sliceOpacity={sliceOpacity}
              resetSignal={resetSignal}
              streamlineOptions={streamlineOptions}
              onGizmoDragChange={handleGizmoDragChange}
            />
          ) : (
            <EmptyWindTunnelShell
              selectedFaceId={selectedFaceId}
              boundaryConditions={boundaryConditions}
              onSelectFace={onSelectFace}
              tunnelStyle={tunnelStyle}
              tunnelOpacity={tunnelOpacity}
              tunnelConfig={tunnelConfig}
              domain={domain}
              sphereConfig={hasSphere ? sphereConfig : null}
              meshPreview={hasSphere ? meshPreview : null}
              meshLayers={meshLayers}
              showMesh={showMesh}
            />
          )
        ) : (
          <RealModel
            url="/model.stl"
            caseId={caseId}
            showContour={showContour}
            selectedFaceId={selectedFaceId}
            bcFaceIds={bcFaceIds}
            fieldResult={fieldResult}
            onSelectFace={onSelectFace}
          />
        )}

        <Grid
          infiniteGrid
          rotation={[Math.PI / 2, 0, 0]}
          fadeDistance={18}
          sectionColor="#1e293b"
          cellColor="#0f172a"
        />

        <OrbitControls ref={orbitRef} makeDefault enableDamping />

        <GizmoHelper alignment="top-right" margin={[72, 72]}>
          <GizmoViewcube
            faces={['Right', 'Left', 'Back', 'Front', 'Top', 'Bottom']}
            color="#1e293b"
            hoverColor="#22d3ee"
            textColor="#e2e8f0"
            strokeColor="#475569"
            opacity={0.92}
          />
        </GizmoHelper>
      </Canvas>

      <div className="pointer-events-none absolute bottom-4 left-4 flex items-center gap-3 rounded-md border border-slate-700/70 bg-slate-900/80 px-2.5 py-1 text-[11px] font-mono">
        <span className="text-red-400">■ X</span>
        <span className="text-green-400">■ Y</span>
        <span className="text-blue-400">■ Z</span>
      </div>

      {/* Unified Wind Tunnel Controls Toolbar */}
      {isWindTunnel && (
        <div className="absolute left-4 top-14 flex max-w-[calc(100%-9rem)] flex-wrap items-center gap-2 rounded-md border border-slate-700/70 bg-slate-900/90 p-1.5 text-[11px] backdrop-blur">
          <div className="flex items-center gap-1">
            {(['wireframe', 'solid'] as const).map((s) => (
              <button
                key={s}
                onClick={() => setTunnelStyle(s)}
                className={`rounded px-2 py-0.5 capitalize transition ${
                  tunnelStyle === s
                    ? 'bg-cyan-600 text-white'
                    : 'text-slate-300 hover:bg-slate-800'
                }`}
              >
                {s}
              </button>
            ))}
          </div>

          <label className="flex items-center gap-1.5 border-l border-slate-700 pl-2 text-slate-300">
            <span>Opacity</span>
            <input
              type="range"
              min={0.05}
              max={1}
              step={0.05}
              value={tunnelOpacity}
              onChange={(e) => setTunnelOpacity(parseFloat(e.target.value))}
              className="w-16 accent-cyan-500"
            />
            <span className="w-7 font-mono text-[10px]">{Math.round(tunnelOpacity * 100)}%</span>
          </label>

          {hasCfdField && (
            <div className="flex items-center gap-1 border-l border-slate-700 pl-2">
              {(['slice', 'solid', 'points'] as CfdViewMode[]).map((mode) => (
                <button
                  key={mode}
                  onClick={() => setCfdViewMode(mode)}
                  className={`rounded px-2 py-0.5 capitalize transition ${
                    cfdViewMode === mode
                      ? 'bg-cyan-600 text-white'
                      : 'text-slate-300 hover:bg-slate-800'
                  }`}
                >
                  {mode}
                </button>
              ))}
            </div>
          )}

          <div className="flex items-center gap-1 border-l border-slate-700 pl-2">
            <button
              onClick={() => setShowMesh((m) => !m)}
              className={`rounded border px-2 py-0.5 transition ${
                showMesh
                  ? 'border-amber-500 bg-amber-500/20 text-amber-300'
                  : 'border-slate-700 bg-slate-800 text-slate-300'
              }`}
            >
              Mesh
            </button>

            {hasCfdField && (
              <button
                onClick={() => setShowArrows((a) => !a)}
                className={`rounded border px-2 py-0.5 transition ${
                  showArrows
                    ? 'border-cyan-500 bg-cyan-500/20 text-cyan-300'
                    : 'border-slate-700 bg-slate-800 text-slate-300'
                }`}
              >
                Arrows
              </button>
            )}
          </div>

          {/* Interactive Slice Gizmo & Preset Controls */}
          {hasCfdField && cfdViewMode === 'slice' && (
            <>
              <div className="flex items-center gap-1 border-l border-slate-700 pl-2">
                {(
                  [
                    ['translate', 'Move'],
                    ['rotate', 'Rotate'],
                    ['scale', 'Scale'],
                  ] as const
                ).map(([m, label]) => (
                  <button
                    key={m}
                    onClick={() => {
                      setGizmoMode(m);
                      setShowGizmo(true);
                    }}
                    className={`rounded px-2 py-0.5 transition ${
                      gizmoMode === m && showGizmo
                        ? 'bg-cyan-600 text-white'
                        : 'text-slate-300 hover:bg-slate-800'
                    }`}
                  >
                    {label}
                  </button>
                ))}
                <button
                  onClick={() => setShowGizmo((g) => !g)}
                  className={`rounded border px-1.5 py-0.5 text-[10px] transition ${
                    showGizmo
                      ? 'border-cyan-500/60 bg-cyan-500/15 text-cyan-300'
                      : 'border-slate-700 bg-slate-800 text-slate-400'
                  }`}
                  title="Toggle 3D Transform Gizmo"
                >
                  Gizmo
                </button>
              </div>

              <div className="flex items-center gap-1 border-l border-slate-700 pl-2">
                {(
                  [
                    ['y-mid', 'Reset Y-Mid'],
                    ['z-mid', 'Reset Z-Mid'],
                    ['x-mid', 'Reset X-Mid'],
                  ] as const
                ).map(([preset, label]) => (
                  <button
                    key={preset}
                    onClick={() => triggerSlicePreset(preset)}
                    className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-200 hover:border-cyan-500 hover:text-cyan-300"
                  >
                    {label}
                  </button>
                ))}
              </div>

              <label className="flex items-center gap-1 border-l border-slate-700 pl-2 text-slate-300">
                <span className="text-[10px] text-slate-400">Grid</span>
                <select
                  value={sliceResolution}
                  onChange={(e) => setSliceResolution(parseInt(e.target.value, 10))}
                  className="rounded border border-slate-700 bg-slate-950 px-1 py-0.5 font-mono text-[10px] text-slate-200"
                >
                  <option value={30}>30×30</option>
                  <option value={50}>50×50</option>
                  <option value={75}>75×75</option>
                </select>
              </label>

              <label className="flex items-center gap-1.5 border-l border-slate-700 pl-2 text-slate-300">
                <span className="text-[10px] text-slate-400">Slice Opacity</span>
                <input
                  type="range"
                  min={0}
                  max={1}
                  step={0.05}
                  value={sliceOpacity}
                  onChange={(e) => setSliceOpacity(parseFloat(e.target.value))}
                  className="w-16 accent-cyan-500"
                />
                <span className="w-7 font-mono text-[10px]">
                  {Math.round(sliceOpacity * 100)}%
                </span>
              </label>
            </>
          )}
        </div>
      )}

      {/* Left Floating Stack: Setup / Refined Mesh Layers / Streamlines */}
      {isWindTunnel && (
        <div className="absolute left-4 top-28 flex max-h-[calc(100%-9.5rem)] w-64 flex-col gap-2 overflow-y-auto pr-0.5">
          {/* Tunnel Domain, Sphere & snappyHexMesh Refinement Panel */}
          {!hasCfdField && onChangeTunnelConfig && (
            <div className="rounded-md border border-slate-700/70 bg-slate-900/90 p-2.5 text-[11px] text-slate-200 backdrop-blur">
              <div className="mb-1.5 font-semibold text-cyan-400">Tunnel Domain (m) &amp; Mesh</div>
              <div className="grid grid-cols-3 gap-1.5">
                {(
                  [
                    ['length_m', 'L (X)', 0.01],
                    ['width_m', 'W (Y)', 0.005],
                    ['height_m', 'H (Z)', 0.005],
                  ] as const
                ).map(([key, label, step]) => (
                  <label key={key} className="flex flex-col gap-0.5">
                    <span className="text-[10px] text-slate-400">{label}</span>
                    <input
                      type="number"
                      min={0.005}
                      step={step}
                      value={tunnelConfig[key]}
                      onChange={(e) => {
                        const v = parseFloat(e.target.value);
                        if (!Number.isNaN(v) && v > 0) {
                          onChangeTunnelConfig({ ...tunnelConfig, [key]: v });
                        }
                      }}
                      className="w-full rounded border border-slate-700 bg-slate-950 px-1.5 py-0.5 font-mono text-[11px]"
                    />
                  </label>
                ))}

                {(
                  [
                    ['nx', 'nx'],
                    ['ny', 'ny'],
                    ['nz', 'nz'],
                  ] as const
                ).map(([key, label]) => (
                  <label key={key} className="flex flex-col gap-0.5">
                    <span className="text-[10px] text-slate-400">{label}</span>
                    <input
                      type="number"
                      min={4}
                      max={120}
                      step={2}
                      value={tunnelConfig[key]}
                      onChange={(e) => {
                        const v = parseInt(e.target.value, 10);
                        if (!Number.isNaN(v) && v >= 4) {
                          onChangeTunnelConfig({ ...tunnelConfig, [key]: v });
                        }
                      }}
                      className="w-full rounded border border-slate-700 bg-slate-950 px-1.5 py-0.5 font-mono text-[11px]"
                    />
                  </label>
                ))}
              </div>
              <div className="mt-1.5 text-[10px] text-slate-400">
                Base Cells:{' '}
                <span className="font-mono text-slate-200">
                  {tunnelConfig.nx * tunnelConfig.ny * tunnelConfig.nz}
                </span>
              </div>

              {hasSphere && onChangeSphereConfig && (
                <>
                  <div className="mt-2.5 border-t border-slate-700/70 pt-2">
                    <div className="mb-1.5 flex items-center justify-between">
                      <span className="font-semibold text-cyan-400">Sphere Obstacle (m)</span>
                      <button
                        type="button"
                        onClick={() =>
                          onChangeSphereConfig({
                            ...sphereConfig,
                            cx_m: Number((tunnelConfig.length_m * 0.35).toFixed(4)),
                            cy_m: Number((tunnelConfig.width_m * 0.5).toFixed(4)),
                            cz_m: Number((tunnelConfig.height_m * 0.5).toFixed(4)),
                            radius_m: Number(
                              (Math.min(tunnelConfig.width_m, tunnelConfig.height_m) * 0.2).toFixed(
                                4
                              )
                            ),
                          })
                        }
                        className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300 hover:bg-slate-700"
                      >
                        Center
                      </button>
                    </div>
                    <div className="grid grid-cols-2 gap-1.5">
                      {(
                        [
                          ['cx_m', 'cx (X)', 0.002],
                          ['cy_m', 'cy (Y)', 0.001],
                          ['cz_m', 'cz (Z)', 0.001],
                          ['radius_m', 'Radius r', 0.0005],
                        ] as const
                      ).map(([key, label, step]) => (
                        <label key={key} className="flex flex-col gap-0.5">
                          <span className="text-[10px] text-slate-400">{label}</span>
                          <input
                            type="number"
                            min={key === 'radius_m' ? 0.0005 : 0.001}
                            step={step}
                            value={sphereConfig[key]}
                            onChange={(e) => {
                              const v = parseFloat(e.target.value);
                              if (!Number.isNaN(v) && v > 0) {
                                onChangeSphereConfig({ ...sphereConfig, [key]: v });
                              }
                            }}
                            className="w-full rounded border border-slate-700 bg-slate-950 px-1.5 py-0.5 font-mono text-[11px]"
                          />
                        </label>
                      ))}
                    </div>
                  </div>

                  {/* snappyHexMesh Refinement Controls */}
                  <div className="mt-2.5 border-t border-slate-700/70 pt-2">
                    <div className="mb-1.5 font-semibold text-amber-400">
                      snappyHexMesh Refinement
                    </div>
                    <div className="grid grid-cols-3 gap-1.5">
                      <label className="flex flex-col gap-0.5">
                        <span className="text-[10px] text-slate-400">Min Lvl</span>
                        <input
                          type="number"
                          min={0}
                          max={4}
                          step={1}
                          value={sphereConfig.refinement_level_min}
                          onChange={(e) => {
                            const v = Math.max(0, Math.min(4, parseInt(e.target.value, 10) || 0));
                            onChangeSphereConfig({
                              ...sphereConfig,
                              refinement_level_min: v,
                              refinement_level_max: Math.max(v, sphereConfig.refinement_level_max),
                            });
                          }}
                          className="w-full rounded border border-slate-700 bg-slate-950 px-1.5 py-0.5 font-mono text-[11px]"
                        />
                      </label>
                      <label className="flex flex-col gap-0.5">
                        <span className="text-[10px] text-slate-400">Max Lvl</span>
                        <input
                          type="number"
                          min={sphereConfig.refinement_level_min}
                          max={4}
                          step={1}
                          value={sphereConfig.refinement_level_max}
                          onChange={(e) => {
                            const v = Math.max(
                              sphereConfig.refinement_level_min,
                              Math.min(4, parseInt(e.target.value, 10) || 0)
                            );
                            onChangeSphereConfig({ ...sphereConfig, refinement_level_max: v });
                          }}
                          className="w-full rounded border border-slate-700 bg-slate-950 px-1.5 py-0.5 font-mono text-[11px]"
                        />
                      </label>
                      <label className="flex flex-col gap-0.5">
                        <span className="text-[10px] text-slate-400">Buf Cells</span>
                        <input
                          type="number"
                          min={1}
                          max={6}
                          step={1}
                          value={sphereConfig.n_cells_between_levels}
                          onChange={(e) => {
                            const v = Math.max(1, Math.min(6, parseInt(e.target.value, 10) || 1));
                            onChangeSphereConfig({ ...sphereConfig, n_cells_between_levels: v });
                          }}
                          className="w-full rounded border border-slate-700 bg-slate-950 px-1.5 py-0.5 font-mono text-[11px]"
                        />
                      </label>
                    </div>

                    {onGenerateMesh && (
                      <button
                        type="button"
                        onClick={onGenerateMesh}
                        disabled={isJobBusy}
                        className="mt-2 w-full rounded border border-amber-500/60 bg-amber-500/15 px-2 py-1 text-[11px] font-semibold text-amber-300 hover:bg-amber-500/25 disabled:opacity-50"
                      >
                        {isJobBusy ? 'Meshing / Running...' : 'Generate Mesh (snappyHexMesh)'}
                      </button>
                    )}
                  </div>
                </>
              )}
            </div>
          )}

          {/* Refined Mesh Layer Toggles & Stats */}
          {hasSphere && meshPreview && showMesh && (
            <div className="rounded-md border border-amber-500/40 bg-slate-900/90 p-2.5 text-[11px] text-slate-200 backdrop-blur">
              <div className="mb-1.5 flex items-center justify-between">
                <span className="font-semibold text-amber-400">Refined Mesh Layers</span>
                <span className="font-mono text-[10px] text-slate-400">
                  L{meshPreview.stats.refinement_level_min}–L{meshPreview.stats.refinement_level_max}
                </span>
              </div>

              <div className="space-y-1">
                {(
                  [
                    ['outerDomain', 'Outer Domain', 'bg-slate-400'],
                    ['spherePatch', 'Sphere Patch', 'bg-amber-400'],
                    ['centerSliceMesh', 'Center Slice Mesh', 'bg-cyan-400'],
                    ['allEdges', 'All Edges', 'bg-slate-500'],
                  ] as const
                ).map(([key, label, swatch]) => (
                  <label
                    key={key}
                    className="flex cursor-pointer items-center justify-between text-[11px]"
                  >
                    <span className="flex items-center gap-1.5">
                      <input
                        type="checkbox"
                        checked={meshLayers[key]}
                        onChange={(e) =>
                          setMeshLayers((prev) => ({ ...prev, [key]: e.target.checked }))
                        }
                        className="accent-cyan-500"
                      />
                      <span className={`inline-block h-2 w-2 rounded-full ${swatch}`} />
                      <span>{label}</span>
                    </span>
                    {key === 'allEdges' && meshPreview.truncated && (
                      <span className="text-[9px] text-slate-400">(capped)</span>
                    )}
                  </label>
                ))}
              </div>

              <div className="mt-2 grid grid-cols-2 gap-1 border-t border-slate-700/70 pt-1.5 text-[10px] text-slate-400">
                <div>
                  Cells:{' '}
                  <span className="font-mono text-slate-100">
                    {meshPreview.stats.cell_count.toLocaleString()}
                  </span>
                </div>
                <div>
                  Sphere:{' '}
                  <span className="font-mono text-amber-300">
                    {meshPreview.stats.sphere_patch_faces.toLocaleString()}
                  </span>
                </div>
              </div>
            </div>
          )}

          {/* Collapsible Streamlines Control Group */}
          {hasCfdField && cfdViewMode === 'slice' && (
            <div className="rounded-md border border-slate-700/70 bg-slate-900/90 text-[11px] text-slate-200 backdrop-blur">
              <button
                type="button"
                onClick={() => setStreamlineOpen((o) => !o)}
                className="flex w-full items-center justify-between px-2.5 py-2 font-semibold text-cyan-400 hover:bg-slate-800/60"
              >
                <span>Streamlines (RK4)</span>
                <span className="flex items-center gap-1.5 text-[10px]">
                  <span
                    className={`rounded px-1.5 py-0.5 font-mono ${
                      streamlineOptions.enabled
                        ? 'bg-cyan-500/20 text-cyan-300'
                        : 'bg-slate-800 text-slate-400'
                    }`}
                  >
                    {streamlineOptions.enabled ? 'ON' : 'OFF'}
                  </span>
                  <span className="text-slate-400">{streamlineOpen ? '▾' : '▸'}</span>
                </span>
              </button>

              {streamlineOpen && (
                <div className="space-y-2 border-t border-slate-800 p-2.5">
                  <label className="flex cursor-pointer items-center justify-between">
                    <span className="text-slate-300">Show Streamlines</span>
                    <input
                      type="checkbox"
                      checked={streamlineOptions.enabled}
                      onChange={(e) =>
                        setStreamlineOptions((prev) => ({ ...prev, enabled: e.target.checked }))
                      }
                      className="accent-cyan-500"
                    />
                  </label>

                  <label className="block">
                    <div className="mb-0.5 flex justify-between text-[10px] text-slate-400">
                      <span>Seed Count</span>
                      <span className="font-mono text-slate-200">{streamlineOptions.seedCount}</span>
                    </div>
                    <input
                      type="range"
                      min={5}
                      max={40}
                      step={1}
                      value={streamlineOptions.seedCount}
                      onChange={(e) =>
                        setStreamlineOptions((prev) => ({
                          ...prev,
                          seedCount: parseInt(e.target.value, 10),
                        }))
                      }
                      className="w-full accent-cyan-500"
                    />
                  </label>

                  <label className="block">
                    <span className="mb-0.5 block text-[10px] text-slate-400">Seed Mode</span>
                    <select
                      value={streamlineOptions.seedMode}
                      onChange={(e) =>
                        setStreamlineOptions((prev) => ({
                          ...prev,
                          seedMode: e.target.value as StreamlineSeedMode,
                        }))
                      }
                      className="w-full rounded border border-slate-700 bg-slate-950 px-1.5 py-1 text-[11px] text-slate-200"
                    >
                      <option value="rake">Upstream Rake</option>
                      <option value="grid">Uniform Grid</option>
                    </select>
                  </label>

                  <label className="block">
                    <div className="mb-0.5 flex justify-between text-[10px] text-slate-400">
                      <span>Step Size ds (m)</span>
                      <span className="font-mono text-slate-200">
                        {streamlineOptions.stepSizeM.toFixed(5)}
                      </span>
                    </div>
                    <input
                      type="number"
                      min={0.0001}
                      max={0.05}
                      step={0.00025}
                      value={streamlineOptions.stepSizeM}
                      onChange={(e) => {
                        const v = parseFloat(e.target.value);
                        if (!Number.isNaN(v) && v > 0) {
                          setStreamlineOptions((prev) => ({ ...prev, stepSizeM: v }));
                        }
                      }}
                      className="w-full rounded border border-slate-700 bg-slate-950 px-1.5 py-0.5 font-mono text-[11px]"
                    />
                  </label>

                  <label className="block">
                    <div className="mb-0.5 flex justify-between text-[10px] text-slate-400">
                      <span>Max Steps</span>
                      <span className="font-mono text-slate-200">{streamlineOptions.maxSteps}</span>
                    </div>
                    <input
                      type="range"
                      min={20}
                      max={300}
                      step={10}
                      value={streamlineOptions.maxSteps}
                      onChange={(e) =>
                        setStreamlineOptions((prev) => ({
                          ...prev,
                          maxSteps: parseInt(e.target.value, 10),
                        }))
                      }
                      className="w-full accent-cyan-500"
                    />
                  </label>

                  <label className="block">
                    <span className="mb-0.5 block text-[10px] text-slate-400">Color Mode</span>
                    <select
                      value={streamlineOptions.colorMode}
                      onChange={(e) =>
                        setStreamlineOptions((prev) => ({
                          ...prev,
                          colorMode: e.target.value as StreamlineColorMode,
                        }))
                      }
                      className="w-full rounded border border-slate-700 bg-slate-950 px-1.5 py-1 text-[11px] text-slate-200"
                    >
                      <option value="velocity">Velocity Magnitude</option>
                      <option value="solid">Solid White/Cyan</option>
                    </select>
                  </label>
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {showContour && (
        <div className="absolute bottom-4 right-4 rounded-lg border border-slate-700/70 bg-slate-900/90 px-3 py-2 text-xs text-slate-200 backdrop-blur">
          <div className="mb-1 font-medium text-slate-300">{contourMetricLabel}</div>
          <div
            className="h-2.5 w-36 rounded"
            style={{
              background:
                'linear-gradient(90deg, hsl(240,85%,52%), hsl(180,85%,52%), hsl(120,85%,52%), hsl(60,85%,52%), hsl(0,85%,52%))',
            }}
          />
          <div className="mt-1 flex justify-between text-[10px] font-mono text-slate-300">
            <span>
              {fieldResult
                ? fieldResult.field_name === 'velocity_magnitude' ||
                  fieldResult.field_name === 'kinematic_pressure'
                  ? formatLegendValue(fieldResult.min)
                  : `${SCALE_MIN_K.toFixed(1)} ${fieldResult.unit}`
                : 'Min'}
            </span>
            <span>
              {fieldResult
                ? fieldResult.field_name === 'velocity_magnitude' ||
                  fieldResult.field_name === 'kinematic_pressure'
                  ? formatLegendValue(fieldResult.max)
                  : `${Math.max(SCALE_DEFAULT_MAX_K, fieldResult.max).toFixed(1)} ${fieldResult.unit}`
                : 'Max'}
            </span>
          </div>
        </div>
      )}

      <div className="pointer-events-none absolute left-4 top-4 rounded-md border border-slate-700/70 bg-slate-900/80 px-2.5 py-1 text-xs text-slate-300">
        {isWindTunnel
          ? hasCfdField
            ? hasSphere
              ? 'CFD Wind Tunnel + Sphere · Drag/Rotate/Scale slice gizmo · Live IDW + RK4 Streamlines'
              : 'CFD Wind Tunnel · Drag/Rotate/Scale slice gizmo · Live IDW + RK4 Streamlines'
            : hasSphere
            ? 'CFD Wind Tunnel + Sphere · Generate Mesh to inspect refinement, assign Inlet/Outlet, then Run Solve'
            : 'CFD Wind Tunnel · Resize domain, assign Inlet/Outlet, then Run Solve'
          : selectedFaceId !== null
          ? `Selected Face ID: ${selectedFaceId}`
          : 'Click a face to select · Click empty space to clear'}
      </div>
    </div>
  );
};
