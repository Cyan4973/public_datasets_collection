# IMAP CoDICE-Lo L1B Start-A singles rate float64 development

## Outcome

Accepted `imap_codice_l1b_lo_start_a_singles_rate_f64`. It holds the native CDF_DOUBLE Start-A singles count rate (`sta`, counts/s) of the CoDICE-Lo time-of-flight section on NASA's IMAP. The source is the IMAP Science Data Center Level-1B product `imap_codice_l1b_lo-counters-aggregated` (v002), one sample per UTC day.

This family differs from the accepted CoDICE recipes:
- `imap_codice_hi_direct_event_ssd_energy_u16` and `imap_codice_lo_direct_event_energy_step_u8` are L1A per-event integer codes.
- This recipe holds the L1B aggregated-rate product: integer counts divided by one of five non-dyadic acquisition times, published by the SDC as full-mantissa float64.

It also differs from the accepted 64-bit `imap_mag_l1b_burst_mago_sensor_x_field_nt_f64`, which is a different instrument and a different regime.

## Source and rights

- Source: IMAP SDC query `instrument=codice&data_level=l1b&descriptor=lo-counters-aggregated`. Files are fetched through `api.imap-mission.com/download/<file_path>` with a 302 to presigned public S3.
- Files: 273 released daily CDFs, one per day for 2026-02-01..2026-10-31, all major version 2 (minor .0002–.0013). Pinned bytes: 464,929,703.
- Pinning: `sources.tsv` (SHA-256 `0fa6b971...`) records size and S3 MD5 ETag per file. `download.sh` checks size, MD5, CDF v3 magic, and the pinned globals and variable layout.
- Generation: all 273 files come from ground software `1.0.41.post7.dev0+d0806c7`, generated 2026-12-02, with MODS "add quality_flags".
- License: CC0-1.0 under the NASA Science Data license ("data that is provided from a NASA-led mission ... are licensed as Creative Commons Zero"). IMAP is an STP mission (in-file `Project`). The in-file `Rules_of_use` is not restrictive and is pinned verbatim. This is the same basis as the other 8 accepted IMAP recipes.

## Shape and conversion

Each natural record is one daily L1B CDF. `sta` has shape [epoch, 128 ESA steps, 6 spin-sector pairs], with FILLVAL -1e31. Values are kept in stored order and written unchanged as little-endian IEEE-754 binary64. Decoding uses the accepted pure-stdlib `cdf3.py`, imported rather than copied.

Policy, identical in build and verify:
- A record is kept only if `quality_flags == 0` and `data_quality == 0`. This drops 603 of 97,845 records, all gain tests (`qf=1`).
- -1e31 fill values are dropped. They sit on ESA steps the sweep does not use: 16,878,660 values, 18.75–39.6% per day, median 20.2%.
- Every kept value must be finite, ≥ 0, and equal k/(2t) bit-exactly for an integer k ≥ 0, where t is the value's own acquisition time. Any violation is fatal.

Values are SDC `counts / (acquisition_time × 2)`, with t in {0.11574, 0.14468, 0.19290, 0.28935, 0.57871} s. The counts follow the onboard quasi-log decompression table, so cardinality is low, but the float64 mantissas are full:
- 0 of the 57,799,270 nonzero values are exact in float32.
- In sampled days, about 80% of values have at most 1 trailing zero mantissa bit.

Only `sta` is emitted. `stb` is its symmetric twin, and tcr/dcr/APD are zero-dominated regimes.

## Accepted output

- Pinned days: 273. Samples: 273. Dropped days: 0.
- Primary values: 57,803,196
- Primary bytes: 462,425,568
- Minimum sample: 92,562 values. Median: 219,558. Maximum: 226,512.
- Distinct values: 652 overall, 169–638 per day.
- Mode share: 1.2–7.8% per day.
- Zeros: 3,926 (0.007%).
- Range: 0 to 26,983.37 counts/s. Median of daily medians: 62.2 counts/s.
- Acquisition-time sets: 1, shared by all 273 files.
- Aggregate SHA-256 of samples in day order: `cd811fcaff93d0f9f71a6cab0441bb1853b5c59ca72763001a932dafc4f6c42e`
- Strict v2: OK. Nearest family `tr_train:ndbc_gst` at fdist 0.301, d_bf 0.33, c_top3 0.35. best_bf 9.63 (`zl.tokenize_numeric_sorted`), gap -0.08%. No redundant series, sibling-clone, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh:** I ran it myself; exit 0 in 25 s. The self-test ran first, then the independent MiniCDF walker re-derived all 273 samples byte for byte, and the index fields and manifest totals matched.
- **Third decode:** I re-derived 20260402 (the most extreme high-fill, high-rate day) and 20260601 with `cdf3` and my own flag/fill policy. Both are byte-identical to the samples.
- **Bytes:** I used stdlib `struct` over all samples.
  - No two samples share a SHA-256.
  - Lattice membership holds for every value.
  - k on the t0 lattice runs 0..31 in unit steps, then the gaps widen (2, 4, 8, ... up to 64 around k~1000), which is a quasi-log onboard table.
  - Quiet days peak at 30–70 counts/s. Event days (2026-04-01..04, 08-02..03) peak at 1,000–2,000 counts/s, with shorter sweeps of 65–86 rather than 104 used steps. Same counter, unit and acquisition times, so this is natural variability and not a regime change.
- **Width honesty:** this matches the MAG L1B f64 precedent (integers times a non-dyadic constant, published as f64). It does not match the widening rejections (WMAP, NAMSS, GDP, SPICE), which all needed float32-exact or whole-number floats.
- **Rights:** I read the fetched NASA license page and dumped the in-file globals (Project STP, Rules_of_use, Acknowledgement). No credentials appear in any script, and the Python scripts make no network calls.
- **Novelty:**
  - `novelty.py --terms` found nothing outside this staging recipe.
  - `--url` crashes on an existing recipe's bracketed URL (a known tool bug), so I grepped instead: no recipe uses `codice/l1b`.
  - `--type`/`--instrument` returned 0 matches.
  - An L1A `sta` integer-count recipe would be the same source at another width and would not count as new.
- **Minor, non-blocking:**
  - The README's "Realized value stats" row says 235–638 distinct values per day and a maximum mode share of ~0.063. The measured values are 169–638 and 0.078.
  - Its "range 1.728–26,983.37" is the nonzero range; the minimum is 0 on 163 days.
  - The builder's summary says no 64-bit IMAP family exists. The MAG L1B f64 family is accepted.
