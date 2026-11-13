// Status and verdict chips (spec 7.8): a coloured dot plus the text, never colour alone.
import type { RunStatus, TaskStatus, VerdictLabel } from '../api/service';
import { labelTone, type Tone } from '../domain/verdicts';

type ChipTone = Tone | 'active';

const STATUS_TONES: Record<RunStatus | TaskStatus, ChipTone> = {
  QUEUED: 'neutral',
  RUNNING: 'active',
  SUCCEEDED: 'good',
  FAILED: 'critical',
  CANCELLED: 'muted',
  RAN: 'good',
  SKIPPED: 'muted',
};

function Chip({ tone, text, title }: { tone: ChipTone; text: string; title?: string }) {
  return (
    <span className={`chip tone-${tone}`} title={title}>
      {text}
    </span>
  );
}

export function StatusChip({ status }: { status: RunStatus | TaskStatus }) {
  return <Chip tone={STATUS_TONES[status]} text={status} />;
}

export function LabelChip({ label }: { label: VerdictLabel }) {
  return <Chip tone={labelTone(label)} text={label} />;
}

/** A neutral chip with an explanation on hover (verdict modifiers). */
export function InfoChip({ text, title }: { text: string; title: string }) {
  return <Chip tone="neutral" text={text} title={title} />;
}
