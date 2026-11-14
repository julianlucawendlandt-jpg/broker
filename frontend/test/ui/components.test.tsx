import { language } from '@codemirror/language';
import { EditorView } from '@codemirror/view';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import type { RunStatus, TaskStatus } from '../../src/api/service';
import { PUBLISH_LABEL, type PublishState } from '../../src/domain/drafts';
import type { StageStatus } from '../../src/domain/jobProgress';
import { LABEL_ORDER } from '../../src/domain/verdicts';
import { LabelChip, PublishChip, StageChip, StatusChip } from '../../src/ui/chips';
import { CodeEditor, TAB_HINT, type CodeEditorProps } from '../../src/ui/CodeEditor';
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

  it('ProblemPanel shows a hint and the location as a link', async () => {
    const user = userEvent.setup();
    const location = { path: 'logic/features.star', line: 23, column: 12 };
    const onLocation = vi.fn();
    const error = Object.assign(problem(422, 'STARLARK_RUNTIME', 'failed'), { location });
    render(<ProblemPanel error={error} hint="Fix it." onLocation={onLocation} />);
    expect(screen.getByText('Fix it.')).toHaveClass('hint');
    await user.click(screen.getByRole('button', { name: 'logic/features.star:23:12' }));
    expect(onLocation).toHaveBeenCalledWith(location);
  });

  it('every publish state and stage status chip carries its text', () => {
    for (const [state, label] of Object.entries(PUBLISH_LABEL)) {
      const { unmount } = render(<PublishChip state={state as PublishState} />);
      expect(screen.getByText(label)).toHaveClass('chip');
      unmount();
    }
    const stages: [StageStatus, string][] = [
      ['WAITING', 'Waiting'],
      ['RUNNING', 'Running'],
      ['OK', 'OK'],
      ['FAILED', 'Failed'],
      ['SKIPPED', 'Skipped'],
    ];
    for (const [status, text] of stages) {
      const { unmount } = render(<StageChip status={status} />);
      expect(screen.getByText(text)).toHaveClass('chip');
      unmount();
    }
  });
});

describe('CodeEditor', () => {
  const TEXT = 'a: 1\nb: 2\nc: 3\n';
  const props = (over: Partial<CodeEditorProps> = {}): CodeEditorProps => ({
    path: 'adapter.yaml',
    text: TEXT,
    readOnly: false,
    onChange: () => undefined,
    onSave: () => undefined,
    ...over,
  });
  const viewOf = (path: string) => {
    const view = EditorView.findFromDOM(
      screen.getByRole('textbox', { name: `Editor for ${path}` }),
    );
    if (view === null) throw new Error(`no editor for ${path}`);
    return view;
  };

  it('is named by its file, reports typing but not a text set from outside, and saves on Mod-s', () => {
    const onChange = vi.fn();
    const onSave = vi.fn();
    const { rerender } = render(
      <CodeEditor {...props({ text: '', readOnly: true, onChange, onSave })} />,
    );
    expect(viewOf('adapter.yaml').state.readOnly).toBe(true);
    rerender(<CodeEditor {...props({ onChange, onSave })} />);
    const view = viewOf('adapter.yaml');
    expect([view.state.doc.toString(), view.state.readOnly]).toEqual([TEXT, false]);
    expect(onChange).not.toHaveBeenCalled();
    expect(screen.getByText(TAB_HINT)).toBeInTheDocument();

    view.dispatch({ changes: { from: 0, insert: 'x' } });
    expect(onChange).toHaveBeenCalledWith(`x${TEXT}`);
    view.contentDOM.dispatchEvent(
      new KeyboardEvent('keydown', { key: 's', ctrlKey: true, bubbles: true, cancelable: true }),
    );
    expect(onSave).toHaveBeenCalledTimes(1);
  });

  it('marks the lines of its markers and puts the cursor on a jump once per seq', () => {
    const { rerender } = render(
      <CodeEditor
        {...props({ markers: [{ line: 2, message: 'bad b' }], jump: { line: 3, seq: 1 } })}
      />,
    );
    const marked = document.querySelectorAll('.cm-problem-line');
    expect([...marked].map((l) => [l.textContent, l.getAttribute('title')])).toEqual([
      ['b: 2', 'bad b'],
    ]);
    const view = viewOf('adapter.yaml');
    const lineOfCursor = () => view.state.doc.lineAt(view.state.selection.main.head).number;
    expect(lineOfCursor()).toBe(3);

    view.dispatch({ selection: { anchor: 0 } });
    rerender(<CodeEditor {...props({ jump: { line: 3, seq: 1 } })} />);
    expect(lineOfCursor()).toBe(1); // the same jump is not applied again
    expect(document.querySelectorAll('.cm-problem-line')).toHaveLength(0);
    rerender(<CodeEditor {...props({ jump: { line: 99, seq: 2 } })} />);
    expect(lineOfCursor()).toBe(4); // clamped to the last line
  });

  it('reads adapter.yaml as YAML and a .star file as Starlark (Python mode)', () => {
    const { unmount } = render(<CodeEditor {...props()} />);
    expect(viewOf('adapter.yaml').state.facet(language)?.name).toBe('yaml');
    unmount();
    render(<CodeEditor {...props({ path: 'logic/a.star', text: 'def f(x):\n    return x\n' })} />);
    expect(viewOf('logic/a.star').state.facet(language)?.name).toBe('python');
  });
});
