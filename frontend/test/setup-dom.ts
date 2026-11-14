// Setup of the jsdom project: jest-dom matchers, cleanup after each test, and a stand-in for
// react-vega (jsdom cannot lay out Vega's SVG); the stand-in exposes the spec it was given.
import '@testing-library/jest-dom/vitest';
import { cleanup, configure } from '@testing-library/react';
import { createElement, type HTMLAttributes } from 'react';
import { afterEach, vi } from 'vitest';

vi.mock('react-vega', () => ({
  VegaEmbed: ({
    spec,
    options: _,
    ...rest
  }: HTMLAttributes<HTMLDivElement> & { spec: unknown; options?: unknown }) =>
    createElement('div', { ...rest, 'data-testid': 'vega', 'data-spec': JSON.stringify(spec) }),
}));

// jsdom does no layout: CodeMirror measures text ranges when it scrolls to a line.
Range.prototype.getClientRects = () => [] as unknown as DOMRectList;
Range.prototype.getBoundingClientRect = () => new DOMRect();

// findBy… and waitFor wait up to 3 s: the preview alone waits 400 ms before it asks.
configure({ asyncUtilTimeout: 3000 });

afterEach(() => {
  cleanup();
  try {
    sessionStorage.clear();
  } catch {
    // no storage in this environment
  }
});
