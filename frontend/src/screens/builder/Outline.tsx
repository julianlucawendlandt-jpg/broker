// The outline of adapter.yaml (builder spec 7.5): its parameters, features, catalog and
// Starlark functions as links to their lines; a function opens its `def`.
import type { FileContent } from '../../api/service';
import {
  findDefinition,
  type Located,
  type Outline as OutlineData,
} from '../../domain/adapterYaml';
import { SPEC_FILE } from '../../domain/drafts';

export interface OutlineProps {
  /** The outline of the open text of adapter.yaml. */
  outline: OutlineData;
  /** The texts of the logic files, where functions are defined. */
  logic: readonly FileContent[];
  onGo: (path: string, line: number) => void;
}

export function Outline({ outline, logic, onGo }: OutlineProps) {
  const sections: [string, Located[]][] = [
    ['Parameters', outline.params],
    ['Features', outline.features],
    ['Catalog', outline.catalog],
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
      {sections.map(([title, items]) =>
        items.length === 0 ? null : (
          <details key={title} open>
            <summary>{title}</summary>
            <ul className="plain">
              {items.map((item) => (
                <li key={`${item.name}:${item.line}`}>
                  <button type="button" className="link" onClick={() => onGo(SPEC_FILE, item.line)}>
                    {item.name}
                  </button>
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
              <li key={`${f.name}:${f.line}`}>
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
