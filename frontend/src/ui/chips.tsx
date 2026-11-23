// Status and verdict chips (spec 7.8, builder spec 7.2, 8): a coloured dot plus the text,
// never colour alone.
import type { AdapterInfo, RunStatus, TaskStatus, VerdictLabel } from '../api/service';
import { PUBLISH_LABEL, type PublishState } from '../domain/drafts';
import type { StageStatus } from '../domain/jobProgress';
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

/** A verdict label; `tone` overrides the label's own (one verdict's tone, see verdictTone). */
export function LabelChip({ label, tone }: { label: VerdictLabel; tone?: Tone }) {
  return <Chip tone={tone ?? labelTone(label)} text={label} />;
}

/** A neutral chip with an explanation on hover (verdict modifiers). */
export function InfoChip({ text, title }: { text: string; title: string }) {
  return <Chip tone="neutral" text={text} title={title} />;
}

const PUBLISH_TONES: Record<PublishState, ChipTone> = {
  READY: 'good',
  NEVER_VALIDATED: 'neutral',
  STALE: 'warning',
  FAILED: 'critical',
  HAS_PROBLEMS: 'critical',
};

/** Whether a draft can be published (builder spec 7.2). */
export function PublishChip({ state }: { state: PublishState }) {
  return <Chip tone={PUBLISH_TONES[state]} text={PUBLISH_LABEL[state]} />;
}

const KIND_TITLES: Record<AdapterInfo['kind'], string> = {
  builtin: 'Part of the service',
  stored: 'Published from a draft',
};

export function KindChip({ kind }: { kind: AdapterInfo['kind'] }) {
  return <Chip tone="neutral" text={kind} title={KIND_TITLES[kind]} />;
}

const STAGE_CHIPS: Record<StageStatus, { tone: ChipTone; text: string }> = {
  WAITING: { tone: 'muted', text: 'Waiting' },
  RUNNING: { tone: 'active', text: 'Running' },
  OK: { tone: 'good', text: 'OK' },
  FAILED: { tone: 'critical', text: 'Failed' },
  SKIPPED: { tone: 'muted', text: 'Skipped' },
};

/** A validation stage's status as text (builder spec 8). */
export function StageChip({ status }: { status: StageStatus }) {
  return <Chip {...STAGE_CHIPS[status]} />;
}

/** A conformance check's outcome. */
export function CheckChip({ passed }: { passed: boolean }) {
  return passed ? <Chip tone="good" text="Passed" /> : <Chip tone="critical" text="Failed" />;
}

/** A value from a placeholder preset (planning frontend spec W-3). */
export function GuessChip() {
  return <Chip tone="warning" text="guess" title="A placeholder value, not a measurement" />;
}

/**
 * Where a plan's assumption comes from (planning frontend spec 5.4). In secondary text, not the
 * neutral tone: small text in that tone is below 4.5:1 contrast (FE-20).
 */
export function SourceChip({ text }: { text: string }) {
  return <span className="chip tone-source">{text}</span>;
}

/** Marks a result of content that has changed since. */
export function StaleChip({ title }: { title: string }) {
  return <Chip tone="warning" text="Stale" title={title} />;
}
