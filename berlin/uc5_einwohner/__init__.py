"""Use case 5: the age profile of a Berlin planning room -- and a catalogue link that is dead.

The Amt für Statistik Berlin-Brandenburg publishes, once a year, how many people live in each of
Berlin's 542 LOR planning rooms, broken down by age. Both catalogues -- Berlin's own and GovData
-- name the same resource URL for the CSV, and that URL answers **HTTP 200 with the agency's
start page**: 74 360 bytes of HTML where a table is promised, for every reference date from 2014
to 2024 that was tried, while the directory itself answers 404. The file is served by the
agency's own download host under an opaque, per-asset path that the catalogue never mentions and
that cannot be derived -- the same prefix with another file name answers 403. `sources` measures
all of this, reports it, and falls back; `verfuegbarkeit.tsv` is the finding.

The analysis then asks what this file can answer. The agency publishes the **same people twice**
over the age axis: in 32 fine bands and in 9 coarse ones, and at the reference date 31.12.2025
the two tilings, the sex split and the totals agree in every one of the 540 published rows. The
coarse tiling is therefore not an invented baseline but a published one, and the question becomes
precise: does the finer publication carry anything about a place that the coarser one does not --
and how far does the resemblance between a place and its surroundings reach? The second question
is answered by repeating the analysis with the neighbourhood read at one level of the LOR
hierarchy after another, against two placebos: one from another district, and one from the same
district, which is the one that answers the objection that a spatial feature is built from the
held-out group's own counts.

What came out of a full run: the resemblance between a planning room and its surroundings is
recoverable from the Bezirksregion (+0.0880 nats/count) and from the Prognoseraum (+0.0901), and
is **absent at adequate power** once the neighbourhood is the whole district -- averaging age data
over districts averages away what is small-scale about it. The two placebos make the sharpest
methodological point of this folder: the one from the same district predicts held-out counts
*better* than the one from another district (+0.063 against +0.044) and is nevertheless the
clearer no (p = 0.76 against 0.05). A prediction gain says how well something predicts; only the
permutation test says whether its **assignment** to that place was needed for it.
"""
