// The preset choice and its source text (planning frontend spec 4).
import { useId } from 'react';

import type { PresetInfo } from '../../api/service';
import { GuessChip } from '../../ui/chips';

export const NONE_LABEL = "None: I'll enter every value";
export const PRESETS_FAILED =
  'The presets could not be loaded, so every value must be entered (preset None).';

export interface PresetPickerProps {
  presets: readonly PresetInfo[];
  /** The chosen preset's name; null for None. */
  value: string | null;
  /** The presets failed to load: None is the only choice. */
  failed: boolean;
  onChange: (name: string | null) => void;
  error?: string;
}

export function PresetPicker({ presets, value, failed, onChange, error }: PresetPickerProps) {
  const id = useId();
  const chosen = presets.find((p) => p.name === value);
  // The chosen name stays a choice while the presets load, and when a link names one the
  // service does not offer (its message then stands under this field).
  const unknown = value !== null && chosen === undefined && !failed;
  return (
    <div className="field">
      <label htmlFor={id}>Preset</label>
      <select id={id} value={value ?? ''} onChange={(e) => onChange(e.target.value || null)}>
        {failed
          ? null
          : presets.map((p) => (
              <option key={p.name} value={p.name}>
                {p.name}
              </option>
            ))}
        {unknown ? (
          <option value={value}>{presets.length > 0 ? `${value} (not offered)` : value}</option>
        ) : null}
        <option value="">{NONE_LABEL}</option>
      </select>
      {failed ? <p className="note">{PRESETS_FAILED}</p> : null}
      {chosen ? (
        <p className="note">
          {chosen.placeholder ? <GuessChip /> : null} {chosen.source}
        </p>
      ) : null}
      {error ? <span className="field-error">{error}</span> : null}
    </div>
  );
}
