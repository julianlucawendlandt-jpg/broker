// The Plan page's glossary (planning frontend spec 7, W-5): plain words on the page, the
// definition in a tooltip.
export const GLOSSARY = {
  power:
    'The forecast chance that the held-out test finds the effect, if the effect is real and the assumptions hold. The final verdict can be stricter (it also needs every replicate pair to agree).',
  mde: 'The smallest effect this design detects with the target power.',
  fold: 'How many times higher the top-to-bottom bin read ratio is for variants with the feature than for those without.',
  beta: 'How closely two replicates agree beyond pure sampling noise. Lower means noisier replicates; "no extra noise" means they differ only by sampling. It sets a ceiling on what extra reads can buy.',
  unevenness:
    'How unequal the reads per variant are, as the spread of log reads. Shown as the ratio between a variant at the 90th and one at the 10th percentile.',
  ceiling:
    'The power this design would reach with unlimited reads. Only more variants or quieter replicates move it.',
} as const;

export type GlossaryTerm = keyof typeof GLOSSARY;
