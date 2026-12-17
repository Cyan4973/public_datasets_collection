# NOAA POES/MetOp SEM-2 MEPED compressed count codes uint8 development

## Outcome

Accepted `ncei_poes_sem2_meped_compressed_count_codes_u8`. The recipe emits the native 8-bit on-board quasi-logarithmic compressed count codes of the SEM-2 Medium Energy Proton and Electron Detector (MEPED) telescopes on NOAA-15..19 and MetOp-02. The codes are read from the NOAA NCEI POES/MetOp Space Environment Monitor Level-0b archive.

This is the first POES/MEPED material in the corpus, locally or downstream, which makes it a new source. Related material already exists: FAST ESA u8 plasma count codes (electrostatic analysers, energy-angle sweeps) and RBSP REPT f64 electron flux (physical units). This recipe differs from both. It is a solid-state energetic-particle telescope, its samples are single-channel 2-s time series, and the platform is an operational weather satellite. Strict v2 verdict is STRONG (nearest fdist 0.22–0.46). There are no clones, sibling clones, fill flags or interleave flags.

## Source and rights

- **Source:** `https://www.ncei.noaa.gov/data/poes-metop-space-environment-monitor/access/l0b/v01r00/<year>/<sat>/poes_<code>_<yyyymmdd>.bin`. These are SWPC-produced day files of fixed 2544-byte, 32-s records, frozen since processing ended in 2014.
- **Selection:** one day per SEM-2 satellite per calendar quarter, ranked by distance from the 15th of the quarter's middle month. A day must hold at least 2,600 records and its size must be a multiple of 2544.
  - 260 files: noaa15 66, noaa16 54, noaa17 44, noaa18 39, noaa19 24, metop02 33.
  - 1,784,565,120 bytes, each file SHA-256-pinned in `sources.tsv` (list hash `545e1c3b…`).
- **Format authority:** NCEI `unpackSem2_v2.c`, fetched by download.sh and grep-checked for the offset statements the parser relies on. Channel order comes from SEM2v1.2 Table 4.3.1.
- **License:** NCEI ISO 19115 record gov.noaa.ncei:952891654707466, "POES Space Environment Monitor, Energetic Particles", doi:10.7289/V5JS9NC6.
  - The record states "Use Constraints: None" and "Access Constraints: No Constraints".
  - Its abstract explicitly covers SEM-2 from NOAA-15 onward, including MEPED.
  - The data are a U.S. Government work. MetOp-02's SEM-2 is a NOAA instrument, and NOAA distributes those files under the same record.

## Shape and conversion

- **Natural record:** one satellite-day file. A sample is one channel's time-ordered code stream for that day, 16 readouts per record.
- **Series:** 14 primary series, 0° and 90° telescope × E1, E2, E3, P1, P2, P3, P6. Each series is one channel of one telescope, with no interleaving.
- **Excluded channels:** P4 and P5 (84–99% code 0).
- **Byte positions:** each code is copied unchanged from `{1032,1184,1336,1488}[g] + 9i + k` (0°) or `{1068,1220,1372,1524}[g] + 9i + k` (90°).
- **No widening:** the codes are not expanded through `cnvrt[]`.
- **Whole records dropped** for frame failures (major frame > 7, minor frames ≠ 0..300 step 20, mdf byte ∉ {0,1}), MEPED off, or MEPED in-flight calibration.
- **Single readouts dropped** when their pad flag is 1.
- **No filling:** nothing is zero-filled or interpolated.
- **Gaps:** archive gaps within a day are not padded. Time jumps are rare; header msec steps by 32,000 per record.

## Accepted output

| item | value |
|---|---|
| Source records | 701,480 |
| Records kept | 700,913 |
| Records dropped: structure | 25 |
| Records dropped: MEPED off | 68 |
| Records dropped: in-flight calibration | 474 |
| Readouts dropped (pad flag) | 3,381 |
| Samples skipped | 0 |
| Primary series | 14, 260 samples each |
| Primary samples | 3,640 |
| Primary values and bytes | 157,001,131 |
| Bytes per series | 11,214,248 – 11,214,434 |
| Sample size | min 41,437, median 43,200, max 43,200 values |
| Mode | code 0 in every series |
| Series-level mode share | 0.236 (tel90 E1) to 0.779 (tel0 P3) |
| Per-sample distinct codes | 52 – 237 |
| Code 255 occurrences | 0 |

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I ran it myself. Selftest ok, then "verify ok: 3640 samples, 157001131 bytes, 14 primary series, 260 satellite-days from 6 satellites", exit 0.
- **Local build:** build.sh and verify.sh make no network calls.
- **Layout:** I read the downloaded `unpackSem2_v2.c`. Its MEPED loops (`arc[mp0+1032]`, `arc[mp90+1068]`, mp0 reset per 8-s block, `mdf[jj][k+1]` / `mdf[jj][k+10]` at `arc[n+40*i+260]`, …) match the recipe's offsets.
- **Independent decode:** six random samples, across series, satellites and years 2001–2013, byte-match my own stdlib decode, including pad-flag drops.
- **Physics, on four raw files (n15 1999, n16 2003, n18 2010, m02 2012):**
  - E1≥E2 and E2≥E3 in 100.0% of readouts on both telescopes. This confirms channel order, since the electron channels are integral.
  - Jumps across record boundaries (|Δ| ≈ 1.8–3.1) are the same size as within-record lag-1 jumps, which confirms readout time order.
  - Per-record 90° E1 autocorrelation peaks at lag 190 × 32 s ≈ 101 min, the orbit period (r ≈ 0.75).
  - 90° E1 counts exceed 0° E1 counts (trapped vs precipitating particles).
- **Novelty:** term search (POES, MEPED, SEM-2, metop, poes-metop, …) matches only this candidate. I grepped the host path across datasets/, attempts/ and the pipeline: no other matches. Breadth-key lookups return 0 families each. The novelty.py `--url` mode crashes on an unrelated recipe's bracketed URL (a tooling bug), so URL novelty was checked by grep.
- **Rights:** I opened the ISO XML myself (constraint strings at lines 483 and 493, SEM-2 scope in the abstract) and the L0b README (no extra terms). No credentials appear in any script.
- **Hygiene:** `scripts/__pycache__/` is created because `python3 -I` ignores `PYTHONDONTWRITEBYTECODE`. It is gitignored, so it is harmless.
