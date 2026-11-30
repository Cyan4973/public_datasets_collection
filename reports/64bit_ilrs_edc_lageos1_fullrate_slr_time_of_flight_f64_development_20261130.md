# ILRS full-rate SLR to LAGEOS-1 (2021, EDC): two-way time of flight, float64 — development

## Outcome

Accepted `ilrs_edc_lageos1_fullrate_slr_time_of_flight_f64`.

It is the first satellite-laser-ranging family in the corpus. It holds the per-shot two-way laser time of flight from ILRS ground stations to the LAGEOS-1 geodetic retroreflector satellite, taken from the EUROLAS Data Center (EDC, DGFI-TUM) full-rate CRD archive for 2021.

Related families exist, but each is a different instrument and quantity:
- `nasa_pds_lola_rdr_spot_radius_range_i32`: orbital lunar laser altimeter, range in mm.
- `grail_lgrs_kbr1c_ka_band_ranging_f64`: microwave inter-satellite ranging.
- `noaa_cors_rinex_observations_f64`: GNSS pseudorange.

Novelty label: `new_source`. zlsim breadth: OK, with the nearest family `downstream:crossref_indexed_ts_u64` at distance 0.0822.

## Source and rights

- **Source:** https://edc.dgfi.tum.de/pub/slr/data/fr_crd/lageos1/2021/
  - Daily files `lageos1_2021MMDD.frd.gz`.
  - 364 of the 365 listed dailies are pinned in `sources.tsv` with their sizes and listing mtimes.
  - Download size: 800,538,794 bytes gz. Per-file SHA-256 is recorded at download time.
  - The 12 monthly aggregates duplicate the dailies and are not fetched.
- **Scope:** EDC `fr_crd_v2/lageos1/` starts in 2022, which I confirmed with a listing probe. So for 2021, `fr_crd` is EDC's complete full-rate archive.
  - The scout card proposed 2023. The builder moved to 2021 because 2023 `fr_crd` is incomplete: it shrinks to 4 stations as stations migrated to CRD v2.
- **Excluded day:** `lageos1_20210912.frd.gz` is dropped whole. It contains a CHAL pass labelled `lageos1 7603901 1155 8820` whose 41,795 times of flight are 0.1315–0.1353 s, so it belongs to another target.
- **Rights:** the ILRS cite page is fetched and checked by `download.sh`. It says: "The data and products are not copyrighted; however, in the event that you publish data or results using these data, we request that you include the following citation: Pearlman, M.R., Noll, C.E., Pavlis, E.C. et al. The ILRS: approaching 20 years and planning for the future. J Geod 93, 2161–2180 (2019)."
  - Recorded as `LicenseRef-ILRS-not-copyrighted`.
  - Precedent for this kind of statement: `nasa_sdo_aia_synoptic_i32` (SDO "not copyrighted, attribution requested").
- **Safety:** no personal data and no credentials.

## Shape and conversion

- **Natural record:** one EDC daily CRD file, meaning all station passes archived for that UTC day. One file gives one sample.
- **Conversion:** gzip → ASCII lines → record `10` field 3 (time of flight, s) → `float()` → little-endian IEEE-754 float64, kept in file order.
  - No rounding, rescaling or lattice snapping.
  - The values carry 12 decimals (1 ps); station MATM writes 13 (0.1 ps).
- **Filter flags:** every record is kept regardless of flag: 65,741,511 data, 274,145 noise, 26,273 unknown.
- **Duplicates:** verbatim upstream duplicates are kept and counted per file.
- **Fatal checks, identical in download, build and verify:**
  - the file starts with an H1 CRD header and ends with H9;
  - every H3 names LAGEOS-1 with ILRS id 7603901, SIC 1155 and NORAD 8820, compared as integers;
  - every H4 has data type 0 and range type 2;
  - every time of flight is finite and within [0.035, 0.070] s.
- **Auxiliary series:** none.

## Accepted output

- Samples: 364 (daily files of 2021, all except 20210912)
- Primary values: 66,041,929
- Primary bytes: 528,335,432
- Values per sample: min 1,557 (20210106), next 1,821 (20211224), then 15,199; median 153,235; max 773,675
- Time-of-flight range: 0.039060611068 – 0.066492040755 s
- Passes: 6,429, from 25 stations, all CRD v1. The largest contributors are CHAL (24.6M values), HERL (11.1M) and SHA2 (9.8M).
- Duplicate record lines (upstream, kept): 85,722 in total
  - 28,523 repeat a line inside the same pass.
  - 57,199 are shared by 3 overlapping resubmitted pass pairs, each pair inside a single daily file.
  - No records are shared across daily files.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/ilrs_edc_lageos1_fullrate_slr_time_of_flight_f64` passed with no warnings.
- **Verify:** my own run of `bash staging/.../verify.sh` passed: `verify=ok samples=364 values=66041929 bytes=528335432 median_values=153235.0`. It re-derives every sample with an independent decoder (raw-zlib gunzip, byte split, struct) and byte-compares.
- **Bytes:** I decoded 5 samples with `struct`.
  - Values are physical for LAGEOS-1 between zenith (about 5,855 km) and low elevation.
  - Exponent fields are 1018/1019, so the data are true IEEE binary64.
  - Within a pass the series is a smooth curve (median |Δ| 1e-8 to 3e-7 s); about 70–220 large jumps per sample fall at pass boundaries.
  - Distinct counts are about n.
  - A histogram of every 7th sample peaks at 40–52 ms, with a tail to 63 ms.
- **Width:** f64 is required. At 1 ps resolution on about 0.05 s, the f32 ULP (about 3.7 ns) would destroy the data.
- **Duplication:** I scanned all 364 downloaded files at the pass level. No identical pass appears twice, no pass shares its station and start time with another, and no records are shared across files. Only 3 pass pairs inside single files overlap.
- **Scope:** the cached 2021 listing has 365 dailies, of which 364 are pinned. The live `fr_crd_v2/lageos1/` listing shows only 2022–2026.
- **Rights:** I read the ILRS cite page text in the downloaded `ilrs_cite.html`. The EDC data page states no conflicting terms.
- **Novelty:** `novelty.py` URL, terms, type, instrument and archive searches all came back empty, apart from this candidate and unrelated term hits. The vocabulary shows no SLR entry; the nearest are `laser_range`, `intersatellite_ranging` and `gnss_carrier_phase`.
- **Build:** `build.sh` and the Python scripts use no network and contain no credentials.
