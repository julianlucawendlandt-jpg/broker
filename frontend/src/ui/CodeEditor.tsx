// The code editor of the adapter builder (builder spec 3, 7.5, 8): CodeMirror 6 with YAML or
// Starlark (CodeMirror's Python mode) highlighting by extension. The only file that imports
// CodeMirror (SB-04).
import { defaultKeymap, history, historyKeymap, indentWithTab } from '@codemirror/commands';
import { yaml } from '@codemirror/lang-yaml';
import {
  bracketMatching,
  HighlightStyle,
  indentOnInput,
  StreamLanguage,
  syntaxHighlighting,
} from '@codemirror/language';
import { python } from '@codemirror/legacy-modes/mode/python';
import { highlightSelectionMatches, searchKeymap } from '@codemirror/search';
import {
  Annotation,
  Compartment,
  EditorState,
  StateEffect,
  StateField,
  Transaction,
} from '@codemirror/state';
import {
  Decoration,
  drawSelection,
  EditorView,
  highlightActiveLine,
  highlightActiveLineGutter,
  keymap,
  lineNumbers,
} from '@codemirror/view';
import { tags as t } from '@lezer/highlight';
import { useEffect, useRef } from 'react';

/**
 * Token colours as CSS variables (--syn-* in app/styles.css), so one style serves the light and
 * the dark scheme.
 */
const highlightStyle = HighlightStyle.define([
  {
    tag: [t.keyword, t.controlKeyword, t.moduleKeyword, t.definitionKeyword],
    color: 'var(--syn-keyword)',
    fontWeight: '500',
  },
  { tag: [t.string, t.special(t.string), t.regexp], color: 'var(--syn-string)' },
  { tag: [t.number, t.bool, t.null, t.atom], color: 'var(--syn-number)' },
  {
    tag: [t.comment, t.lineComment, t.blockComment],
    color: 'var(--syn-comment)',
    fontStyle: 'italic',
  },
  { tag: [t.propertyName, t.attributeName], color: 'var(--syn-name)' },
  {
    tag: [t.function(t.variableName), t.function(t.propertyName), t.definition(t.variableName)],
    color: 'var(--syn-name)',
  },
  { tag: [t.typeName, t.className, t.namespace], color: 'var(--syn-type)' },
  { tag: [t.operator, t.punctuation, t.separator, t.meta], color: 'var(--syn-operator)' },
  { tag: t.invalid, color: 'var(--critical)' },
]);

/** A problem at a 1-based line of the open file. */
export interface Marker {
  line: number;
  message: string;
}

/** 1-based lines `line`..`end` that cannot be typed in, and why (shown on hover). */
export interface LockedLines {
  line: number;
  end: number;
  title: string;
}

/** A request to put the cursor on a 1-based line, applied once per `seq` (never reused). */
export interface Jump {
  line: number;
  seq: number;
}

export interface CodeEditorProps {
  path: string;
  text: string;
  /** While the file loads: nothing can be typed. */
  readOnly: boolean;
  onChange: (text: string) => void;
  /** Ctrl/Cmd+S. */
  onSave: () => void;
  markers?: readonly Marker[];
  locked?: readonly LockedLines[];
  jump?: Jump | null;
}

export const TAB_HINT = 'Tab indents. To leave the editor, press Esc, then Tab.';

const NO_MARKERS: readonly Marker[] = [];
const NO_LOCKS: readonly LockedLines[] = [];

/** A text set from outside (the file as read): not an edit of the user. */
const external = Annotation.define<boolean>();

const setMarkers = StateEffect.define<readonly Marker[]>();

const markerField = StateField.define<readonly Marker[]>({
  create: () => NO_MARKERS,
  update: (markers, tr) => tr.effects.reduce((m, e) => (e.is(setMarkers) ? e.value : m), markers),
});

/** The marked lines, recomputed whenever the markers or the text change. */
const markerLines = EditorView.decorations.compute([markerField, 'doc'], (state) => {
  const { doc } = state;
  const ranges = state
    .field(markerField)
    .filter((m) => m.line >= 1 && m.line <= doc.lines)
    .map((m) =>
      Decoration.line({ class: 'cm-problem-line', attributes: { title: m.message } }).range(
        doc.line(m.line).from,
      ),
    );
  return Decoration.set(ranges, true);
});

const setLocked = StateEffect.define<readonly LockedLines[]>();

const lockedField = StateField.define<readonly LockedLines[]>({
  create: () => NO_LOCKS,
  update: (locks, tr) => tr.effects.reduce((l, e) => (e.is(setLocked) ? e.value : l), locks),
});

