"""Use case 3: when bicycles are stolen -- and how exactly that can be known at all.

The police publish one row per reported bicycle theft, with the **period** the theft happened
in, not the hour. Three quarters of those periods are wider than two hours; the median is nine.
Any statement about "the hour of the day" therefore rests on a subset of the data, and the
honest question is not only "when" but "how sharply does the record have to pin the time down
before the answer stops changing".

This use case asks both with the recoverability core: the hypotheses are properties of a clock
hour of a district-month (darkness, twilight, night), and `--max-hours` is the knob that decides
how sharp a record has to be to be counted at all.
"""
