# GOES-16 SEISS SGPS L1b solar-array current uint16 development

## Outcome

Accepted `noaa_ncei_goes16_seiss_sgps_l1b_solar_array_current_dn_u16`.

**What it is.** GOES-16 spacecraft electrical-power-subsystem telemetry: the measured return current of solar-array channels 1-4 (mnemonic `EPS_SA_CHAN_1_4_RETRN_I`, spelled `EPS_SA_CHAN_01_04_RETRN_I` from 2023-05-24 on).
- It is carried in every NOAA NCEI GOES-R SEISS SGPS Level-1b daily file as column 0 of `solar_array_current[86400,4]`.
- Values are native uint16 telemetry counts: a 12-bit ADC left-justified on a 16-DN lattice, sample-and-held about 4 s inside the 1-s product.

**Corpus position.**
- It is the first spacecraft housekeeping or engineering telemetry family in the corpus at any width, locally or downstream.
- Strict v2 measured it STRONG: the nearest family is `bbbc021_microscopy_u16` at fdist 0.891.
- It is distinct from the accepted `noaa_goes16_xrs_1s_flux_f32`. That recipe uses the same NCEI host, but a different product (EXIS L2), a different quantity (X-ray flux) and a different width.

## Source and rights

- **Source:** `https://data.ngdc.noaa.gov/platforms/solar-space-observing-satellites/goes/goes16/l1b/seis-l1b-sgps/YYYY/MM/ops_seis-l1b-sgps_g16_dYYYYMMDD_v0-0-0.nc`
  - Anonymous HTTPS.
  - Algorithm `OR_SEIS-L1b-ALG-SGPS_v01r00`.
- **Inventory:** every 7th UTC day from 2020-01-01, the first archived GOES-16 SGPS day, to 2025-04-02.
  - 275 of 1,920 archived days, all present upstream.
  - Sizes and SHA-256 are pinned in `files.tsv`.
  - Download: 1,062,137,594 B.
- **Rights:** U.S. Government work (NOAA/NESDIS; 17 U.S.C. 105).
  - The NCEI ISO 19115 record `gov.noaa.ncei.swx:seis-l1b-sgps-goesr` holds only:
    - a citation request in otherConstraints;
    - the NCEI liability disclaimer;
    - a provisional-maturity no-warranty useLimitation.
  - It states no use restriction. NCEI filled this SGPS-identified record with MPS-HI title and abstract text; that is a metadata copy error on their side.
  - Every file carries `institution = DOC/NOAA/NESDIS...` and `license = "Unclassified data."`. Download, build and verify all check both.
  - The same basis was accepted for `noaa_goesr_suvi_l2_thematic_map_feature_class_u8`.
- **Citation:** *GOES-R SEISS SGPS L1b Data in Daily Aggregations*, NOAA NCEI.

## Shape and conversion

**Natural record.** One GOES-16 SGPS L1b daily file, which is one UTC day.

**Decoding.**
- The pure-stdlib `h5lite.py` reader, copied unchanged from `noaa_cdr_seaice_conc_nh_daily_u8` (sha256 `f4ad5f14...`), decodes superblock v0 (2020 to early 2021) and v2 files.
- For each file the recipe reads the 43 shuffle+deflate chunks (2048,4,2) from the v1 chunk B-tree.
- Each chunk must inflate to exactly 16,384 B; it is then un-shuffled, truncated to 86,400 rows, and column 0 is taken.
- The result is written as 86,400 little-endian uint16 values, unchanged: no lattice shift, no conversion to amperes, no interpolation.

**Per-file checks.**
- Datatype, shape, filters, chunk dims.
- Variable attributes: `units=count`, the exact long_name, `_FillValue=65535`, `valid_range=[0,65534]`.
- G16 / GOES-East globals, and that the dataset name and date match the filename.
- `product_time` inside the UTC day.
- The group-1 channel label.

**What is left out.**
- Columns 1-3 (groups 5-8, 9-12 and 13-16): statistically near-identical siblings.
- All particle-flux variables.
- The other SEISS/EXIS carriers of the same telemetry.
- GOES-17/18/19.

