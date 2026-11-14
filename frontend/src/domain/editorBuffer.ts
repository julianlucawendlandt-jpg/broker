// The autosave state of one open file (builder spec 5.7): the text the user sees, the text
// the server has, and the save in flight.
import type { ApiError } from '../api/service';

export interface Buffer {
  saved: string | null; // what the server has; null until the file is loaded
  text: string; // what the editor shows
  inflight: string | null; // the text of the save under way
  error: ApiError | null; // why the last save failed
}

export type BufferEvent =
  | { type: 'LOADED'; text: string }
  | { type: 'EDIT'; text: string }
  | { type: 'SAVE_STARTED' }
  | { type: 'SAVE_OK'; sent: string }
  | { type: 'SAVE_FAILED'; error: ApiError };

export type BufferStatus = 'LOADING' | 'SAVING' | 'ERROR' | 'UNSAVED' | 'SAVED';

export const EMPTY_BUFFER: Buffer = { saved: null, text: '', inflight: null, error: null };

export function bufferReducer(b: Buffer, e: BufferEvent): Buffer {
  switch (e.type) {
    case 'LOADED':
      return { saved: e.text, text: e.text, inflight: null, error: null };
    case 'EDIT':
      return { ...b, text: e.text };
    case 'SAVE_STARTED':
      return { ...b, inflight: b.text };
    case 'SAVE_OK': // an edit made during the save stays unsaved
      return { ...b, saved: e.sent, inflight: null, error: null };
    case 'SAVE_FAILED':
      return { ...b, inflight: null, error: e.error };
  }
}

/** A failed save shows as ERROR until a save succeeds or the text is back to the saved one. */
export function bufferStatus(b: Buffer): BufferStatus {
  if (b.saved === null) return 'LOADING';
  if (b.inflight !== null) return 'SAVING';
  if (b.text === b.saved) return 'SAVED';
  return b.error === null ? 'UNSAVED' : 'ERROR';
}

/** Whether a save should start: loaded, changed, and no save under way. */
export function needsSave(b: Buffer): boolean {
  return b.saved !== null && b.text !== b.saved && b.inflight === null;
}
