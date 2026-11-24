// The Vega-Lite config of the app's charts, light and dark (spec 7.8 `Chart`). The surfaces and
// text are those of src/app/styles.css; the categorical hues keep a fixed order, each readable
// on its surface; grid and axes recede, lines are 2px.
import type { Config } from 'vega-lite';

export type Theme = 'light' | 'dark';

interface Tokens {
  surface: string;
  text: string;
  textSecondary: string;
  grid: string;
  domain: string;
  categorical: string[];
  /** The part of the sequential scheme used for ordered fields (light ends are too faint). */
  sequentialExtent: [number, number];
}

const TOKENS: Record<Theme, Tokens> = {
  light: {
    surface: '#fbf8f0',
    text: '#1a1915',
    textSecondary: '#4a4639',
    grid: '#e6dfcc',
    domain: '#b3a78a',
    categorical: [
      '#0d5f4e',
      '#d63f1a',
      '#c58a00',
      '#3652b8',
      '#a8386f',
      '#6b8e23',
      '#7b5a3b',
      '#1b8fa3',
    ],
    sequentialExtent: [0.55, 1],
  },
  dark: {
    surface: '#121918',
    text: '#e8eee6',
    textSecondary: '#b4c1b8',
    grid: '#222d29',
    domain: '#4a5b53',
    categorical: [
      '#4fd8a4',
      '#ff6a3d',
      '#ffc233',
      '#7c9cff',
      '#f07ab0',
      '#a6d44a',
      '#c9a074',
      '#4cc9e0',
    ],
    sequentialExtent: [0.45, 1],
  },
};

const FONT = '"IBM Plex Sans", "Segoe UI", system-ui, sans-serif';

function config(t: Tokens): Config {
  const axis: Config['axis'] = {
    domainColor: t.domain,
    gridColor: t.grid,
    tickColor: t.domain,
    labelColor: t.textSecondary,
    labelFont: FONT,
    titleColor: t.text,
    titleFont: FONT,
    titleFontWeight: 600,
    labelFontSize: 11,
    titleFontSize: 12,
  };
  return {
    background: t.surface,
    font: FONT,
    view: { stroke: null },
    title: { color: t.text, font: FONT, fontSize: 13, fontWeight: 600, anchor: 'start' },
    axis,
    legend: {
      labelColor: t.textSecondary,
      labelFont: FONT,
      titleColor: t.text,
      titleFont: FONT,
      labelFontSize: 11,
    },
    range: {
      category: t.categorical,
      ordinal: { scheme: 'tealblues', extent: t.sequentialExtent },
      ramp: { scheme: 'tealblues', extent: t.sequentialExtent },
    },
    mark: { color: t.categorical[0] },
    line: { strokeWidth: 2 },
    point: { size: 64, filled: true },
    rule: { color: t.textSecondary },
    text: { color: t.text, font: FONT },
  };
}

export const CHART_CONFIG: Record<Theme, Config> = {
  light: config(TOKENS.light),
  dark: config(TOKENS.dark),
};
