// Labelled values as a definition list (builder spec 7.7, 7.8).
import { Fragment } from 'react';

import type { Fact } from '../domain/validation';

export function Facts({ facts }: { facts: readonly Fact[] }) {
  return (
    <dl className="facts">
      {facts.map(({ label, value }) => (
        <Fragment key={label}>
          <dt>{label}</dt>
          <dd>{value}</dd>
        </Fragment>
      ))}
    </dl>
  );
}
