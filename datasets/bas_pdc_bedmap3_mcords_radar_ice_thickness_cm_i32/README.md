# Bedmap3 MCoRDS airborne radar ice thickness (int32 cm)

Per-trace Antarctic land-ice thickness from CReSIS MCoRDS-family airborne
radio-echo sounders, taken from the SCAR **Bedmap3 standardised data points**
(UK Polar Data Centre, DOI 10.5285/91523ff9-d621-46b3-87f7-ffb6efcd1847,
CC BY 4.0). The source stores each value as decimal metres on an exact
0.01 m lattice. The recipe converts it exactly to integer centimetres and
packs it as little-endian int32. Values range from 0 to about 480,000 cm, so
they use the upper bytes of the 32-bit word.

## Scope

All 10 Bedmap3 surveys flown with an MCoRDS-family radar (CReSIS MCoRDS
V2–V7, or AWI's UWB, which is MCoRDS v5) whose thickness column sits on the
0.01 m lattice:

| file | bytes | instrument header |
|---|---:|---|
| NASA_2013_ICEBRIDGE_AIR_BM3.csv | 49,789,138 | MCoRDS V3 |
| CRESIS_2013_Siple-Coast_AIR_BM3.csv | 121,295,926 | MCoRDS v4 |
| NASA_2014_ICEBRIDGE_AIR_BM3.csv | 370,100,739 | MCoRDS V2 |
| NASA_2016_ICEBRIDGE_AIR_BM3.csv | 393,674,628 | MCoRDS V2 |
| NASA_2017_ICEBRIDGE_AIR_BM3.csv | 217,887,993 | MCoRDS V3; MCoRDS v6 |
| NASA_2018_ICEBRIDGE_AIR_BM3.csv | 287,469,480 | MCoRDS V2 |
| AWI_2018_DML-Coast_AIR_BM3.csv | 15,327,424 | AWI UWB (MCoRDS v5) |
| AWI_2018_JURAS_AIR_BM3.csv | 21,750,320 | AWI UWB (MCoRDS v5) |
| AWI_2019_JURAS_AIR_BM3.csv | 5,300,626 | AWI UWB (MCoRDS v5) |
| NASA_2019_ICEBRIDGE_AIR_BM3.csv | 147,074,956 | MCoRDS V7 |

The download totals 1,629,671,230 bytes. Other Bedmap3 surveys are excluded
because they use a different radar or tick lattice:

- BAS PASIN mixes 0.1 m and 0.01 m.
- INGV is 0.1 m and CECS is 1 m.
- AWI EMR is 0.1 m.
- UTIG/KOPRI MARFA, LDEO IcePod, UWashington and AWI ANIRES carry unrounded
  float digits.
- The CRESIS_2009 MCoRDS files carry 4 to 13 digits.

## Natural record and sample policy

One sample is one CReSIS radar **frame**: a contiguous run of rows sharing a
`trajectory_id` (for example `2013111901001`, which is date + segment +
frame), kept in native trace order. The build fails if a `trajectory_id`
reappears later in a file. Frames have roughly 1.1k to 6k picks.

Two kinds of frame are dropped:

- frames with fewer than 1,000 valid picks;
- frames where a single value is at least 80% of the picks, which in practice
  means ice-free rock frames with all-zero thickness.

## Missing values and conversion

- Rows carrying the `-9999` no-pick sentinel are skipped, never filled.
- `-0.0` (an IEEE signed-zero printing artefact) is 0 cm.
- Every other token must match `^(0|[1-9][0-9]*)(\.[0-9]{1,2})?$`, and
  `Decimal(token)*100` must be integral. Any violation is fatal, as is a value
  above 5 km.
- Only `land_ice_thickness` is emitted. Bedrock altitude (surface minus
  thickness), surface altitude and two-way travel time (thickness divided by a
  constant wave speed) are derived siblings or near-clones and are not
  emitted.

## Scripts

```bash
bash staging/bas_pdc_bedmap3_mcords_radar_ice_thickness_cm_i32/download.sh
bash staging/bas_pdc_bedmap3_mcords_radar_ice_thickness_cm_i32/build.sh
bash staging/bas_pdc_bedmap3_mcords_radar_ice_thickness_cm_i32/verify.sh
```

`download.sh`:

- Fetches the DataCite record and validates the CC BY 4.0 rightsList entry.
- Fetches each CSV whole. RAMADDA ignores HTTP Range, so resuming is
  impossible; it uses stall limits and restarts from scratch on failure.
- Checks each file against the Content-Length pinned in `sources.tsv`, the
  exact column header, the `#license` and `#metadata_link` lines, the
  `#instrument` line and the trailing newline.
- Writes the observed SHA-256 digests to `SHA256SUMS.observed`. Two digests
  are already pinned.

`build.sh` (`scripts/bedmap3_build.py`) stream-parses the CSVs. It writes
`samples/<id>/land_ice_thickness_cm_i32/*.bin`, `index/<id>/samples.jsonl`
and `filtered/<id>/ingest_stats.json`, the last holding a per-file census of
rows, sentinels, decimal places, zeros and frame drops.

`verify.sh` (`scripts/bedmap3_verify.py`) re-derives every frame with an
independent parser: the `csv` module and integer string arithmetic. It
compares the bytes, index stats, SHA-256 digests and manifest totals, and it
rejects constant samples, out-of-range values, duplicate payloads and extra or
missing files.

## Realized output (build 2026-12-16)

- 4,395 frames, 13,341,920 int32 values, 53,367,680 bytes. Frames hold 1,007
  to 7,393 values, with a median of 3,332.
- Values run from 0 to 474,615 cm.
- Frames kept per file: NASA 2013 277, CReSIS 2013 Siple 349, NASA 2014 928,
  NASA 2016 1,028, NASA 2017 584, NASA 2018 763, NASA 2019 380, AWI 2018
  DML-Coast 36, AWI 2018 JURAS 40, AWI 2019 JURAS 10.
- Census over all 15.38 M source rows: every non-sentinel thickness token has
  1 or 2 decimals, and no token broke the lattice or the 5 km cap. 1.46 M
  rows were `-9999` sentinels and were skipped. 845 `-0.0` tokens became 0 cm.
- Per-sample mode share has a median of 0.006 and a 95th percentile of 0.12.
  About 1.6% of the kept frames are partly ice-free and have a mode share
  between 0.5 and 0.8, which is real rock under the flight line.
- Strict v2 (`zlsim.py gate`, full output) gave verdict STRONG, with no
  redundant series and no sibling clones. Own ratio 3.35 with top op
  `zl.delta_int`. The nearest fdist was 0.371 (`active_matter_concentration_f32`).
  Mapzen Terrarium elevation i32 was at fdist 0.454 with d_bf 0.084.
