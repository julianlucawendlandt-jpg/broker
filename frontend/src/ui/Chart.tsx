// A Vega-Lite chart with the app's theme (spec 7.8). The spec's title is the text alternative.
import { VegaEmbed } from 'react-vega';
import type { TopLevelSpec } from 'vega-lite';

import { CHART_CONFIG } from './chart-theme';
import { useTheme } from './theme';

export interface ChartProps {
  spec: TopLevelSpec;
  note?: string | null;
}

function titleOf(spec: TopLevelSpec): string {
  const title = spec.title;
  if (typeof title === 'string') return title;
  if (Array.isArray(title)) return title.join(' ');
  if (title !== undefined && typeof title.text === 'string') return title.text;
  return 'Chart';
}

export function Chart({ spec, note }: ChartProps) {
  const theme = useTheme();
  const title = titleOf(spec);
  return (
    <figure className="chart">
      <VegaEmbed
        role="img"
        aria-label={title}
        spec={spec}
        options={{ actions: false, renderer: 'svg', config: CHART_CONFIG[theme] }}
      />
      {note ? <figcaption>{note}</figcaption> : null}
    </figure>
  );
}
