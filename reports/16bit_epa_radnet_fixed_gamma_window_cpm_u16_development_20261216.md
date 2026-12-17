# EPA RadNet fixed-monitor gamma window count rates uint16 development

## Outcome

Accepted `epa_radnet_fixed_gamma_window_cpm_u16`. It holds hourly gross gamma count rates (counts per minute) in two fixed energy windows, R02 and R05, of the NaI(Tl) gamma spectrometer on US EPA RadNet near-real-time fixed air monitors. Each window is its own native-integer uint16 series, with one sample per station-year.

This is the corpus's first environmental fixed-site gamma-spectrometer window count-rate family. The nearest related local material is `safecast_bgeigie_nano_cpm_u8`, which holds mobile Geiger-tube total CPM at 8 bits: a different instrument, quantity and width. There is no RadNet or EPA radiation material locally, in the registry, in the ledger, or downstream.

## Source and rights

- Source: the US EPA RadNet CSV File Downloads page, https://www.epa.gov/radnet/radnet-csv-file-downloads.
- 140 per-station multi-year zips: 136 under `/system/files/other-files/2026-02/`, 4 under `/2025-02/`.
- Download size: 283,975,358 bytes in total.
- Pinning: each zip's size and SHA-256 are pinned in `sources.tsv` and enforced by `download.sh`, which also CRC-tests each zip and checks member names and headers.
- The year-to-date REST CSVs are never fetched because they change.
- License: US Government work, public domain. The EPA Data License (https://edg.epa.gov/EPA_Data_License.html) says: "Unless otherwise specified, all data produced by the U.S EPA is by default in the public domain and is not subject to domestic copyright protection under 17 U.S.C. § 105." The RadNet page states no other terms.
- Content: environmental radiation monitoring, with no personal data.

## Shape and conversion

- **Natural record.** One station-year CSV member (`<ST>_<CITY>_<YYYY>.csv`) inside the station zip.
- **Columns.** `GAMMA COUNT RATE R02 (CPM)` and `GAMMA COUNT RATE R05 (CPM)` are selected by normalized header name.
- **Values.** Published values such as `1907.00` are integrality-checked and stored as little-endian uint16 in source row order. Values are never clipped, edited or imputed.
- **Row filter.** It applies to R02 and R05 together, so the two series stay aligned:
  - `STATUS` must be APPROVED; every 2012+ row was.
  - The timestamp must be valid and inside the member's year.
  - Values must be non-blank, integral, and in 1..65535.
  - Dropped: 263,405 blank rows, 329 non-integral, 243 all-zero fault rows, and 1 value above 65,535 (Providence 2025-12-30, 82,625 CPM).
- **Station-year policy.**
  - Year ≥ 2012, because the windows were redefined around 2010-2011; 516 earlier members are excluded.
  - At least 2,000 kept rows: 45 station-years dropped.
  - q = median(R05)/median(R02) must be within 1.25x of the network median 0.0911: 94 dropped.
  - Each channel's median must be within 1.5x of the median of the station's other surviving years: 61 dropped.
  - At least 20 distinct values per channel: 0 dropped.
- **Zip members.** 3 misfiled members of other stations were skipped (each exists in its owning station's zip), along with 1 byte-identical duplicate copy. All skips and drops are logged under `filtered/<id>/`.
- **Excluded channels.** R03 was left out as a Strict v2 sibling clone of R02. R04 and R06-R09, and the derived dose-equivalent rate, are not emitted.

## Accepted output

- Station-year members selected: 2,428. Candidates after the year cut and row filter: 1,867.
- Station-years kept: 1,712, from all 140 stations, covering every year 2012-2025 (109-134 per year).
- `radnet_gamma_r02_cpm_u16`: 1,712 samples, 12,583,629 values, 25,167,258 bytes. Station-year medians 641-5,102 CPM; maximum value 61,254 (one APPROVED burst, kept).
  - Aggregate SHA-256 (sorted concatenation): `3d7726eba9711226bce18245012155385218ec3c98322784fb420a90fa09aef5`
- `radnet_gamma_r05_cpm_u16`: 1,712 samples, 12,583,629 values, 25,167,258 bytes. Medians 71-432 CPM; maximum 1,432.
  - Aggregate SHA-256: `b4c679484fe8b78f47ce1feb5847c1d19432525fbe701b82f3621474f378288e`
- Total primary: 3,424 samples, 25,167,258 values, 50,334,516 bytes.
- Sample length: 2,084 to 8,686 values, median 7,732.5.
- Strict v2: OK.
  - R02: best_bf 1.97, top op delta_int, gap +0.47%. Nearest is chesscom_blitz_rating_u16 at fdist 0.250.
  - R05: best_bf 3.12, gap -0.29%. Nearest is local bike_sharing_uci bike_casual at fdist 0.1585 (d_bf 0.146, c_top3 0.146), not a clone.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** I re-ran `tools/autocollect/gate.py`. PASS with no warnings.
- **Verify:** I ran `verify.sh` myself. OK in 85 s. It re-derives all members with an independent Decimal/regex parser, re-applies the station-year policy, and compares samples, index and manifest counts byte for byte.
- **Download pinning:** all 140 SHA-256 values in `sources.tsv` match `sha256.observed.tsv` from the latest driver download.
- **Local-only build:** `build.sh`, `verify.sh` and the Python scripts contain no network calls.
- **Credentials:** none in any script.
- **Bytes** (stdlib `struct`, 11+ samples plus full-population scans):
  - Levels and noise fit physical background gamma CPM.
  - u16 width is honest: R02 uses 10-13 bits, and 22% of R05 values exceed 255.
  - No duplicate samples or prefixes, and mode share is at most 5.6%.
  - Raw CSV rows for RI_PROVIDENCE_2025 match the stored values, including the kept outlier.
- **Rights:** I fetched the EPA Data License page myself and confirmed the public-domain statement. The RadNet CSV page states no other license.
- **Channel meaning:** EPA's RadNet near-real-time FAQ confirms the CSVs carry per-channel gamma gross counts per minute, reviewed by EPA scientists before publication.
- **Novelty:** `novelty.py` found no URL or term matches outside this candidate. The type, instrument and archive queries each returned 0. Vocabulary neighbours (Safecast Geiger u8, BATSE i16, airborne gamma f32) are distinct.
- **Homogeneity notes:**
  - The q histogram of candidate station-years has a compact body from 0.08 to 0.11, and the 1.25x cut sits in a natural gap on the high side.
  - Intra-year detector or window steps that the year-level filters cannot see (NC_CHARLOTTE_2016 mid-year halving, AR_LITTLE_ROCK_2020 dip, AR_LITTLE_ROCK_2022 R05 blocks) affect about 0.2% of values. Measured with weekly block medians: 0.23% of values in blocks with q more than 1.5x off, 0.19% in blocks with level more than 1.5x off. Accepted as a residual.
- **Cosmetic follow-up (not blocking):** the README series table and width line still carry probe-era typical ranges (~1,000-3,300 / ~90-290 CPM medians; R05 "about 50-850"). The "Realized output" section and the manifest give the correct realized numbers.
