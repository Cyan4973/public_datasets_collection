# KGS LAS wireline natural gamma-ray float32 development

## Outcome

Accepted `kgs_las_gamma_ray_f32`: open-hole wireline natural gamma-ray (GR)
borehole log curves from the Kansas Geological Survey (KGS) yearly archives of
digital LAS well logs received in 2021-2025. One sample is the GR curve of one
LAS 2.0 file, which is one logging run of one well. Values are in API units,
sampled every 0.5 ft of measured depth.

This is the first depth-indexed subsurface well-log family in the local
corpus. It is also absent downstream at every width. The nearest local
materials are unrelated: LiDAR LAS point clouds (a different file format), the
EarthScope borehole strainmeter (a time series), and gamma-ray astrophysics.

The first judge pass asked for a repair: expand from the 2024 archive alone
(470 curves, 13.4 MB) to every complete flat yearly archive. The builder did
this. While doing it, the builder added two documented homogeneity exclusions:
- Halliburton logs, whose GR values are integer counts times a per-file
  calibration factor;
- logs whose ~W/~P date is before 2000, which are retroactive digitizations
  of paper logs (a 2025 batch dated 1966-1998).

## Source and rights

- Index: https://www.kgs.ku.edu/PRS/Scans/Log_Summary/index.html
- Archives (flat ZIPs of `.las` members, no nesting):

| year | bytes | members | whole-file SHA-256 |
| --- | ---: | ---: | --- |
| 2021 | 339,071,464 | 592 | `d1714ded…a5e9` |
| 2022 | 151,953,616 | 264 | `251b2732…9eea` |
| 2023 | 339,959,999 | 708 | `b258796f…edb6` |
| 2024 | 852,819,087 | 3,810 | `5b85331e…f4b2` |
| 2025 | 638,335,984 | 2,715 | `c5685b06…6d2a` |

- Total download: 2,322,140,150 bytes, plus the Terms of Use page.
- Pins: exact size, member count, and the SHA-256 of the central-directory
  tail, which fixes every member name, size and CRC-32. Every member's CRC-32
  and size are checked by full decompression, and the whole-file SHA-256 is
  checked too. 32 non-LAS members (error stubs, HTML, PDF, zero-filled and
  binary blobs) are allow-listed by exact name and rejected by the build.
- Not used: `2026.zip` (partial), the nested pre-2021 archives, and
  `ks_las_files.zip`.
- License: KGS Terms of Use (https://www.kgs.ku.edu/General/copyright.html):
  "The user is granted the right, without any fee or cost, to access, link to
  and use, publish, distribute, disseminate, transfer, or in any manner alter,
  modify, revise, copy, edit, or digitize this information."
- Required citation: "The source of this material is the Kansas Geological
  Survey website at http://www.kgs.ku.edu/. All Rights Reserved."
- The archive index page adds no further terms. The logs were submitted by
  operators and are republished by KGS. Only GR values are emitted; well
  headers are not copied.

## Shape and conversion

- Each member is decoded as latin-1. The ~V, ~W and ~C headers are parsed.
  Each ~A row is split on whitespace, and the GR token is converted with
  `float()` and packed once as little-endian IEEE-754 float32. There is no
  scaling or resampling. Depth is index metadata only.
- Eligibility:
  - LAS 2.x, WRAP NO, no NeuraLog/digitized/raster marker;
  - STEP ±0.5 ft;
  - exactly one `GR` curve, in GAPI/API;
  - SRVC is not Halliburton;
  - no log date before 2000;
  - regular depth rows, and every GR token has exactly 4 decimals;
  - no interior NULL and no foreign sentinel;
  - at least 1,000 values, not constant, and no value covering more than 50%
    of the curve.
- Duplicate removal, run over the union of all years:
  - byte-identical duplicate arrays (368 removed);
  - 64-value near-duplicates, i.e. resubmissions with a shifted depth range
    (17 removed).

  No duplicate crosses years.
- Excluded regimes: the 0.1 ft shallow-well and 0.05 ft cased-hole
  populations (5,280 files fail the step rule), 2-decimal Tucker files, the
  Halliburton count lattice (117), digitized-marker files (134) and pre-2000
  logs (41).

## Accepted output

- Members scanned: 8,089
- Primary samples: 1,567 (2021: 251, 2022: 113, 2023: 413, 2024: 460, 2025: 330)
- Primary values: 12,171,095
- Primary bytes: 48,684,380
- Values per curve: min 1,001, p10 5,441, median 8,070, p90 9,826, max 14,073
- Kept service companies: ELI Wireline 560, Pioneer 353, blank 322, Midwest
  163, Gemini 91, Osage 34, others small
- Units: GAPI 1,564, gAPI 3. NULL values: -999.25 in 1,564 files, -999.0 in 3.
- Aggregate decoded SHA-256:
  `f3e6c3b45922a67c78496d1b49c9616ab59a129be50e08d926d72b16bcd58cdd`
- Breadth (zlsim): OK. Nearest family is `pfam_profile_hmm_match_emissions_f32`
  at distance 0.0539. mode_share is 0.0004, with no fill warnings.

## Judge checks

- **Gate:** `gate.py staging/kgs_las_gamma_ray_f32` passes with no warnings.
- **Verify:** I ran `verify.sh` myself (exit 0). It reported `verify=ok`, with
  the same aggregate SHA-256 as the build and the same per-year counts.
  build.sh and verify.sh read only local archives.
- **Conversion:** I re-parsed 10 random members (2 per year) with my own
  minimal LAS reader. The trimmed GR tokens, packed as `<f`, match the emitted
  samples byte for byte in all 10 cases.
- **Full byte scan of all 1,567 samples:**
  - share of values on the 0.01 lattice: median 0.0100, max 0.17;
  - median distinct fraction 0.996;
  - median lag-1 autocorrelation 0.958;
  - largest single sorted-distinct gap share 6.3%, at 0.0001-0.0029 API;
  - per-company medians are uniform at 57-80 API.

  The few low-distinct curves come from published artifacts: one curve
  clipped at 60.0 API, and one with a 229-value pad of 66.0 at the top of the
  log. They are isolated.
- **Halliburton exclusion:** confirmed on rejected members 1051725791 and
  1051754140. Their sorted distinct values step in multiples of 0.0223 and
  0.0035 API, and only 48% and 92% of their values are distinct.
- **Rights:** I read the downloaded Terms of Use page and the live archive
  index page.
- **Novelty:** checked with `novelty.py` (URL, terms, type, instrument,
  archive, vocabulary) and by scanning downstream directory names; nothing
  comparable exists.