**Missing values and day policy.**
- Fill (65535) is kept in place, so every sample stays aligned to the UTC second.
- A day is dropped if more than 50% of it is fill or it has fewer than 10 distinct valid values. Build and verify apply this rule identically.

## Accepted output

| Item | Value |
|---|---|
| Inventory days | 275 |
| Kept days | 274 |
| Excluded | 1 (2020-07-22, fill fraction 0.684) |
| Primary samples | 274 × 86,400 values × 2 B |
| Primary values | 23,673,600 |
| Primary bytes | 47,347,200 |
| Fill values in kept days | 108,593 (0.46%) |
| Days with any fill | 90 |
| Worst kept day | 2021-03-10, 33.4% fill: one contiguous 28,860-s block before the archive gap of 2021-03-11..14 |
| Valid code range | 1488..31632 DN |
| Off-lattice values | 0 |
| Distinct valid values per day | min 35, median 47, max 890 |
| Kept days with eclipse dips (< 10,000 DN) | 70 |
| Unique sample hashes | 274 of 274 |
| Aggregate decoded SHA-256 (samples in index order) | `083b1c2ed5573e0a5a427bf50311614bcbad9ce7d18ae23f1aded5cb516e5493` |

Strict v2 (driver):

| Metric | Value |
|---|---|
| Verdict | STRONG |
| best_bf | 16.94 |
| Top op | `zl.delta_int` |
| gap_pct | -0.21 |
| Mode share | 0.212 |
| Nearest family | `tr_ood:bbbc021_microscopy_u16` (fdist 0.891, d_bf 1.51) |
| Warnings | no redundant, sibling, fill or interleave warnings |

## Judge checks

**Gate.** `gate.py` PASS with no warnings.

**Verify.** I re-ran `verify.sh` myself: exit 0 in 5.3 s.
- The selftest passed.
- 275 files were re-decoded through the creation-order index with a two-lane gather.
- Every sample was byte-compared.
- The policy excluded exactly 2020-07-22.

**Independent decode.** From `/tmp/autocollect/<id>/` I decoded 4 source files with my own unshuffle: 2020-03-11 (superblock v0), 2022-07-06, 2024-10-09, and 2021-03-10 (high fill).
- Column 0 equals the stored sample byte for byte in all four.
- Columns 1-3 have near-identical statistics: min/max/distinct/zlib nearly equal, and correlation 1.0 on eclipse days, 0.69-0.72 on sunlit days.

**Bytes.** I checked 10 spread dates with `struct`.
- Every valid value is a multiple of 16.
- Run lengths are dominated by 4, the sample-and-hold of the native 1-s product.
- Levels follow the season and array ageing smoothly over 5 years, and stay continuous across the 2023-05-24 change in label spelling.
- Eclipse dips appear at 04-05 UTC in equinox seasons.
- The outlier days hold real events: 2022-11-23 dips to 4208 at 10-11 UTC, and 2024-10-02 dips at 15-16 UTC, consistent with that day's annular-eclipse penumbra.
- Nothing is degenerate or concatenated.

**Rights.** I fetched the NCEI ISO record myself and confirmed its constraint texts, and the MPS-HI copy error. No credentials appear in any script.

**Novelty.**
- `novelty.py --url` crashes on a malformed URL in some other recipe. I ran a /tmp copy that only catches that `ValueError`.
- The only URL match is the XRS recipe (different product).
- No term hits for `solar_array_current`, `seis-l1b`, `sgps`, `EPS_SA` or housekeeping telemetry, locally or downstream.
- `--type`, `--instrument` and `--archive` each return 0.
- I label this `new_quantity`, not the card's `new_modality`, because 1-D ADC sensor telemetry is a known modality.

**Volume.** The 4.5% extraction ratio is in line with the accepted GLM recipe (5.4%), and SGPS is the leanest 1-s carrier. Sampling one day in seven is a reasonable diversity-per-byte bound; the full archive would be about 7.4 GB of downloads.

**Wording errata, not blocking.** The README and manifest say:
- the `01_04` label spelling starts in "2024": it starts on 2023-05-24;
- superblock v0 covers only the 2020 files: it also covers 19 weekly days in early 2021;
- in the manifest description, the sunlit floor is about 29,000 DN: solstice levels reach about 26,500 DN.

The code handles all of these correctly.
