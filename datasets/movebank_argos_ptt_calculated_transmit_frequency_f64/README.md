# movebank_argos_ptt_calculated_transmit_frequency_f64

For each satellite pass, CLS Argos processing reports the uplink frequency of the animal-borne Argos
platform transmitter (PTT), `argos:calcul-freq`. The study READMEs define it as "Calculated frequency,
Argos diagnostic data. It should be between 401.620 and 401.680 MHz". The source is 30 **CC0 1.0**
Argos tracking data packages on the Movebank Data Repository. 15 of them contribute kept
deployments: storks, eagles, ospreys, gulls, waders, cuckoos, falcons, loggerhead turtles and foxes,
with passes from 1994 to 2020.

## Output

One primary series, `argos_calcul_freq_hz_f64`, little-endian IEEE-754 float64, in Hz.

- **One sample per tag deployment**: (study, `tag-local-identifier`, `individual-local-identifier`).
- **Order and content**: the deployment's valid calculated frequencies in (`timestamp`, `event-id`)
  order. Deployments are never concatenated, and long ones are never split.
- **Width**: values carry 10 significant digits on a 0.1 Hz lattice. Near 4e8 the float32 spacing is
  32 Hz, so float64 is the honest width.

## Sources and selection

`scripts/studies.tsv` pins each study by handle, item uuid, bitstream uuid, size, DSpace MD5 and
DOI. `scripts/discover.sh` and `scripts/discover_classify.py` document how the list was resolved:

- **Search**: DSpace discover `query=argos` returns 313 items, of which 279 have `dc.rights` = `CC0 1.0
  Universal`.
- **Column**: 4 KB header ranges show that 43 of the CC0 CSVs carry `argos:calcul-freq`.
- **Lattice**: three 128 KB range probes per CSV give the token form and the achieved lattice.

The token form does **not** determine the lattice. Movebank exports the column either as 7-decimal
MHz (`401.6531393`) or as Java `Double.toString` E-notation Hz (`4.016777772E8`, `4.0167837071E8`).
Both forms occur on the 0.1 Hz lattice, and E-notation also occurs on 0.01 Hz and 1 Hz lattices.
Different lattices are different compression regimes, so this recipe keeps **one** lattice, 0.1 Hz.
Selection always uses the achieved lattice, never the token form.

**Why 0.1 Hz and not the screener's preferred 0.01 Hz.** The probes show that the 0.01 Hz group is
only 7-9 studies, about 300 k values. About half of those come from one study (Bylot arctic fox,
143 MB). The 0.1 Hz group is about 30 studies with about 550 k values across many species, tag
generations and decades. (Both are pre-build probe estimates of in-range values before the deployment floors. The realized
0.1 Hz output is 378,960 values in 150 deployments from 15 studies; see Realized scope.)

Excluded up front, with probe evidence in `scripts/discover_classify.py` output:

| reason | studies |
|---|---|
| `401.` prefix stripped from tokens (`653194.9`) | move.502, move.821, move.837, move.1313 |
| 1 Hz lattice (`4.01677488E8`) | move.1560 |
| garbage tokens (`4.02E8`) | move.1376 |
| dominated by the 0.01 Hz lattice | move.1077, 1271, 3440, 714, 1354, 237, 1604 |

move.986 and move.1412 are mostly 0.01 Hz in the probes. They are small (2.4 MB together) and are
downloaded only so the per-deployment rule can keep any 0.1 Hz deployments they hold. They may
contribute nothing.

## Rules (identical in build and verify)

- **Malformed rows**: rows with the wrong field count, a malformed timestamp or event-id, or an empty
  tag are dropped and counted. The run fails above 0.1%.
- **Other sensors**: rows whose `sensor-type` is not `argos-doppler-shift` are dropped and counted.
- **Token parsing**: `401.d{1,10}` is MHz and is multiplied by 10^6 exactly; `4.d{1,12}E8` is Hz.
  Anything else is dropped as unparsed. The run fails above 1% of a study's non-empty tokens.
- **Missing values** (dropped and counted, never filled):
  - empty tokens;
  - the nominal placeholder 401.65 MHz (`401.65` / `4.0165E8`), written for passes without a
    frequency calculation (0-42% of rows per study);
  - values outside **401.620-401.680 MHz**, the README range, applied as specified.
- **Edge-band note**: the probes show that some tags assigned at the upper band edge report
  401.6800-401.6815 MHz. These values are dropped as out of range, so such deployments lose those
  passes. The index records `out_of_range_above_dropped` and `out_of_range_below_dropped` per
  deployment, and the build log totals them.
