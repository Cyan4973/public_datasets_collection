# EarthScope MUSTANG TA BHZ noise-PDF hit counts, uint16: development report

## Outcome

Accepted `earthscope_mustang_ta_bhz_noise_pdf_hits_u16`, the first MUSTANG quality-assurance product and the first probabilistic PSD histogram in the corpus.

It is distinct from the accepted `earthscope_ta_*` recipes. Those collect raw miniSEED state-of-health or infrasound channels of the same network through fdsnws-dataselect. This recipe collects the instrument-corrected ambient-noise PSD histograms that the EarthScope (SAGE) data center computes and stores.

## Source and rights

- Product: MUSTANG `noise-pdf` v1 (`pdf-service 1.6.0`), `https://service.earthscope.org/mustang/noise-pdf/1/query?target=TA.<sta>.--.BHZ.M&starttime=<Y>-01-01&endtime=<Y+1>-01-01&format=text`. `service.iris.edu` serves identical bytes.
- Selection: 2,566 station-years pinned in `selection.tsv`. They were derived from the fdsnws-station TA BHZ listing (empty location; epochs merged when contiguous within one day; the merged span covers 1 January to 1 January; 40 sps). On the download date the live listing re-derived exactly the same 2,566 station-years.
- Download: 2,566 HTTP 200 responses, 296,184,998 bytes, no 404/204 markers and no invalid bodies. Every response's sha256 and size are recorded in `responses.tsv`, and build and verify enforce them.
- License: CC BY 4.0. The EarthScope facility data-license page states "all data originating from EarthScope operated facilities will be licensed under the Creative Commons Attribution 4.0 International License (CC BY 4.0)" and names SAGE. TA (doi:10.7914/SN/TA) is a SAGE network, and MUSTANG is SAGE's own QA system. This is the same basis as the accepted TA recipes. `download.sh` refetches the page and fails if the statement disappears.

## Shape and conversion

Each natural record is one stored Year-tier noise-pdf row: one station's BHZ channel over one calendar year. The help page documents the algorithm and storage:

- The service gathers PSDs, removes the instrument transfer function, and tabulates PSD counts per (1/8-octave period, 1 dB power) bin.
- These tables are stored in Day/Week/Month/Year/All-time tiers.

The text output lists the non-empty bins as `freq, power, hits`: frequency ascending, power ascending within each frequency, zero bins omitted. The primary series is `int(hits)` written as little-endian uint16 in that order, with no other transform. The power (int16 dB) and frequency (float32 Hz) columns are emitted as aligned auxiliaries for re-gridding only.

Keep rule: a station-year is kept only when all of the following hold.

- The header spans exactly `Y-01-01T00:00:00` to `Y-12-31T23:59:59`.
- The 96 frequency bins are the canonical set, in order.
- The per-frequency PSD count is identical across all bins.
- That count lies between ceil(0.9 x 47 x days) and 47 x days.
- The sample has at least 200 distinct hit values, and its most common value covers less than 50% of it.

163 station-years were rejected: 121 partial-year spans and 42 below coverage. This included the only 2021 station-year, so the realized scope is 2005-2020.

## Accepted output

- Station-years pinned: 2,566. Kept: 2,403 at 1,576 stations, 2005-2020.
- Kept per year: 2005 8, 2006 62, 2007 165, 2008 166, 2009 200, 2010 212, 2011 224, 2012 229, 2013 210, 2014 243, 2015 81, 2016 75, 2017 127, 2018 186, 2019 139, 2020 76.
- Primary `noise_pdf_hits_u16`: 2,403 samples, 14,828,115 values, 29,656,230 bytes.
- Sample size: minimum 4,878 values, median 6,077, maximum 10,762.
- Value range: 1 to 16,258 (all values are at most 47 x 366 = 17,202).
- Auxiliaries: `noise_pdf_power_db_i16` (29,656,230 bytes) and `noise_pdf_freq_hz_f32` (59,312,460 bytes).
- Aggregate SHA-256 of the primary samples, concatenated in sorted path order: `d59584961f0989b7c92d3dd7c1bb1cbb92949dc20fadee22b294e081d516a4c0`.
- Strict v2: verdict OK. best_bf 2.07, top op `zl.delta_int`, gap -0.94%, mode share 0.186. Nearest is `ucsc_dm6_phastcons124way_wigfix_posterior_milli_u16` (fdist 0.3446, d_bf 0.0885). There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py staging/earthscope_mustang_ta_bhz_noise_pdf_hits_u16`: PASS, no warnings.
- `verify.sh`, run by me: passed. All 2,403 samples were re-derived byte-exactly by the independent tokenizer, and the manifest totals match the index.
- `build.sh` reads only local files and refuses responses that differ from `responses.tsv`. No scripts contain credentials.
- Bytes, inspected with struct on 8 random samples and the full population:
  - In every inspected sample, all 96 frequency bins sum to the same PSD count: 17,155 in 1,093 samples, 17,202 in 364, the rest slightly lower.
  - Values above 255: 14%-44% per sample (median 27%), so uint16 is the honest width.
  - The most common value covers at most 28% of a sample; the value 1 is 14.6% of all values.
  - Per-sample max at the 50th percentile is 3,320. The extreme peaks (up to 95% in one bin) sit at 18.1 Hz / -128 dB on Trillium 120PH posthole sensors, a physical instrument floor in one bin.
  - No exact duplicates, no 400-value prefix collisions, and 2,403 distinct response hashes.
- Raw response TA.N26A 2009, checked against its sample: the leading values (1, 3, 11, 61, 225, 639, 1352, ...) match the text rows verbatim.
- License page and help page: I read the stored copies myself and confirmed the CC BY 4.0 / SAGE statement and the 1/8-octave x 1 dB, Year-tier product definition.
- Novelty:
  - `novelty.py --terms` matched only this candidate, plus unrelated 'probabilistic' recipes.
  - The type/instrument/archive query returned 0/0/0 matches.
  - `novelty.py --url` crashes on an existing recipe URL ('Invalid IPv6 URL', a tool bug), so I grepped manifests, the registry and the ledger by hand: no MUSTANG or noise-pdf anywhere else.
  - Labelled `new_quantity`: EarthScope TA material and other u16 count-histogram families already exist.
