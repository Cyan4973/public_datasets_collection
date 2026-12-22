# USGS Parkfield LFE detection time int64 development

## Outcome

Accepted `usgs_shelly_parkfield_lfe_detection_time_ms_i64` from the immutable USGS ScienceBase data release by Shelly (2024): "An Updated Catalog of Low-Frequency Earthquakes Along the San Andreas Fault Near Parkfield, California", doi:10.5066/P13CPJFU, item `67069991d34ef5df0d802308`.

This is the corpus's first tectonic-tremor / low-frequency-earthquake catalog. The int64 event-timestamp modality itself is already present (SMHI lightning strokes, GeoNet phase picks, HiSPARC triggers, photon timetags), so the family counts as a new source rather than a new modality. What sets it apart is the generation process: matched-filter template detection of tiny repeating slip events on fixed deep fault patches. The resulting series are extremely bursty, with detections seconds apart inside tremor episodes and days to months apart between them, all on a coarse 50 ms lattice.

## Source and rights

- Source: ScienceBase item `67069991d34ef5df0d802308`, published 2024-10-21, covering 2001-04-01 to 2024-04-30.
- `LFEcat_Apr2001-Apr2024.csv`: 129,028,547 bytes.
  - MD5 `ab7c20aa07c8cb4b51c1d3991688de0c`
  - SHA-256 `f2cb745452afeadda0272ec3147b39c8b44652478f29f170fe2becb0870285af`
- `SanAndreas_LFEcatalog.xml` (FGDC metadata): 16,051 bytes, MD5 `5507cb79fcf5e0824ce5a265e751ec5e`.
- License: CC0 1.0. The item's `rights` field reads "This work is marked with Creative Commons Zero v1.0 Universal". `download.sh` asserts this on every run, together with the pinned names, sizes and MD5s of both files. The FGDC access and use constraints are both "None", and the release is USGS-authored (U.S. public domain).

## Shape and conversion

- The CSV has 16 columns, one row per detection, with all families interleaved in global time order.
- Natural record: one LFE family, meaning one waveform template on one fixed fault patch. Each sample is that family's detection list in published file order.
- Conversion uses integer arithmetic only: `ms = timegm(year, month, day) * 1000 + centis(s_of_day) * 10`, written as little-endian int64.
- Build and verify both treat the following as fatal: an off-lattice `s_of_day`, `hr`/`min`/`sec` disagreeing with `s_of_day`, an invalid date, a wrong field count, or a time outside 2001-04-01..2024-04-30.
- Not emitted: `ccsum`, `meancc` and `med_cc` (low-precision correlation scores), `seqday` (calendar helper) and `n_chan` (small count).
- Latitude, longitude and depth are constant per family, so they are recorded in the index only.
- Nothing is sorted, deduplicated or delta-coded. The separately published Cascadia/Mendocino catalog is not mixed in.

## Accepted output

- CSV rows: 1,528,117, all kept.
- Families: 88, none below the 1,000-value floor, none skipped. Suffixes: 43 `s`, 35 `ss`, 9 `sss`, 1 `ssss`.
- Primary samples: 88.
- Primary values: 1,528,117.
- Primary bytes: 12,224,936.
- Sample size: 5,333 minimum, 16,313 median (gate; the upper median is 16,568), 44,156 maximum.
- Value range: 986,558,219,350 to 1,714,516,942,600 ms (2001-04-06 to 2024-04-30). Every value is a multiple of 50.
- Within-family order inversions: 0. Equal neighbours: 0. Cross-family shared timestamps: 0.
- Family depths: 16.25–29.75 km.
- Aggregate SHA-256 of the samples concatenated in path order: `b8bde2ba1306bb711d59c30647e94c39e93295d721b9f64af86acff2f4c51539`.
- Strict v2: OK.
  - Own best ratio 4.57 (`zl.delta_int`), gap −3.29% against a production geomean of 4.28.
  - Nearest neighbour: `heasarc_nustar_fpma_cleaned_event_prior_livetime_time_f64` event time, fdist 0.118, d_bf 0.62, not a clone.
  - Next nearest: GMN meteor Julian date (fdist 0.168), TBQKD photon timetags (0.189), OLMo phase-start ns (0.20).
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- I re-ran `gate.py`: PASS with no warnings.
- I re-ran `verify.sh`: OK, 88 families checked by the independent re-derivation.
- I confirmed `build.sh` reads only local downloads. The download log and inventory match the pinned size, MD5 and SHA-256.
- I unpacked 8 samples with `struct '<q'`, including the largest and the smallest. The first CSV row maps exactly, every value is ≡0 mod 50, and the minimum inter-detection delta is 4,050 ms in every family.
  - Pooled deltas: p1 4.25 s, p50 23.5 s, p90 27.8 h, p99 8.2 d.
- A separate `Decimal`/`datetime` re-parse of the full CSV matches all 88 samples exactly.
  - Each family has exactly one location, and no timestamp appears in more than one family.
  - Yearly counts run from about 7.5k to 106k with no gaps.
- Rights: I read the item JSON `rights` field (CC0) and the FGDC constraints myself. No credentials or personal data.
- Novelty:
  - `novelty.py --terms` finds no LFE or tremor material anywhere. Its `--url` mode crashes on an unrelated corpus URL, so I also grepped for the item id.
  - `--type/--instrument/--archive` gives 0/0/0.
  - GeoNet picks and `crossref_indexed_ts` are in the 64-bit Strict v2 library and are not among the nearest 10.
  - I relabelled the card's `new_modality` claim as `new_source`.
