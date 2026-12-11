# TB village prioritisation: results note

**Every TB measure and case location in this system is invented.** The villages, their
populations, their boundaries and the health facilities are real public data. The rankings below
demonstrate that the method works end to end; they say nothing about TB in Ranchi or Khunti, and
must not be used to send anyone anywhere.

---

## 1. What this does

Programme staff have to choose which villages to follow up for TB and cannot visit all of them.
This system ranks about two hundred villages across Ranchi and Khunti by a 0 to 100 risk score
built from six indicators, puts each village in a band, writes a plain-language reason for its
score, separately looks for groups of cases and for neighbourhoods carrying unusual burden, and
shows all of it on a map with a follow-up list that can be filtered and exported.

The whole thing refreshes by dropping a month's files into a folder and triggering one pipeline.

## 2. Method

### 2.1 From monthly reports to indicators

Each indicator is built over the twelve months ending at the reporting month. A month counts only
when every measure that indicator needs is present for it, because an indicator built from a
numerator covering twelve months and a denominator covering four is wrong in a way nothing
downstream could detect. Fewer than nine months and the indicator is treated as missing; nine to
eleven are scaled up to a year.

Small villages are then pulled towards their block's level. A village of sixty people with one
case shows 16.7 per 1,000, which says far more about the village being small than about its TB
burden. Smoothing treats the block's rate as a prior worth a fixed number of people: for a village
of sixty that prior dominates, for a village of three thousand it barely moves the number.

### 2.2 Scoring

Each indicator's smoothed value is placed on a fixed range from "no risk" to "full risk", giving a
fraction from 0 to 1. The fractions are combined by weight and rescaled to 0 to 100.

Two choices are worth defending. **Fixed reference ranges rather than relative ones**: a village's
score then depends only on that village, so it does not move because somewhere else improved.
**A weighted sum rather than a fitted model**: the score has to be explainable to the person being
asked to travel, and every number in it can be traced to one named indicator. The cost is that the
weights are a judgement, which is why they live in configuration and why section 5 measures how
much each of them actually matters.

Where an indicator is missing, its weight is removed from the denominator rather than its value
guessed. Below 60% of the total weight a village is marked **insufficient data**, keeps its score,
and is not ranked at all. It is shown last in the list and is reachable in one click from the
summary strip, because a village ranked last by design is a village nobody ever looks at.

### 2.3 Explanation

Up to three indicators with the largest contribution are named in plain words, with their value
and how far they have gone. The text never mentions points or weights: a sentence about weights
invites an argument about the weights rather than about the village. The explanation and the
stored factor rows are built from the same data, so the sentence and the number cannot disagree.

### 2.4 Clusters and hotspots

These answer different questions and neither feeds the score.

**Case clusters** are groups of individual notifications sitting unusually close together,
suggesting transmission. **Hotspots** are villages whose rate, together with their neighbours',
is unusually high for the study area — a village can be a hotspot while holding no tight cluster,
and a cluster can sit inside a village that is otherwise unremarkable.

Hotspots use Getis-Ord Gi\* on smoothed rates, with six nearest neighbours, 999 permutations and
a Benjamini-Hochberg correction. The correction matters: two hundred villages tested at the five
per cent level would hand back about ten false hotspots and no way to tell which.

Both are flags beside the score, never inputs to it, which is what keeps the score explainable.

## 3. What was verified

All **302 automated tests pass**. The checks that carry the most weight:

| What was checked | Result |
|---|---|
| Both worked smoothing examples in the specification | Exact (2.64 and 2.45) |
| Raising a higher-is-worse indicator never lowers the score | Holds across 120 generated cases |
| Score always within 0 to 100 | Holds across 120 generated cases |
| Band boundaries at 29.99 / 30 / 54.99 / 55 / 74.99 / 75 | Correct |
| Coverage floor: below 0.60 is unranked, exactly 0.60 is ranked | Correct |
| Stale flag flips exactly at `max_age_days` | Correct |
| Changing a weight in configuration reorders the ranking | Confirmed |
| Explanation contains no mention of points or weights | Confirmed |
| Every planted case cluster recovered | 4 of 4, at 83% or better |
| Clustering against the answer key (Adjusted Rand Index) | 0.78, target 0.70 |
| False hotspots over 50 datasets with no spatial structure | 0.00%, target under 5% |
| Scoring 200 villages | 0.14 s, target under 3 s |
| Village map payload | 201 kB simplified, target under 1 MB |
| CSV export matches the filtered list row for row | Confirmed |

Phase 1 produced **200 villages, 100 per district, forming one connected area**, every one with a
real Census 2011 population, a unique official village code and a valid boundary.

## 4. Things found while building, and what was done

These are recorded because each one would have produced output that looked entirely reasonable.

**Case coordinates were written in the wrong units.** The generator placed cases in the projected
coordinate system, where values are metres, and wrote them into the latitude and longitude
columns. Every one of 844 cases fell outside every village. The pipeline would have rejected all
of them. Fixed, with a test asserting coordinates fall in the study area's real range.

