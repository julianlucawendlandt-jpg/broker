// Problems of a draft as the builder shows them (builder spec 7.6–7.8, 8): each with what to do
// about it and, when the server knows where it lies, a link to that line.
import type { Problem, SourceLocation } from '../../api/service';
import { problemHint } from '../../domain/validation';
import { ProblemPanel } from '../../ui/ProblemPanel';

/** Opens the file of a location at its line. */
export type OnLocation = (location: SourceLocation) => void;

export function ProblemList({
  problems,
  onLocation,
}: {
  problems: readonly Problem[];
  onLocation: OnLocation;
}) {
  return (
    <>
      {problems.map((p, i) => (
        <ProblemPanel key={i} error={p} hint={problemHint(p.code)} onLocation={onLocation} />
      ))}
    </>
  );
}
