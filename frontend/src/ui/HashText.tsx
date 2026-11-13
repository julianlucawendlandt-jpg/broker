// A long hash in short form; the full value on hover and in the copy button (spec 7.8).
import { useState } from 'react';

import { copyText } from './clipboard';

export const HASH_CHARS = 12;

export function HashText({ value }: { value: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <span className="row" style={{ gap: '0.4rem' }}>
      <code title={value}>{value.slice(0, HASH_CHARS)}</code>
      <button
        type="button"
        className="link"
        aria-label={`Copy ${value}`}
        title={value}
        onClick={() => void copyText(value).then(setCopied)}
      >
        {copied ? 'copied' : 'copy'}
      </button>
    </span>
  );
}
