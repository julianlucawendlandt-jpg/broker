// The answer in one sentence, with the smallest detectable effect and the variants needed
// (planning frontend spec 5.1).
import type { PlanResponse } from '../../api/service';
import { GLOSSARY } from '../../domain/plan/glossary';
import { headline } from '../../domain/plan/results';
import { Term } from '../../ui/Term';

export function PlanHeadline({ response }: { response: PlanResponse }) {
  const { sentence, mde, variants } = headline(response);
  return (
    <section className="plan-headline" aria-label="Answer">
      <p className="plan-sentence">{sentence}</p>
      <p>
        {mde} <Term name="smallest detectable effect" definition={GLOSSARY.mde} />
      </p>
      <p>{variants}</p>
    </section>
  );
}
