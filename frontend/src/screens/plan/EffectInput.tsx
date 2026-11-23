// The effect as a fold change (planning frontend spec 4, F-3), and the power target.
import { GLOSSARY } from '../../domain/plan/glossary';
import { editText, parseField } from '../../domain/plan/planState';
import { effectSentence } from '../../domain/plan/results';
import { foldToEffect, effectToFold } from '../../domain/plan/units';
import { Term } from '../../ui/Term';
import { TextInput } from './fields';
import type { FormProps } from './ScenarioForm';

const FOLD_MIN = 1.05;
const FOLD_MAX = 5;
// One step is 1% of the fold: still a change after rounding to two decimals at 1.05×, so the
// arrow keys always move it (a finer step rounds back to the same fold).
const LOG_STEP = 0.01;

export function EffectInput({ state, messages, edit }: FormProps) {
  const fold = parseField('fold', state.text.fold);
  // The slider moves on the log scale; it shows a typed fold outside its range at its end.
  const position = foldToEffect(Math.min(FOLD_MAX, Math.max(FOLD_MIN, fold ?? FOLD_MIN)));
  return (
    <fieldset>
      <legend>Effect and target</legend>
      <TextInput
        label="Effect (fold change of the bin ratio)"
        term={<Term name="fold change of the bin ratio" definition={GLOSSARY.fold} />}
        value={state.text.fold}
        error={messages.fold}
        hint="Folds above 1 only: enter a decrease as its inverse (0.67× as 1.5×)."
        onChange={(text) => edit((s) => editText(s, 'fold', text))}
      >
        <input
          type="range"
          aria-label="Effect, on a log scale from 1.05× to 5×"
          aria-valuetext={fold === null ? 'not a number' : `${fold}×`}
          min={foldToEffect(FOLD_MIN)}
          max={foldToEffect(FOLD_MAX)}
          step={LOG_STEP}
          value={position}
          onChange={(e) => {
            const picked = Math.round(effectToFold(Number(e.target.value)) * 100) / 100;
            edit((s) => editText(s, 'fold', String(picked)));
          }}
        />
      </TextInput>
      <p className="note" aria-live="polite">
        {effectSentence(fold)}
      </p>
      <TextInput
        label="Power target (%)"
        term={<Term name="power" definition={GLOSSARY.power} />}
        value={state.text.target}
        error={messages.target}
        onChange={(text) => edit((s) => editText(s, 'target', text))}
      />
    </fieldset>
  );
}