**HDBSCAN as specified returned regions, not clusters.** Run with `cluster_selection_method: eom`
as section 8.5 says, it returned 13 clusters holding 73% of all cases, each spanning 15 to 19 km.
It "found" every planted cluster by swallowing it into a regional blob; the Adjusted Rand Index
was 0.056 against the 0.70 required. No setting of `min_cluster_size`, `min_samples`,
`cluster_selection_epsilon` or `leaf` selection exceeded 0.26. The cause is that HDBSCAN follows
varying density, and the denser regions here are populous villages. The specification's reasoning
for `min_cluster_size: 8` assumes about 1 case per km² per year; the real study area runs at
0.074. The estimator is unchanged — only how the flat clustering is taken out of it, by cutting
the fitted hierarchy at a single density. Switchable back in `config/spatial.yaml`.

**Two villages were sharing one census row.** OpenStreetMap maps a village and one of its hamlets
under the same name, both matched the same census village, and that village's population was
counted twice — halving the apparent case rate for seven villages. Now only the strongest match
keeps each census row; the weaker is absorbed like any other hamlet.

**OpenStreetMap settlement points are not census villages.** Of 200 villages first selected, 102
had no census row. Checking showed only three of those names existed anywhere in the two
districts' village lists: they are hamlets and sub-settlements, not revenue villages. Running with
`--drop-unmatched-villages` keeps only villages with real census data, absorbing the rest into
their nearest neighbour so the map keeps no holes.

**Warnings were counted and thrown away.** Section 10.3 says a row loads and the warning is
recorded; the recording half was missing, so 631 observations existed only as a number on screen.
They now go to `operations.row_warning`.

## 5. How much each weight matters

Regenerate with `python -m tb_prioritisation.evaluation.weight_sensitivity`.

<!-- weight sensitivity table: generated, do not edit by hand -->

_Not yet generated. Run the command above against a scored month._

<!-- end weight sensitivity table -->

Read this before arguing about a weight. Where moving a weight by a fifth leaves the top twenty
unchanged, the argument will not change who gets visited.

## 6. Limitations

**The TB data is invented.** The rankings demonstrate the method. They are not findings.

**Population is from the 2011 Census**, now fifteen years old. It is the denominator for three of
the six indicators, so every rate here is a rate per 2011 person.

**Village boundaries are approximations.** No open polygon dataset was available, so each village
is the area closer to it than to any other village, clipped to its block. The median village comes
out at 5.9 km² against a real average nearer 3.9, and the largest is 326 km². Supplying a real
boundary file removes this entirely.

**Health facilities are those mapped in OpenStreetMap**, which may be incomplete, and the current
filter includes dentists, pharmacies and a laboratory among the 416 found. Distance to the nearest
facility is one of the six indicators, so that filter should be narrowed to TB-relevant facilities
before the indicator is trusted.

**Villages at the edge of the study area have neighbours on one side only**, which weakens hotspot
detection there. A hotspot that straddles the boundary will be understated.

**Block coverage is uneven.** Growing outwards from a single border village gives Erki (Tamar II)
76 of Khunti's 100 villages while Murhu has 2. The study area is contiguous, as required, but it
is not a sample of the two districts.

**A village holding a case cluster is not necessarily a hotspot**, and this is correct rather than
a defect. The largest planted cluster sits in a village whose six nearest neighbours are large and
quiet; its own rate is 7.7 per 1,000 against a study-area 2.0, but the neighbourhood is ordinary.
Gi\* asks about neighbourhoods. Read the two layers together.

**Privacy controls are not implemented.** Section 0 placed suppression and a privacy gate out of
scope, so they were not built. Task 3's original completion criterion — an automated check that no
individual case location appears in any output — **is not met by this build**. Case points are
stored at full precision in `silver.tuberculosis_case`, and `/api/map/clusters` publishes cluster
centre points. With synthetic data nothing is disclosed. **Before this touches real patient data,
the API outputs must be reviewed and suppression added.** This is the most important open item.

## 7. Staff review: **pending**

Task 5 has not been done. Nobody who works in these districts has seen these rankings. Until they
have, there is no evidence the method identifies villages a programme officer would recognise as
priorities — only that it computes what it was asked to compute.

- [ ] Review the ranking with programme staff: do the top twenty look right?
- [ ] Review the explanations: do they say something a field worker can act on?
- [ ] Review the weights against section 5, and adjust where staff disagree
- [ ] Walk through the map and the follow-up list on a phone
- [ ] Confirm the block names and village names match local usage
- [ ] Record what changed and re-run

## 8. Running it

See `README.md`. In short: `docker compose up --build`, then trigger `tb_village_pipeline` in
Airflow at <http://localhost:8080>; the map is at <http://localhost:8000/>.

Assumptions and interpretation points are in `docs/assumptions.md`. The phone checklist is in
`docs/phone_usability_checklist.md` and is **not yet filled in**.
