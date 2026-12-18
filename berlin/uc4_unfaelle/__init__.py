"""Use case 4: road accidents by the hour -- measured against the traffic that was there anyway.

The hour profile of accidents is, first of all, the hour profile of traffic: most accidents happen
in the afternoon because most people are on the road in the afternoon. A statement about risk has
to divide by exposure, and the Unfallatlas carries its own: for every accident it records who was
involved and how badly it ended. The accidents of *one* group can therefore be counted against the
accidents of the *others* at the same hour, in the same district, in the same month.

That is what this use case does. It asks whether darkness predicts where in the day the accidents
of cyclists (or pedestrians, or the severe ones) fall -- beyond where all the other accidents
already fall. The answer is a statement about risk at a given hour, not about how busy that hour
is.

Two further things the Unfallatlas allows and few others do: the police record the lighting
condition themselves, so the recorded field can be tested *against* the computed sun; and the
eight published years that contain Berlin -- it joined the atlas in 2018, which `sources` reports
as a finding -- are eight measurements of the same twelve districts, which is what makes the
dispersion between repetitions measurable.
"""
