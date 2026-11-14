// The code editor of the adapter builder (builder spec 3, 7.5, 8): CodeMirror 6 with YAML or
// Starlark (CodeMirror's Python mode) highlighting by extension. The only file that imports
// CodeMirror (SB-04).
import { defaultKeymap, history, historyKeymap, indentWithTab } from '@codemirror/commands';
import { yaml } from '@codemirror/lang-yaml';
import {
  bracketMatching,
  defaultHighlightStyle,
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
import { useEffect, useRef } from 'react';

/** A problem at a 1-based line of the open file. */
export interface Marker {
  line: number;
  message: string;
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
  jump?: Jump | null;
}

export const TAB_HINT = 'Tab indents. To leave the editor, press Esc, then Tab.';

const NO_MARKERS: readonly Marker[] = [];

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
          syntaxHighlighting(defaultHighlightStyle, { fallback: true }),
          language(path),
          editable.current.of(EditorState.readOnly.of(true)),
          markerField,
          markerLines,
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
