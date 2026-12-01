import { describe, expect, it } from 'vitest';
import type { Pull } from '../../src/api/client';
import {
  N8N_DEFAULTS,
  formProblems,
  names,
  pullSummary,
  sourceBody,
  type N8nForm,
} from '../../src/domain/n8nSource';

const FILLED: N8nForm = {
  ...N8N_DEFAULTS,
  name: ' invoice agent ',
  baseUrl: 'https://n8n.example.com',
  apiKey: 'k',
  workflowId: 'W1',
};

function pull(fields: Partial<Pull>): Pull {
  return {
    id: 'pull_1',
    source_id: 'src_1',
    status: 'SUCCEEDED',
    new_lineage: false,
    parent_snapshot_id: null,
    snapshot_id: 'snap_1',
    unchanged: false,
    stats: null,
    error: null,
    created_at: '2026-12-01T10:00:00Z',
    started_at: null,
    finished_at: null,
    ...fields,
  };
}

describe('the n8n form', () => {
  it('splits comma lists', () => {
    expect(names(' a, b ,,c ')).toEqual(['a', 'b', 'c']);
    expect(names('')).toEqual([]);
  });

  it('the defaults need only the connection', () => {
    expect(formProblems(N8N_DEFAULTS)).toEqual([
      'Enter a name.',
      'Enter the address of n8n.',
      'Enter the API key.',
      'Enter the workflow id.',
    ]);
    expect(formProblems(FILLED)).toEqual([]);
  });

  it('names what else is wrong', () => {
    expect(
      formProblems({ ...FILLED, baseUrl: 'n8n.local', runFields: ' , ', version: 'field' }),
    ).toEqual([
      'The address of n8n starts with https:// (or http://).',
      'Enter at least one run field.',
      'Enter the field that holds the version.',
    ]);
    expect(formProblems({ ...FILLED, inputNode: '' })).toEqual([
      'Steps need the input node: the case attributes come from it.',
    ]);
    expect(formProblems({ ...FILLED, inputNode: '', trajectory: false })).toEqual([]);
  });

  it('makes the connector config of examples/n8n', () => {
    expect(sourceBody(FILLED)).toEqual({
      name: 'invoice agent',
      connector: 'n8n',
      secret: 'k',
      config: {
        base_url: 'https://n8n.example.com',
        workflow_id: 'W1',
        result_node: 'Result',
        input_node: 'Case Input',
        case: 'case_id',
        run: ['run_id', 'repeat'],
        success: 'success',
        stage: ['failed_stage', 'outcome'],
        version: 'fingerprint',
        trajectory: true,
        outcome_nodes: ['Result'],
        exclude_fields: ['success', 'failed_stage', 'outcome'],
      },
    });
  });

  it('leaves out what does not apply', () => {
    const config = sourceBody({
      ...FILLED,
      inputNode: ' ',
      trajectory: false,
      version: 'field',
      versionField: 'agent_version',
    }).config;
    expect(config.version).toEqual({ field: 'agent_version' });
    expect(config).not.toHaveProperty('input_node');
    expect(config).not.toHaveProperty('outcome_nodes');
    expect(config).not.toHaveProperty('exclude_fields');
  });
});

describe('pullSummary', () => {
  it('reads each state', () => {
    expect(pullSummary(pull({ status: 'QUEUED' }))).toBe('Waiting to start…');
    expect(pullSummary(pull({ status: 'RUNNING' }))).toBe('Pulling…');
    expect(
      pullSummary(
        pull({
          status: 'FAILED',
          error: { type: 'about:blank', title: 'Upstream error', status: 502, code: 'UPSTREAM_ERROR', detail: 'GET …: HTTP 401', problems: [], location: null },
        }),
      ),
    ).toBe('Failed: GET …: HTTP 401');
    expect(pullSummary(pull({ stats: { new: 12, pending: 2, skipped: 0, records: 720 } }))).toBe(
      '12 new executions. 720 runs in total. 2 still running in n8n, pulled next time.',
    );
    expect(pullSummary(pull({ unchanged: true, stats: { new: 0, pending: 0, records: 720 } }))).toBe(
      'No new executions. 720 runs in total.',
    );
  });
});
