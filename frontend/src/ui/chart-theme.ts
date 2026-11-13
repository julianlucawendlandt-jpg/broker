// The Vega-Lite config of the app's charts, light and dark (spec 7.8 `Chart`). Colours are the
// validated reference palette: categorical hues in a fixed order, text in text tokens,
// recessive grid and axes, 2px lines.
import type { Config } from 'vega-lite';

export type Theme = 'light' | 'dark';

interface Tokens {
  surface: string;
  text: string;
  textSecondary: string;
  grid: string;
  domain: string;
  categorical: string[];
}

const TOKENS: Record<Theme, Tokens> = {
  light: {
    surface: '#fcfcfb',
    text: '#0b0b0b',
    textSecondary: '#52514e',
    grid: '#e6e5e0',
    domain: '#b5b4ad',
    categorical: [
      '#2a78d6',
      '#eb6834',
      '#1baf7a',
      '#eda100',
      '#e87ba4',
      '#008300',
      '#6250d6',
      '#e34948',
    ],
  },
  dark: {
    surface: '#1a1a19',
    text: '#f0efec',
    textSecondary: '#c3c2b7',
    grid: '#2e2e2c',
    domain: '#5a5a55',
    categorical: [
      '#3987e5',
      '#d95926',
      '#199e70',
      '#c98500',
      '#d55181',
      '#008300',
      '#9085e9',
      '#e66767',
    ],
  },
};

function config(t: Tokens): Config {
  const axis: Config['axis'] = {
    domainColor: t.domain,
    gridColor: t.grid,
    tickColor: t.domain,
    labelColor: t.textSecondary,
    titleColor: t.text,
    titleFontWeight: 600,
    labelFontSize: 11,
    titleFontSize: 12,
  };
  return {
    background: t.surface,
    font: 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif',
    view: { stroke: null },
    title: { color: t.text, fontSize: 13, fontWeight: 600, anchor: 'start' },
    axis,
    legend: { labelColor: t.textSecondary, titleColor: t.text, labelFontSize: 11 },
    range: { category: t.categorical },
    mark: { color: t.categorical[0] },
    line: { strokeWidth: 2 },
    point: { size: 64, filled: true },
    rule: { color: t.textSecondary },
    text: { color: t.text },
  };
}

export const CHART_CONFIG: Record<Theme, Config> = {
  light: config(TOKENS.light),
  dark: config(TOKENS.dark),
};
