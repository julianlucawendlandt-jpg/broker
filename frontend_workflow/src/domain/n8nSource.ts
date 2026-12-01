// The "Connect an n8n workflow" form: its fields, their checks, and the POST /sources body they
// make (the n8n connector's config, src/sources/n8n.py). Also how a pull reads in a sentence.
import type { CreateSource, Pull } from '../api/client';

export type VersionMode = 'fingerprint' | 'workflow_version' | 'field';

export interface N8nForm {
  name: string;
  baseUrl: string;
  apiKey: string;
  workflowId: string;
  resultNode: string;
  inputNode: string;
  caseField: string;
  runFields: string; // comma-separated
  successField: string;
  stageFields: string; // comma-separated
  version: VersionMode;
  versionField: string;
  trajectory: boolean;
  outcomeNodes: string; // comma-separated
  excludeFields: string; // comma-separated
}

/** The node and field names of the testbed workflows (examples/n8n); every one is editable. */
export const N8N_DEFAULTS: N8nForm = {
  name: '',
  baseUrl: '',
  apiKey: '',
  workflowId: '',
  resultNode: 'Result',
  inputNode: 'Case Input',
  caseField: 'case_id',
  runFields: 'run_id, repeat',
  successField: 'success',
  stageFields: 'failed_stage, outcome',
  version: 'fingerprint',
  versionField: '',
  trajectory: true,
  outcomeNodes: 'Result',
  excludeFields: 'success, failed_stage, outcome',
};

/** "a, b ,,c" -> ["a", "b", "c"]. */
export function names(text: string): string[] {
  return text
    .split(',')
    .map((s) => s.trim())
    .filter((s) => s !== '');
}

/** What is missing or wrong, one sentence each; empty when the form can be sent. */
export function formProblems(f: N8nForm): string[] {
  const problems: string[] = [];
  const required: [string, string][] = [
    [f.name, 'a name'],
    [f.baseUrl, 'the address of n8n'],
    [f.apiKey, 'the API key'],
    [f.workflowId, 'the workflow id'],
    [f.resultNode, 'the result node'],
    [f.caseField, 'the case field'],
    [f.successField, 'the success field'],
  ];
  for (const [value, what] of required) if (value.trim() === '') problems.push(`Enter ${what}.`);
  const url = f.baseUrl.trim();
  if (url !== '' && !/^https?:\/\/[^/\s]+/.test(url)) {
    problems.push('The address of n8n starts with https:// (or http://).');
  }
  if (names(f.runFields).length === 0) problems.push('Enter at least one run field.');
  if (f.version === 'field' && f.versionField.trim() === '') {
    problems.push('Enter the field that holds the version.');
  }
  if (f.trajectory && f.inputNode.trim() === '') {
    problems.push('Steps need the input node: the case attributes come from it.');
  }
  return problems;
}

/** The POST /sources body of a valid form. */
export function sourceBody(f: N8nForm): CreateSource {
  const config: Record<string, unknown> = {
    base_url: f.baseUrl.trim(),
    workflow_id: f.workflowId.trim(),
    result_node: f.resultNode.trim(),
    case: f.caseField.trim(),
    run: names(f.runFields),
    success: f.successField.trim(),
    stage: names(f.stageFields),
    version: f.version === 'field' ? { field: f.versionField.trim() } : f.version,
    trajectory: f.trajectory,
  };
  if (f.inputNode.trim() !== '') config.input_node = f.inputNode.trim();
  if (f.trajectory) {
    config.outcome_nodes = names(f.outcomeNodes);
    config.exclude_fields = names(f.excludeFields);
  }
  return { name: f.name.trim(), connector: 'n8n', secret: f.apiKey, config };
}

export const PULL_ACTIVE = new Set<Pull['status']>(['QUEUED', 'RUNNING']);

/** A pull in one sentence: its state, and for a finished one what it brought. */
export function pullSummary(p: Pull): string {
  if (p.status === 'QUEUED') return 'Waiting to start…';
  if (p.status === 'RUNNING') return 'Pulling…';
  if (p.status === 'FAILED') return `Failed: ${p.error?.detail ?? p.error?.title ?? 'unknown error'}`;
  const s = p.stats ?? {};
  const total = s.records === undefined ? '' : ` ${s.records.toLocaleString()} runs in total.`;
  if (p.unchanged) return `No new executions.${total}`;
  const fresh = s.new === undefined ? 'Pulled.' : `${s.new.toLocaleString()} new executions.`;
  const waiting = s.pending ? ` ${s.pending} still running in n8n, pulled next time.` : '';
  return `${fresh}${total}${waiting}`;
}
