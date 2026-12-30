import React, { useState } from 'react';
import type { BoundaryCondition } from '../api/simosim';

interface Props {
  selectedFaceId: number | null;
  boundaryConditions: BoundaryCondition[];
  onSaveBC: (bc: BoundaryCondition) => void;
  onDeleteBC: (faceId: number) => void;
}

const BC_UNITS: Record<BoundaryCondition['type'], string> = {
  fixed_support: '—',
  force: 'N',
  inlet_velocity: 'm/s',
  outlet_pressure: 'Pa',
  temperature: 'K',
  convection: 'W/m²·K',
};

export const BoundaryConditionPanel: React.FC<Props> = ({
  selectedFaceId,
  boundaryConditions,
  onSaveBC,
  onDeleteBC,
}) => {
  const [bcType, setBcType] = useState<BoundaryCondition['type']>('fixed_support');
  const [value, setValue] = useState<string>('0');

  const handleApply = () => {
    if (selectedFaceId === null) return;
    onSaveBC({
      face_id: selectedFaceId,
      type: bcType,
      value: Number(value) || 0,
      unit: BC_UNITS[bcType],
    });
  };

  return (
    <aside className="flex h-full w-80 flex-col border-l border-slate-800 bg-slate-950 p-4">
      <h2 className="text-sm font-semibold tracking-wide text-slate-200 uppercase">
        Boundary Conditions
      </h2>

      {selectedFaceId === null ? (
        <p className="mt-3 text-xs text-slate-400">
          Click a face in the 3D viewport to bind a `CaseSpec` boundary condition.
        </p>
      ) : (
        <div className="mt-4 space-y-3 rounded-lg border border-slate-800 bg-slate-900/70 p-3">
          <div className="text-xs font-medium text-cyan-400">
            Face ID #{selectedFaceId}
          </div>

          <label className="block text-xs text-slate-400">
            Type
            <select
              value={bcType}
              onChange={(e) => setBcType(e.target.value as BoundaryCondition['type'])}
              className="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-slate-200"
            >
              <option value="fixed_support">Fixed Support</option>
              <option value="force">Force Load</option>
              <option value="inlet_velocity">Inlet Velocity</option>
              <option value="outlet_pressure">Outlet Pressure</option>
              <option value="temperature">Temperature</option>
              <option value="convection">Convection (h)</option>
            </select>
          </label>

          {bcType !== 'fixed_support' && (
            <label className="block text-xs text-slate-400">
              Value ({BC_UNITS[bcType]})
              <input
                type="number"
                step="any"
                value={value}
                onChange={(e) => setValue(e.target.value)}
                className="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-slate-200"
              />
            </label>
          )}

          <button
            onClick={handleApply}
            className="w-full rounded bg-cyan-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-cyan-500"
          >
            Assign to Face #{selectedFaceId}
          </button>
        </div>
      )}

      <div className="mt-6 flex-1 overflow-y-auto">
        <div className="mb-2 text-xs font-medium text-slate-400">
          Assigned ({boundaryConditions.length})
        </div>
        <div className="space-y-2">
          {boundaryConditions.map((bc) => (
            <div
              key={bc.face_id}
              className="flex items-center justify-between rounded border border-slate-800 bg-slate-900 px-2.5 py-2 text-xs"
            >
              <div>
                <div className="font-medium text-slate-200">
                  Face #{bc.face_id} · {bc.type}
                </div>
                <div className="text-[11px] text-slate-400">
                  {bc.type === 'fixed_support' ? 'U = 0' : `${bc.value} ${bc.unit}`}
                </div>
              </div>
              <button
                onClick={() => onDeleteBC(bc.face_id)}
                className="text-[11px] text-rose-400 hover:text-rose-300"
              >
                Remove
              </button>
            </div>
          ))}
        </div>
      </div>
    </aside>
  );
};
