# HAI ICS HIL testbed process tags float32 development

## Outcome

Accepted `nsr_hai_ics_hil_testbed_process_tags_f32` after one repair cycle. The recipe has two primary float32 series. Each is a single control-system tag from the HAI (HIL-based Augmented ICS) security testbed of NSR/ETRI, Korea, logged at 1 Hz through an OPC-UA gateway:

- `hai_p4_st_po_f32`: the steam-turbine power output of the dSPACE SCALEXIO HIL model. It is a load-following signal of about 230–500 on a 0–500 engineering scale.
- `hai_p1_pp04_f32`: the boiler pump demand from the Ovation DCS. It has exact 0.0 off periods, constant-slope rate-limited ramps, and plateaus at the configured limit.

This is the first industrial-control-system or HIL testbed family in the corpus (`new_source`). The nearest existing material is industrial telemetry: `uci_hydraulic_system_cycles_f32`, `rieth_tep_faultfree_process_variables_f64` and `aemo_nem_fpp_bess_4s_measured_mw_f32`.

Strict v2 verdict is STRONG:
- PP04 exposes a production-model gap of -50.68%; OpenZL's best is `delta_int`, at 21.6×.
- P4_ST_PO's nearest family is at fdist 0.337 with d_bf 38%.

## Source and rights

- Source: GitHub `icsdataset/hai`, pinned at commit `2a814cebc9a66b06c9e5cd545e2d72e65d383737`.
  - HAI 22.04: 10 Git LFS CSVs.
  - HAI 23.05: 6 Git LFS CSVs.
  - HAI 21.03: 8 in-tree `.csv.gz` files.
  - The README is downloaded as license evidence.
- Downloaded bytes: 1,635,908,006 (25 files). Each file is pinned by size and by LFS sha256 or git blob sha1 in `sources.tsv`.
- License: CC BY-SA 4.0. The README License section (lines 407–408) reads: "This work is licensed under a Creative Commons Attribution-ShareAlike License (CC BY-SA 4.0)". The schema.org block lists CC BY 4.0; the explicit BY-SA text is treated as governing. No separate LICENSE file exists at the commit.
- Citations: Shin et al., *HAI security datasets* (22.04/23.05), and CSET '21, doi:10.1145/3474718.3474719 (21.03).
- Laboratory machine data with no personal data. Public anonymous access with no credentials.

## Shape and conversion

- **Natural record:** one time-continuous CSV recording; one sample per tag per file, in file row order.
- **Parsing:** columns are looked up by header name (`time` in 21.03, `timestamp` in 22.04/23.05). Every row must advance by exactly +1 s. Blank, non-finite or short rows are fatal.
- **Conversion:** `float(text)` → IEEE-754 binary32 little-endian. This keeps the published 5-decimal engineering value, with no code recovery.
- **P4_ST_PO representation:**
  - The values are a 0–500 scaling of S7 27648-count analog codes (step 500/27648).
  - All 22.04/23.05 values, and 99.918–99.952% of 21.03 values, are within 6e-5 of a lattice point, with k from 12,804 to 27,585.
  - The remaining 21.03 values sit at half or quarter steps.
  - verify.sh fails if a sample's lattice fraction is below 0.998.
- **Overlap dedup (21.03 only):** within each version, files are processed in order of their first timestamp. Rows at or before the last timestamp already emitted are skipped, and the build fails unless each skipped row is bit-identical to the value already emitted.
  - train1 skips 1 row; test3 skips 43,201 rows.
  - 22.04 and 23.05 have no overlaps.
- **Fill rule:** a (file, tag) sample whose single most frequent value fills ≥ 80% of its emitted rows is dropped whole. Only PP04 is affected: 22.04 train3, train5 and train6, at 92.7%, 86.8% and 89.3%.
- **Exclusions:** P1_FCV01D was drafted but removed, because it was internally mixed (pinned at 100 in some files). Sibling PID demands, P4_LD, the `*Z` / `P1_PIT*` / `P1_TIT*` tags, the P3 integer tags and the attack labels are not emitted.

## Accepted output

| series | samples | values | bytes | min / median / max sample (values) | value range |
|---|---|---|---|---|---|
| `hai_p4_st_po_f32` | 24 | 3,826,808 | 15,307,232 | 39,601 / 126,000 / 478,801 | 231.554 – 498.861 |
| `hai_p1_pp04_f32` | 13 | 1,923,602 | 7,694,408 | 54,000 / 126,000 / 291,600 | 0.0 – 45.0 |
| **total** | **37** | **5,750,410** | **23,001,640** | median 126,000 | |

Aggregate SHA-256 of the samples concatenated in path order:
- P4_ST_PO: `dfd59fe61c2361c6a2847baaccd3b34bf13eeb31ae11941fb5eea396a2942c1b`
- PP04: `3cec4966fca842d92c71daccc58c69d6bb83f73c0a08277e513a25843a65f16a`

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I ran it myself: rc=0, `verify ok samples=37 dropped=3 skipped_overlap_rows=43202`. The verifier is an independent parser with a byte-exact comparison. build.sh reads only local files.
- **Repair 1 (dedup):** confirmed in the index and in the verify output. train1 has 216,000 values starting at 2020-07-11 00:00:01; test3 has 64,800 values starting at 2020-07-13 12:00:01. Alignment-free 32-value window hashing across all samples now finds 0 shared P4_ST_PO windows. The 130 shared PP04 windows are deterministic ramps spread thinly across 23.05 pairs.
- **Repair 2 (P4_ST_PO lattice):** I recomputed the lattice myself. In 22.04/23.05 the number of distinct values equals the number of distinct codes exactly. The 21.03 off-lattice values are isolated (about 1 per 1,100 rows) and lie between their neighbours, mostly at exact midpoints. They are sparse interpolated logging rows, not a separate tick regime, unlike the half-range block that fairmast excludes. The README and manifest no longer claim there is no coarse lattice.
- **Repair 3 (PP04 wording):** I checked the claims against the bytes.
  - 22.04 plateaus at 35.0 and reaches 40.0 in test1 and test4.
  - 23.05 plateaus at 40.0 and reaches 45.0 in about 0.3% of rows.
  - Between plateaus there are exact 0.0 off periods and constant-slope ramps.
  - Every value is on the 1e-5 lattice in both versions.
- **Bytes:** every value is finite. P4_ST_PO has lzma 2.1–2.7, uses the full mantissa, and repeats adjacent values in 0.5–4% of rows. PP04 has lzma 2.9–10.8. The highest kept mode is 78.95% (22.04 train4), just under the uniform cut.
- **Rights:** I read the license text in the pinned README myself. A probe confirmed there is no LICENSE file at the commit (404).
- **Novelty:** `novelty.py --url` crashes inside the tool on every URL (Python 3.14 urlsplit), so I grepped for the source host and paths instead: no match outside this candidate. The term search found no matches downstream. Type, instrument and archive searches all returned 0.
