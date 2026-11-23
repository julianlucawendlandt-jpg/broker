// The Plan page's form parts: a labelled text field with its message, a chip group.
import { useId, type ReactNode } from 'react';

import type { FieldName } from '../../domain/plan/planState';

/** The message shown under each field (a browser check's or the service's). */
export type Messages = Partial<Record<FieldName, string>>;

export interface TextInputProps {
  label: string;
  value: string;
  onChange: (text: string) => void;
  error?: string;
  hint?: ReactNode;
  /** Beside the label: a Term with the definition. */
  term?: ReactNode;
  disabled?: boolean;
  inputMode?: 'numeric' | 'decimal' | 'text';
  /** Extra controls after the input (a slider, a checkbox). */
  children?: ReactNode;
}

export function TextInput({
  label,
  value,
  onChange,
  error,
  hint,
  term,
  disabled = false,
  inputMode = 'decimal',
  children,
}: TextInputProps) {
  const id = useId();
  const described = [hint ? `${id}-hint` : null, error ? `${id}-error` : null].filter(Boolean);
  return (
    <div className="field">
      <span className="field-label">
        <label htmlFor={id}>{label}</label>
        {term}
      </span>
      <input
        id={id}
        type="text"
        inputMode={inputMode}
        value={value}
        disabled={disabled}
        aria-invalid={error ? true : undefined}
        aria-describedby={described.length > 0 ? described.join(' ') : undefined}
        onChange={(e) => onChange(e.target.value)}
      />
      {children}
      {hint ? (
        <small id={`${id}-hint`} className="note">
          {hint}
        </small>
      ) : null}
      {error ? (
        <span id={`${id}-error`} className="field-error">
          {error}
        </span>
      ) : null}
    </div>
  );
}

export interface ChipGroupProps {
  legend: string;
  chips: readonly number[];
  selected: readonly number[];
  label: (chip: number) => string;
  onToggle: (chip: number) => void;
  error?: string;
}

/** Toggle chips (aria-pressed) in a fieldset. */
export function ChipGroup({ legend, chips, selected, label, onToggle, error }: ChipGroupProps) {
  const id = useId();
  return (
    <fieldset className="chip-group" aria-describedby={error ? id : undefined}>
      <legend>{legend}</legend>
      <div className="row">
        {chips.map((chip) => (
          <button
            key={chip}
            type="button"
            className="toggle"
            aria-pressed={selected.includes(chip)}
            onClick={() => onToggle(chip)}
          >
            {label(chip)}
          </button>
        ))}
      </div>
      {error ? (
        <span id={id} className="field-error">
          {error}
        </span>
      ) : null}
    </fieldset>
  );
}
