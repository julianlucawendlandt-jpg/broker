// Import zip (builder spec 7.2, 7.3): an exported adapter becomes a new draft, which opens.
import { useState } from 'react';
import { useNavigate } from 'react-router';

import { useImportAdapter } from '../../state/builder-hooks';
import { UploadProgress } from '../../ui/feedback';
import { ProblemPanel } from '../../ui/ProblemPanel';
import { draftPath } from '../common';

export function ImportZip() {
  const importAdapter = useImportAdapter();
  const navigate = useNavigate();
  const [sent, setSent] = useState<[number, number] | null>(null);

  function choose(zip: File | undefined) {
    if (zip === undefined) return;
    setSent(null);
    importAdapter.mutate(
      { zip, onProgress: (done, total) => setSent([done, total]) },
      { onSuccess: (draft) => void navigate(draftPath(draft.id)) },
    );
  }

  return (
    <div className="stack">
      <label className="button">
        {importAdapter.isPending ? 'Importing…' : 'Import zip'}
        <input
          type="file"
          accept=".zip,application/zip"
          className="visually-hidden"
          disabled={importAdapter.isPending}
          onChange={(e) => {
            choose(e.target.files?.[0]);
            e.target.value = ''; // the same file can be chosen again
          }}
        />
      </label>
      {importAdapter.isPending && sent ? <UploadProgress sent={sent[0]} total={sent[1]} /> : null}
      {importAdapter.isError ? <ProblemPanel error={importAdapter.error} /> : null}
    </div>
  );
}
