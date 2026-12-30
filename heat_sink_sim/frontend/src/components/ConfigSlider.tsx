import type { CSSProperties } from "react";

interface ConfigSliderProps {
  id: string;
  label: string;
  unit: string;
  value: number;
  min: number;
  max: number;
  step: number;
  decimals?: number;
  hint?: string;
  accent?: "sky" | "amber";
  onChange: (value: number) => void;
}

export function ConfigSlider({
  id,
  label,
  unit,
  value,
  min,
  max,
  step,
  decimals = 1,
  hint,
  accent = "sky",
  onChange,
}: ConfigSliderProps) {
  const formatted = `${value.toFixed(decimals)}${unit ? ` ${unit}` : ""}`;
  const sliderStyle = {
    "--attr-min": min,
    "--attr-max": max,
    "--control-value": value,
  } as CSSProperties;

  return (
    <div className="space-y-1">
      <div className="flex items-baseline justify-between gap-2">
        <label
          htmlFor={id}
          className="text-xs font-medium text-slate-200 tracking-wide"
        >
          {label}
        </label>
        <output
          htmlFor={id}
          className={`font-mono text-xs font-semibold tabular-nums ${
            accent === "amber" ? "text-amber-300" : "text-sky-300"
          }`}
        >
          {formatted}
        </output>
      </div>

      <input
        id={id}
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        aria-valuetext={formatted}
        style={sliderStyle}
        onChange={(e) => onChange(parseFloat(e.target.value))}
        className={`sim-slider ${accent === "amber" ? "sim-slider-amber" : ""}`}
      />

      <div className="flex items-center justify-between text-[10px] font-mono text-slate-500">
        <span>
          {min}
          {unit ? ` ${unit}` : ""}
        </span>
        {hint ? <span className="font-sans text-slate-400">{hint}</span> : null}
        <span>
          {max}
          {unit ? ` ${unit}` : ""}
        </span>
      </div>
    </div>
  );
}
