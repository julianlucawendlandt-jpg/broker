import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import type { RunStatus, TaskStatus } from '../../src/api/service';
import { LABEL_ORDER } from '../../src/domain/verdicts';
import { LabelChip, StatusChip } from '../../src/ui/chips';
import { ConfirmDialog } from '../../src/ui/ConfirmDialog';
import { DataTable } from '../../src/ui/DataTable';
import { HashText } from '../../src/ui/HashText';
import { ProblemPanel } from '../../src/ui/ProblemPanel';
import { problem } from '../fake-service';

const RUN_STATUSES: RunStatus[] = ['QUEUED', 'RUNNING', 'SUCCEEDED', 'FAILED', 'CANCELLED'];
const TASK_STATUSES: TaskStatus[] = ['RAN', 'SKIPPED', 'FAILED'];

describe('shared components', () => {
  it('UI-01 ProblemPanel lists every problem, shows the code, and copies the details', async () => {
    const user = userEvent.setup();
    const error = Object.assign(problem(422, 'MANIFEST_INVALID', 'the manifest is invalid'), {
      problems: ['first', 'second', 'third'],
    });
    render(<ProblemPanel error={error} />);
    const panel = screen.getByRole('alert');
    expect(within(panel).getAllByRole('listitem')).toHaveLength(3);
    expect(within(panel).getByText('MANIFEST_INVALID', { selector: 'small' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Copy details' }));
    const copied = await navigator.clipboard.readText();
    expect(copied).toContain('MANIFEST_INVALID');
    expect(copied).toContain(error.title);
    for (const p of error.problems) expect(copied).toContain(`- ${p}`);
    expect(await screen.findByText('Copied')).toBeInTheDocument();
  });

  it('UI-02 every status and label chip carries its text', () => {
    for (const status of [...RUN_STATUSES, ...TASK_STATUSES]) {
      const { unmount } = render(<StatusChip status={status} />);
      expect(screen.getByText(status)).toHaveClass('chip');
      unmount();
    }
    for (const label of LABEL_ORDER) {
      const { unmount } = render(<LabelChip label={label} />);
      expect(screen.getByText(label)).toHaveClass('chip');
      unmount();
    }
  });

  it('UI-03 DataTable sorts numbers with compareCells and shows ∞', async () => {
    const user = userEvent.setup();
    const rows = [{ g: 2 }, { g: Infinity }, { g: null }, { g: -1 }, { g: NaN }];
    render(<DataTable columns={['g']} rows={rows} />);
    const column = () => screen.getAllByRole('cell').map((c) => c.textContent);
    expect(column()).toEqual(['2', '∞', '—', '-1', 'NaN']);

    await user.click(screen.getByRole('button', { name: 'g' }));
    expect(column()).toEqual(['-1', '2', '∞', 'NaN', '—']);
    expect(screen.getAllByRole('cell')[2]).toHaveAttribute('title', 'Infinity');
    expect(screen.getAllByRole('cell')[0]).toHaveClass('num');

    await user.type(screen.getByRole('searchbox', { name: 'Filter rows' }), '∞');
    expect(column()).toEqual(['∞']);
  });

  it('HashText shows 12 characters and copies the whole value', async () => {
    const user = userEvent.setup();
    const value = 'a'.repeat(12) + 'b'.repeat(20);
    render(<HashText value={value} />);
    expect(screen.getByText('a'.repeat(12))).toHaveAttribute('title', value);
    await user.click(screen.getByRole('button', { name: `Copy ${value}` }));
    expect(await navigator.clipboard.readText()).toBe(value);
  });

  it('ConfirmDialog focuses Cancel, keeps focus inside, and closes on Escape', async () => {
    const user = userEvent.setup();
    const calls: string[] = [];
    render(
      <ConfirmDialog
        title="Delete dataset"
        body="Really?"
        confirmLabel="Delete"
        onConfirm={() => calls.push('confirm')}
        onCancel={() => calls.push('cancel')}
      />,
    );
    expect(screen.getByRole('dialog', { name: 'Delete dataset' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus();
    await user.tab();
    expect(screen.getByRole('button', { name: 'Delete' })).toHaveFocus();
    await user.tab();
    expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus();
    await user.keyboard('{Escape}');
    await user.click(screen.getByRole('button', { name: 'Delete' }));
    expect(calls).toEqual(['cancel', 'confirm']);
  });
});
