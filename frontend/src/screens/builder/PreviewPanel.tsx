// The Preview panel (builder spec 7.8): one feature's values on the first fixture units, for
// the content saved when it was asked for; once the draft changes, the result is stale.
import { useId, useState, type FormEvent } from 'react';

import type { DraftInfo } from '../../api/service';
import { distributionFacts, previewColumns, previewRecords } from '../../domain/preview';
import { problemHint } from '../../domain/validation';
import { PREVIEW_UNITS, useFeaturePreview, useLatestDraft } from '../../state/builder-hooks';
import { StaleChip } from '../../ui/chips';
import { DataTable } from '../../ui/DataTable';
import { Facts } from '../../ui/Facts';
import { Skeleton } from '../../ui/feedback';
import { ProblemPanel } from '../../ui/ProblemPanel';
import type { OnLocation } from '../problems';
import { Warnings } from './ValidationPanel';

export const PREVIEW_STALE = 'The draft changed since this preview.';

interface Request {
  feature: string;
  nUnits: number;
  contentHash: string;
}

export interface PreviewPanelProps {
  draft: DraftInfo;
  /** The features to choose from: the last report's, else adapter.yaml's. */
  features: readonly string[];
  /** Saves the open file (a preview reads the saved files). */
  flush: () => Promise<void>;
  onLocation: OnLocation;
}

export function PreviewPanel({ draft, features, flush, onLocation }: PreviewPanelProps) {
  const ids = useId();
  const latest = useLatestDraft(draft.id);
  const [chosen, setChosen] = useState<string | null>(null);
  const [units, setUnits] = useState(String(PREVIEW_UNITS.initial));
  const [request, setRequest] = useState<Request | null>(null);
  const preview = useFeaturePreview(
    draft.id,
    request?.feature ?? '',
    request?.nUnits ?? 0,
    request?.contentHash ?? '',
    request !== null,
  );

  const feature = chosen !== null && features.includes(chosen) ? chosen : features[0];
  const nUnits = Number(units);
  const validUnits =
    Number.isInteger(nUnits) && nUnits >= PREVIEW_UNITS.min && nUnits <= PREVIEW_UNITS.max;

  async function ask(feature: string, nUnits: number) {
    try {
      await flush();
    } catch {
      return; // the save error shows under the editor
    }
    const contentHash = latest()?.content_hash ?? draft.content_hash;
    setRequest({ feature, nUnits, contentHash });
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    if (feature !== undefined && validUnits) void ask(feature, nUnits);
  }

  const data = preview.data;
  const stale = request !== null && request.contentHash !== draft.content_hash;
  return (
    <>
      <form className="row" onSubmit={submit}>
        <div className="field">
          <label htmlFor={`${ids}-feature`}>Feature</label>
          <select
            id={`${ids}-feature`}
            value={feature ?? ''}
            disabled={features.length === 0}
            onChange={(e) => setChosen(e.target.value)}
          >
            {features.map((f) => (
              <option key={f} value={f}>
                {f}
              </option>
            ))}
          </select>
        </div>
        <div className="field">
          <label htmlFor={`${ids}-units`}>Units</label>
          <input
            id={`${ids}-units`}
            type="number"
            min={PREVIEW_UNITS.min}
            max={PREVIEW_UNITS.max}
            value={units}
            aria-invalid={!validUnits}
            onChange={(e) => setUnits(e.target.value)}
          />
        </div>
        <button
          type="submit"
          className="primary"
          disabled={feature === undefined || !validUnits || preview.isFetching}
        >
          Preview
        </button>
      </form>
      {preview.isError ? (
        <ProblemPanel
          error={preview.error}
          hint={problemHint(preview.error.code)}
          onLocation={onLocation}
        />
      ) : null}
      {request !== null && preview.isPending && !preview.isError ? (
        <Skeleton height="1.5rem" lines={3} />
      ) : null}
      {data && request ? (
        <>
          <h3 className="row">
            {data.feature}
            {stale ? (
              <>
                <StaleChip title={PREVIEW_STALE} />
                <button type="button" onClick={() => void ask(request.feature, request.nUnits)}>
                  Preview again
                </button>
              </>
            ) : null}
          </h3>
          <Facts
            facts={[
              { label: 'Role', value: data.role },
              { label: 'Kind', value: data.kind },
              { label: 'Columns', value: String(data.n_columns) },
              ...distributionFacts(data),
            ]}
          />
          <Warnings warnings={data.warnings} />
          <DataTable
            columns={previewColumns(data)}
            rows={previewRecords(data)}
            caption={`Units of ${data.feature}`}
          />
        </>
      ) : null}
    </>
  );
}
