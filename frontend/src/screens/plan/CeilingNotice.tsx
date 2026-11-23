// "More reads won't help" (planning frontend spec 5.2): shown only when more depth cannot reach
// the target.
import type { PlanResponse, PresetInfo } from '../../api/service';
import { GLOSSARY } from '../../domain/plan/glossary';
import { ceiling } from '../../domain/plan/results';
import { Term } from '../../ui/Term';

export function CeilingNotice({
  response,
  presets,
}: {
  response: PlanResponse;
  presets: readonly PresetInfo[];
}) {
  const notice = ceiling(response, presets);
  if (notice === null) return null;
  return (
    <section className="ceiling" aria-label="Ceiling">
      <p>
        <strong>{notice.title}</strong> <Term name="ceiling" definition={GLOSSARY.ceiling} />{' '}
        {notice.text}
      </p>
      {notice.guessNote ? <p>{notice.guessNote}</p> : null}
    </section>
  );
}
