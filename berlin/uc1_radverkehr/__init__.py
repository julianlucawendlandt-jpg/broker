"""Use case 1: "Wie lange muss Berlin zählen?" -- planning bicycle counting campaigns.

The question is not what the counts show; it is **how much counting it takes to show
something**. A city that wants to know whether a new cycle lane changed the hourly profile at a
location has to decide how many counters to install and for how long. This use case answers
that with the framework's planning modules, on Berlin's own permanent counter data.

What it does, in order:

1. Reads the hourly counts of the Eco-Counter permanent counting stations (`sources`).
2. Lays them out as the core's units x positions x replicates (`dataset`):
   unit = counting station x calendar week, position = one of the 168 hours of the week.
3. Attaches the hypotheses a planner would want to test -- rain, darkness, public holiday --
   as per-position features, with the stratified null the framework needs (`features`).
4. Decides whether each is recoverable from the data that exist (`analysis`).
5. Turns that into a campaign plan: how much the depth may be thinned before the answer
   disappears, the smallest detectable effect, and the cheapest (stations x weeks) design that
   reaches a power target (`campaign`).

Step 5 is the contribution. Steps 1 to 4 exist so that step 5 rests on measured dispersion and
a measured signal rather than on a guess.

Modules import only from `core`, `evalcore`, `berlinlib` and each other; nothing in the
framework's source tree is modified.
"""
__version__ = "1.0.0"
