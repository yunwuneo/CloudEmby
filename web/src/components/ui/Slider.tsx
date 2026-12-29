import { useEffect, useId, useState } from 'react';
import { cn } from '../../lib/cn';

export interface SliderProps {
  label?: string;
  hint?: string;
  error?: string;
  value: number;
  min: number;
  max: number;
  step?: number;
  unit?: string;
  extraMeta?: string;
  onChange: (value: number) => void;
  disabled?: boolean;
  className?: string;
  id?: string;
}

export function Slider({
  label,
  hint,
  error,
  value,
  min,
  max,
  step = 1,
  unit,
  extraMeta,
  onChange,
  disabled = false,
  className,
  id,
}: SliderProps) {
  const reactId = useId();
  const inputId = id ?? reactId;
  const [draft, setDraft] = useState<string>(String(value));
  const [isFocused, setIsFocused] = useState(false);

  const clamp = (val: number) => {
    if (!Number.isFinite(val)) return min;
    return Math.min(max, Math.max(min, val));
  };

  useEffect(() => {
    if (!isFocused) {
      setDraft(String(value));
    }
  }, [value, isFocused]);

  return (
    <div className={cn('space-y-2', className)}>
      {(label || extraMeta) && (
        <div className="flex items-center justify-between gap-2">
          {label && (
            <label htmlFor={inputId} className="text-[12.5px] font-medium text-ink-secondary">
              {label}
            </label>
          )}
          {extraMeta && (
            <span className="font-mono text-[11.5px] text-ink-muted tabular-nums">{extraMeta}</span>
          )}
        </div>
      )}
      <div className="flex items-center gap-3">
        <input
          id={inputId}
          type="range"
          min={min}
          max={max}
          step={step}
          value={clamp(value)}
          disabled={disabled}
          onChange={(e) => {
            const next = Number(e.target.value);
            setDraft(String(next));
            onChange(next);
          }}
          className="ce-slider flex-1"
        />
        <div className="flex items-center shrink-0">
          <input
            type="number"
            min={min}
            max={max}
            step={step}
            value={draft}
            disabled={disabled}
            aria-label={label ? `${label} 数值` : '数值'}
            onFocus={() => {
              setIsFocused(true);
              setDraft(String(value));
            }}
            onChange={(e) => {
              const raw = e.target.value;
              setDraft(raw);
              if (raw.trim() === '') return;
              const parsed = Number(raw);
              if (Number.isFinite(parsed)) {
                onChange(parsed);
              }
            }}
            onBlur={() => {
              setIsFocused(false);
              if (draft.trim() === '') {
                const fallback = clamp(value);
                setDraft(String(fallback));
                onChange(fallback);
                return;
              }
              const parsed = Number(draft);
              const clamped = clamp(Number.isFinite(parsed) ? parsed : value);
              setDraft(String(clamped));
              onChange(clamped);
            }}
            className={cn(
              'h-[32px] w-[72px] rounded-l-md border bg-surface-subtle px-2 text-right font-mono text-[12px] text-ink-primary tabular-nums focus:border-accent-border',
              unit ? 'rounded-r-none border-r-0' : 'rounded-r-md',
              error ? 'border-status-danger-border' : 'border-border-default',
            )}
          />
          {unit && (
            <span className="inline-flex h-[32px] items-center rounded-r-md border border-border-default bg-surface-elevated px-2 font-mono text-[11px] text-ink-muted">
              {unit}
            </span>
          )}
        </div>
      </div>
      {error ? (
        <p className="text-[12px] text-status-danger-text">{error}</p>
      ) : hint ? (
        <p className="text-[12px] text-ink-muted leading-relaxed">{hint}</p>
      ) : null}
    </div>
  );
}
