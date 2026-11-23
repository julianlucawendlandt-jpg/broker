// The design grid and the prices (planning frontend spec 4).
import {
  editText,
  MULTIPLIER_CHIPS,
  REPLICATE_CHIPS,
  toggleChip,
} from '../../domain/plan/planState';
import { ChipGroup, TextInput } from './fields';
import type { FormProps } from './ScenarioForm';

export function CostForm({ state, messages, edit }: FormProps) {
  return (
    <fieldset>
      <legend>Designs and cost</legend>
      <ChipGroup
        legend="Replicate counts"
        chips={REPLICATE_CHIPS}
        selected={state.replicates}
        label={String}
        error={messages.replicates}
        onToggle={(chip) => edit((s) => toggleChip(s, 'replicates', chip))}
      />
      <ChipGroup
        legend="Depth multipliers"
        chips={MULTIPLIER_CHIPS}
        selected={state.multipliers}
        label={(chip) => `${chip}×`}
        error={messages.multipliers}
        onToggle={(chip) => edit((s) => toggleChip(s, 'multipliers', chip))}
      />
      <TextInput
        label="Price per library"
        value={state.text.perLibrary}
        error={messages.perLibrary}
        onChange={(text) => edit((s) => editText(s, 'perLibrary', text))}
      />
      <TextInput
        label="Price per million reads"
        value={state.text.perMillion}
        error={messages.perMillion}
        onChange={(text) => edit((s) => editText(s, 'perMillion', text))}
      />
    </fieldset>
  );
}
