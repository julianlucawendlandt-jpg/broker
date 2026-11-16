// The outline of adapter.yaml (builder spec 7.5): its parameters, features, catalog and
// Starlark functions as links to their lines; a function opens its `def`. The hypotheses mode
// (discovery spec 10.3) filters the features and catalog; discovered entries carry a badge.
import type { FileContent } from '../../api/service';
import {
  findDefinition,
  type Located,
  type Outline as OutlineData,
} from '../../domain/adapterYaml';
import { HYPOTHESES_MODES, OWNED_TEXT, shownIn, type HypothesesMode } from '../../domain/discovery';
import { SPEC_FILE } from '../../domain/drafts';
import { InfoChip } from '../../ui/chips';

export interface OutlineProps {
  /** The outline of the open text of adapter.yaml. */
  outline: OutlineData;
  /** The texts of the logic files, where functions are defined. */
  logic: readonly FileContent[];
  mode: HypothesesMode;
  onMode: (mode: HypothesesMode) => void;
  onGo: (path: string, line: number) => void;
}

const at = ({ name, line }: Located) => `${name}:${line}`;

export function Outline({ outline, logic, mode, onMode, onGo }: OutlineProps) {
  const owned = new Set(outline.owned.map(at));
  const hypotheses = (items: Located[]) => items.filter((i) => shownIn(mode, owned.has(at(i))));
  const sections: [string, Located[]][] = [
    ['Parameters', outline.params],
    ['Features', hypotheses(outline.features)],
    ['Catalog', hypotheses(outline.catalog)],
  ];

  function goToFunction({ name, line }: Located) {
    const def = findDefinition(name, logic);
    if (def === null) onGo(SPEC_FILE, line);
    else onGo(def.path, def.line);
  }

  const { error } = outline;
  return (
    <nav aria-label="Outline" className="outline">
      <h3>Outline</h3>
      {error ? (
        <p className="field-error" role="alert">
          YAML error on{' '}
          <button type="button" className="link" onClick={() => onGo(SPEC_FILE, error.line)}>
            line {error.line}
          </button>
          : {error.message}
        </p>
      ) : null}
      <fieldset className="row">
        <legend>Hypotheses</legend>
        {HYPOTHESES_MODES.map((m) => (
          <label key={m.id} className="row" style={{ gap: '0.25rem' }}>
            <input
              type="radio"
              name="hypotheses"
              checked={mode === m.id}
              onChange={() => onMode(m.id)}
            />
            {m.title}
          </label>
        ))}
      </fieldset>
      {sections.map(([title, items]) =>
        items.length === 0 ? null : (
          <details key={title} open>
            <summary>{title}</summary>
            <ul className="plain">
              {items.map((item) => (
                <li key={at(item)}>
                  <button type="button" className="link" onClick={() => onGo(SPEC_FILE, item.line)}>
                    {item.name}
                  </button>
                  {owned.has(at(item)) ? <InfoChip text="discovered" title={OWNED_TEXT} /> : null}
                </li>
              ))}
            </ul>
          </details>
        ),
      )}
      {outline.functions.length === 0 ? null : (
        <details open>
          <summary>Functions</summary>
          <ul className="plain">
            {outline.functions.map((f) => (
              <li key={at(f)}>
                <button type="button" className="link mono" onClick={() => goToFunction(f)}>
                  {f.name}()
                </button>
              </li>
            ))}
          </ul>
        </details>
      )}
    </nav>
  );
}
