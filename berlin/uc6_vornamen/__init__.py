"""Use case 6: what a first name reveals about a district -- and what the published list cannot.

Berlin publishes, for every year, the first names of all newborn children per *registry office*
(Standesamt), per sex and (from 2017) per position in the name. Read naively the file invites
the question "which names live where". It cannot answer it, for two measured reasons:

* a birth is registered where it **happened**, so the district is the hospital's, not the
  family's: in 2023 the office of Tempelhof-Schöneberg registered 6 178 name-givings and the one
  of Reinickendorf 251;
* every (office, sex, position) cell with at most one child is **removed** from the per-district
  lists. In 2023 that is 12 117 name-givings whose name is published Berlin-wide but without a
  district, plus 11 976 that appear only as a number -- 43 % of all 55 905 name-givings are
  invisible at district level.

So this use case asks the question the data *can* answer: is a name's distribution over the
offices reproducible from one birth cohort to the next, beyond the sheer size of the offices?
It is tested against a placebo (the past profile of a different, equally common name), and the
whole analysis is repeated under four readings of the suppressed counts, which is what turns the
suppression from a footnote into a measured error bar.
"""
