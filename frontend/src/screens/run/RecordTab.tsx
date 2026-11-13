// The record tab (spec 7.7): run.json as a tree, and its download.
import type { RunStatus } from '../../api/service';
import { useRunRecord } from '../../state/hooks';
import { downloadText } from '../../ui/download';
import { Skeleton } from '../../ui/feedback';
import { JsonTree } from '../../ui/JsonTree';
import { ProblemPanel } from '../../ui/ProblemPanel';

export function RecordTab({ runId, status }: { runId: string; status: RunStatus }) {
  const record = useRunRecord(runId, status);
  if (record.isError) return <ProblemPanel error={record.error} />;
  if (record.data === undefined) return <Skeleton height="1.4rem" lines={6} />;
  const data: unknown = record.data;
  return (
    <section className="section">
      <div className="row spread">
        <h2 style={{ margin: 0 }}>run.json</h2>
        <button
          type="button"
          onClick={() =>
            downloadText('run.json', `${JSON.stringify(data, null, 2)}\n`, 'application/json')
          }
        >
          Download run.json
        </button>
      </div>
      <JsonTree value={data} />
    </section>
  );
}
