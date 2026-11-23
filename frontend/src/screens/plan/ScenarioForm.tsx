// The scenario's fields (planning frontend spec 4): library, bins, replicates, reads, the
// variants with the feature, replicate agreement and library unevenness; and the fields behind
// "More settings".
import { GLOSSARY } from '../../domain/plan/glossary';
import {
  editText,
  parseField,
  setEven,
  setNoExtraNoise,
  setShare,
  type PlanState,
  type TextField,
} from '../../domain/plan/planState';
import { Term } from '../../ui/Term';
import { TextInput, type Messages } from './fields';

export interface FormProps {
  /** The state as shown (preset values filled in: withPreset). */
  state: PlanState;
  messages: Messages;
  /** Apply an edit to the stored state (not to the one shown). */
  edit: (change: (state: PlanState) => PlanState) => void;
}

/** A plain text field of the state. */
function StateField({
  field,
  label,
  state,
  messages,
  edit,
  hint,
  inputMode,
}: FormProps & { field: TextField; label: string; hint?: string; inputMode?: 'numeric' }) {
  return (
    <TextInput
      label={label}
      value={state.text[field]}
      error={messages[field]}
      hint={hint}
      inputMode={inputMode}
      onChange={(text) => edit((s) => editText(s, field, text))}
    />
  );
}

export interface ScenarioFormProps extends FormProps {
  /** The response's depth_p90_p10, as shown ("13"); null until the first answer. */
  spreadRatio: string | null;
}

export function ScenarioForm({ spreadRatio, ...form }: ScenarioFormProps) {
  const { state, messages, edit } = form;
  const spread = parseField('depthSpread', state.text.depthSpread) ?? 0;
  return (
    <fieldset>
      <legend>Scenario</legend>
      <StateField {...form} field="nUnits" label="Variants in the library" inputMode="numeric" />
      <StateField
        {...form}
        field="nBins"
        label="Bins per variant (sort bins or polysome fractions)"
        inputMode="numeric"
      />
      <StateField {...form} field="nReplicates" label="Replicates" inputMode="numeric" />
      <StateField
        {...form}
        field="reads"
        label="Reads per library"
        hint="For example 20M, 2e7 or 20,000,000."
      />
      <StateField {...form} field="prevalence" label="Variants with the feature (%)" />
      <TextInput
        label="Replicate agreement (β)"
        term={<Term name="replicate agreement" definition={GLOSSARY.beta} />}
        value={state.noExtraNoise ? '' : state.text.beta}
        disabled={state.noExtraNoise}
        error={messages.beta}
        onChange={(text) => edit((s) => editText(s, 'beta', text))}
      >
        <label className="check">
          <input
            type="checkbox"
            checked={state.noExtraNoise}
            onChange={(e) => edit((s) => setNoExtraNoise(s, e.target.checked))}
          />
          No extra noise
        </label>
      </TextInput>
      <div className="field">
        <span className="field-label">
          <label htmlFor="plan-unevenness">Library unevenness</label>
          <Term name="library unevenness" definition={GLOSSARY.unevenness} />
        </span>
        <span className="row">
          <input
            id="plan-unevenness"
            type="range"
            min={0}
            max={3}
            step={0.1}
            value={spread}
            aria-valuetext={state.text.depthSpread || 'not set'}
            onChange={(e) => edit((s) => editText(s, 'depthSpread', e.target.value))}
          />
          <output htmlFor="plan-unevenness">{state.text.depthSpread || '—'}</output>
        </span>
        <small className="note" aria-live="polite">
          {spreadRatio === null
            ? ''
            : `A variant at the 90th percentile of reads gets ${spreadRatio}× the reads of one at the 10th.`}
        </small>
        {messages.depthSpread ? <span className="field-error">{messages.depthSpread}</span> : null}
      </div>
    </fieldset>
  );
}

/** The fields behind "More settings": baseline, folds, seed and alpha. */
export function AdvancedFields(form: FormProps) {
  const { state, messages, edit } = form;
  return (
    <>
      <fieldset>
        <legend>Read share per bin without the feature</legend>
        <label className="check">
          <input
            type="checkbox"
            checked={state.baseline === null}
            onChange={(e) => edit((s) => setEven(s, e.target.checked))}
          />
          Even
        </label>
        {state.baseline === null ? null : (
          <div className="row">
            {state.baseline.map((share, i) => (
              <TextInput
                key={i}
                label={`Bin ${i + 1}`}
                value={share}
                onChange={(text) => edit((s) => setShare(s, i, text))}
              />
            ))}
          </div>
        )}
        {messages.baseline ? <span className="field-error">{messages.baseline}</span> : null}
      </fieldset>
      <StateField {...form} field="nFolds" label="Folds" inputMode="numeric" />
      <StateField {...form} field="seed" label="Seed" inputMode="numeric" />
      <StateField {...form} field="alpha" label="Alpha (test level)" />
    </>
  );
}