/** The locked character ranges of a state, whole lines from the start of the first. */
function lockedRanges(state: EditorState): { from: number; to: number; title: string }[] {
  const { doc } = state;
  return state
    .field(lockedField)
    .filter((l) => l.line >= 1 && l.line <= l.end && l.end <= doc.lines)
    .map((l) => ({ from: doc.line(l.line).from, to: doc.line(l.end).to, title: l.title }));
}

const lockedLines = EditorView.decorations.compute([lockedField, 'doc'], (state) => {
  const { doc } = state;
  const marks = lockedRanges(state).flatMap(({ from, to, title }) => {
    const deco = Decoration.line({ class: 'cm-locked-line', attributes: { title } });
    const out = [];
    for (let n = doc.lineAt(from).number; n <= doc.lineAt(to).number; n += 1) {
      out.push(deco.range(doc.line(n).from));
    }
    return out;
  });
  return Decoration.set(marks, true);
});

/**
 * Drops a typed change inside locked lines: one that replaces any of their text, or inserts
 * strictly inside them (inserting at their start or end adds a line before or after them).
 */
const lockFilter = EditorState.transactionFilter.of((tr) => {
  if (!tr.docChanged || tr.annotation(external) === true) return tr;
  const ranges = lockedRanges(tr.startState);
  let blocked = false;
  tr.changes.iterChangedRanges((fromA, toA) => {
    blocked ||= ranges.some(({ from, to }) =>
      fromA === toA ? from < fromA && fromA < to : fromA < to && toA > from,
    );
  });
  return blocked ? [] : tr;
});

function language(path: string) {
  return path.endsWith('.star') ? StreamLanguage.define(python) : yaml();
}

export function CodeEditor({
  path,
  text,
  readOnly,
  onChange,
  onSave,
  markers = NO_MARKERS,
  locked = NO_LOCKS,
  jump = null,
}: CodeEditorProps) {
  const host = useRef<HTMLDivElement>(null);
  const view = useRef<EditorView | null>(null);
  const editable = useRef(new Compartment());
  const handlers = useRef({ onChange, onSave });
  const jumped = useRef<number | null>(null);

  useEffect(() => {
    handlers.current = { onChange, onSave };
  }, [onChange, onSave]);

  useEffect(() => {
    if (host.current === null) return;
    const created = new EditorView({
      parent: host.current,
      state: EditorState.create({
        extensions: [
          lineNumbers(),
          highlightActiveLineGutter(),
          history(),
          drawSelection(),
          indentOnInput(),
          bracketMatching(),
          highlightActiveLine(),
          highlightSelectionMatches(),
          syntaxHighlighting(highlightStyle),
          language(path),
          editable.current.of(EditorState.readOnly.of(true)),
          markerField,
          markerLines,
          lockedField,
          lockedLines,
          lockFilter,
          EditorView.contentAttributes.of({ 'aria-label': `Editor for ${path}` }),
          keymap.of([
            {
              key: 'Mod-s',
              preventDefault: true,
              run: () => {
                handlers.current.onSave();
                return true;
              },
            },
            ...defaultKeymap,
            ...historyKeymap,
            ...searchKeymap,
            indentWithTab,
          ]),
          EditorView.updateListener.of((update) => {
            const typed = update.transactions.some((tr) => tr.annotation(external) !== true);
            if (update.docChanged && typed) handlers.current.onChange(update.state.doc.toString());
          }),
        ],
      }),
    });
    view.current = created;
    return () => {
      created.destroy();
      view.current = null;
    };
  }, [path]);

  // Effects run in order: the text first, so a jump finds its line.
  useEffect(() => {
    const v = view.current;
    if (v === null || v.state.doc.toString() === text) return;
    v.dispatch({
      changes: { from: 0, to: v.state.doc.length, insert: text },
      annotations: [external.of(true), Transaction.addToHistory.of(false)],
    });
  }, [text, path]);

  useEffect(() => {
    view.current?.dispatch({
      effects: editable.current.reconfigure([
        EditorState.readOnly.of(readOnly),
        EditorView.editable.of(!readOnly),
      ]),
    });
  }, [readOnly, path]);

  useEffect(() => {
    view.current?.dispatch({ effects: setMarkers.of(markers) });
  }, [markers, path]);

  useEffect(() => {
    view.current?.dispatch({ effects: setLocked.of(locked) });
  }, [locked, path]);

  useEffect(() => {
    const v = view.current;
    if (v === null || jump === null || readOnly || jumped.current === jump.seq) return;
    jumped.current = jump.seq;
    const line = v.state.doc.line(Math.min(Math.max(jump.line, 1), v.state.doc.lines));
    v.dispatch({
      selection: { anchor: line.from },
      effects: EditorView.scrollIntoView(line.from, { y: 'center' }),
    });
    v.focus();
  }, [jump, readOnly, path]);

  return (
    <div className="code-editor">
      <div ref={host} />
      <p className="note">{TAB_HINT}</p>
    </div>
  );
}