- **Duplicates**: within a deployment, rows are sorted by (timestamp, event-id). A row whose value
  equals a value already kept at the same timestamp is a duplicate (Movebank re-imports; up to about
  80% of rows in the Herschel fox files) and is dropped and counted. Distinct values at the same
  timestamp are kept.
- **Deployment acceptance**: a deployment is kept only if all of the following hold:
  - every value is a multiple of 0.1 Hz. Any 0.01 Hz value excludes the whole deployment as mixed or
    off-lattice. The probes show such mixed deployments in move.783.
  - at least 80% of values have a non-zero 0.1 Hz digit (about 90% expected; this rejects coarser
    lattices).
  - it has at least 1,000 values and at least 10 distinct values. One probed Greenland gyrfalcon
    deployment repeats a single value.
- **Records**: every exclusion and its reason goes to `filtered/<id>/ingest_stats.json`. A sample
  whose single most frequent value is at least 80% of it is marked `fill_flag`; it is not trimmed.

## Scripts

- **`download.sh`** (about 196 MB): for each study it fetches the item and bundle JSON, then runs
  `check-meta`, which checks CC0 rights, handle, DOI and bitstream identity. It then fetches each CSV
  (resumable, with stall limits; size and MD5 checked) and runs `check-csv` (required columns, field
  counts, parseable tokens).
- **`build.sh`**: runs a synthetic self-test, then `check-meta`, then the build. The build streams each
  CSV with `csv.reader`, finds columns by header name and parses tokens with `decimal`.
- **`verify.sh`**: re-checks the MD5s and re-derives everything through a separate path: a whole-file
  csv parse, a `Fraction` integer token parser, and doubles computed as `int / 10`. It then compares
  sample bytes and index fields, rejects degenerate samples, and checks floors and manifest totals.

## Novelty

- **Nearest Movebank recipes**: the existing ones cover GPS lon/lat, accelerometer, dive depth,
  pressure, light and wet counts. None of them uses Argos diagnostic columns or these packages. The
  bitstream uuids appear in no other recipe.
- **Nearest by quantity**: the closest quantity is `hamsci_grape1_wwv10_doppler_frequency_f64`, a
  continuous HF carrier Doppler. That one is densely sampled; here the sampling is sparse, by pass,
  with step changes, repeats and a 0.1 Hz lattice.
- **zlsim gate (build 2026-12-20)**: verdict OK, not redundant, no sibling clones or fill warnings.
  Own ratio 4.23 (top op `zl.range_pack`). The nearest feature neighbour is
  `crossref_created_ts_u64` (feature distance 0.259; its compressor does 3.3% worse); next come OSM
  way-node references (0.273) and NGS GRAV-D gravity (0.336). Neither the hamsci GRAPE Doppler nor
  the IGS Doppler / clock families appear among the nearest neighbours.

## Caveats

- **Volume**: kept volume is modest, 3.0 MB of float64 from about 195 MB of CSV, because the kept
  column is 1 of about 30. No leaner source exists.
- **Lattice drift**: older studies of the 1990s and 2000s and some E-notation studies share the
  0.1 Hz lattice. The per-deployment lattice check enforces this rather than assuming it.

## Realized scope (build 2026-12-20)

- 150 samples (tag deployments), 378,960 float64 values, 3,031,680 bytes. Values per sample:
  min 1,001, median 2,108, max 12,681. Passes run from 1994-08-06 to 2020-04-19.
- 15 of the 30 downloaded studies contribute. move.817 and move.743 together supply 62% of the
  values. The other 15 studies have only short deployments (< 1,000 values) or degenerate ones.
- Taxa: white stork 41 samples, bald eagle 39, osprey 19, lesser black-backed gull 18,
  loggerhead turtle 10, American woodcock 6, and 1-4 each for black-tailed godwit, gyrfalcon,
  golden eagle, cuckoo, herring gull, grey plover, peregrine, arctic fox and red fox.
- Of 1,015 deployments, 865 were excluded, nearly all for having fewer than 1,000 values. Only
  7 excluded deployments had >= 1,000 values: 5 off the 0.1 Hz lattice and 2 coarser than it.
  Counts and reasons per deployment are in `filtered/<id>/ingest_stats.json`.
- Row drops over all 30 studies: 105,830 placeholder, 3,982 empty, 22,186 out of range, 1,530
  unparsed, 24,727 same-timestamp duplicates.
