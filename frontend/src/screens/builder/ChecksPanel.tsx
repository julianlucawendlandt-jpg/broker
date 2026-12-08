// The Checks panel (builder spec 7.6): the fast checks of the saved files, run by every save.
import type { Problem } from '../../api/service';
import { ProblemList, type OnLocation } from '../problems';

export const NO_PROBLEMS = 'No problems in the saved files';
export const FOR_SAVED_TEXT = 'For the saved text: the open file has unsaved changes.';

export function ChecksPanel({
  problems,
  unsaved,
  onLocation,
}: {
  problems: readonly Problem[];
  unsaved: boolean;
  onLocation: OnLocation;
}) {
  return (
    <>
      {unsaved ? <p className="note">{FOR_SAVED_TEXT}</p> : null}
      {problems.length === 0 ? (
        <p className="muted">{NO_PROBLEMS}</p>
      ) : (
        <ProblemList problems={problems} onLocation={onLocation} />
      )}
    </>
  );
}
