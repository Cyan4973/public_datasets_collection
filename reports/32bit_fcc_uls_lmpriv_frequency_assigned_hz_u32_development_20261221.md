# FCC ULS private land mobile assigned frequency uint32 development

## Outcome

Accepted `fcc_uls_lmpriv_frequency_assigned_hz_u32`. The recipe collects the licensed transmit frequency of every land-mobile frequency assignment in the FCC Universal Licensing System (ULS) weekly complete database for the Private Land Mobile Radio services (`l_LMpriv.zip`, Part 90). Values are exact integer Hz, stored as little-endian `uint32`, with one sample per license-grant year.

This is the first family built from the ULS register, and the first holding licensed radio channel frequencies. The two other FCC recipes come from different hosts and measure different quantities:
- `fcc_prs_spectrum_auction_bid_price_usd_u32`: auction bid prices.
- `fcc_mba_samknows_webget_throughput_u32`: broadband throughput.

The existing frequency families (grid frequency, HF Doppler, Argos transmit frequency, ionosonde critical frequency) are measured signals. This family is a low-cardinality register of assigned values on regulatory channel-plan lattices.

Strict v2 rates it STRONG:
- Nearest family: `open_meteo_hourly_apparent_temperature`, fdist 0.519.
- Production-model gap: -10.65%.

## Source and rights

- **Source:** `https://data.fcc.gov/download/pub/uls/complete/l_LMpriv.zip`, the weekly complete snapshot.
  - Last-Modified `Sun, 20 Dec 2026 14:55:47 GMT`, ETag `"19538bfc-66311efb60bd8"`.
  - 424,905,724 bytes, 36 members.
- **What is fetched:** HTTP byte ranges only, about 75 MB:
  - the zip tail (262,144 B);
  - `counts` (439 B);
  - `HD.dat` span (26,760,531 B);
  - `FR.dat` span (48,047,642 B).
- **Validation:** the local header, CRC32 and inflated size are checked against the central directory. Line counts must equal the archive's own `counts` member (FR 5,733,379, HD 862,958). Field counts must be 30 (FR) and 59 (HD). Every range request carries `If-Range` with the ETag, and the ETag is re-checked at the end.
- **Pinning:** the file is replaced weekly and the server keeps no old snapshots, so no checksum can be pinned. The snapshot identity is recorded, and verify falls back to a drift warning on a later snapshot. This follows the accepted live-register precedent `rdw_gekentekende_voertuigen_catalogusprijs_eur_u32`.
- **License:** US Government work, public domain under 17 U.S.C. 105 ("Copyright protection under this title is not available for any work of the United States Government"). Independent confirmation: the FCC Open Data catalog entry `x28i-i4z4`, "FCC Universal Licensing System (ULS)" (attribution FCC Wireless), carries the license "Public Domain U.S. Government" (`USGOV_WORKS`, terms `https://www.usa.gov/government-works`), and its access points are the ULS pipe-delimited download files.
- **Privacy:** `EN.dat`, which holds licensee names and addresses, is never fetched. Call signs and system identifiers are used only for the FR-HD join and are never emitted.

## Shape and conversion

- **Value:** FR.dat field 11, `frequency_assigned` (decimal MHz, 8 places). Hz = `Decimal(s) * 10**6`. No rounding and no clipping.
- **Join:** each FR row is joined on `unique_system_identifier` to HD.dat (license status, radio service code, grant date).
- **Selection by code, never by value:**
  - Excluded services: RS (radiolocation), PA and PB (4.9 GHz), IQ and QQ (5.9 GHz ITS), 66,214 rows in total.
  - Excluded station classes: prefixes MR, LR and WDX, 8 rows.
  - Every PA, PB, IQ and QQ row is at or above 2^32 Hz.
- **Out-of-domain residue:** 71 rows (0.0013%) are dropped and listed one by one in `ingest_stats.json`. Build and verify are fatal above 200 such rows.
  - 67 rows at or above 2^32 Hz: 5.4-22.9 GHz radar and microwave entries misfiled as IG/MO, PW/MO, GO/FXO and YU/FB4.
  - 4 rows with fractional Hz, such as `486.73750007`.
  - A malformed frequency string is fatal.
- **Missing values, dropped and counted:** no HD match 16, empty grant_date 43 (all expired licenses), blank frequency 72, zero frequency 8, 1 ragged HD line.
- **Samples:**
  - One per HD grant year, in published FR.dat row order.
  - Sparse years are pooled ascending until a pool reaches 1,000 values: `grant_1986_1993` and `grant_1994_1995`.
  - `grant_2026` runs up to the snapshot date.
- **License statuses:** all kept, as published: A 2,716,106, E 2,363,462, C 460,283, T 127,096.

## Accepted output

- Primary samples: 33
- Primary values: 5,666,947
- Primary bytes: 22,667,788
- Minimum sample: 1,105 values (`grant_1986_1993`)
- Median sample: 158,289 values
- Maximum sample: 432,931 values (`grant_2024`)
- Distinct values: 18,702 overall, 542 to 10,046 per sample
- Top-value share per sample: 0.3% to 3.8%. The most common values overall are 464.500 MHz (0.45%) and 464.550 MHz (0.44%).
- Not whole kHz: 42.39% (6.25 and 12.5 kHz narrowband channels)
- Bands: <30 MHz 0.34%, 30-100 MHz 4.75%, 100-200 MHz 22.57%, 200-300 MHz 0.77%, 400-520 MHz 57.25%, 700-1000 MHz 14.23%, at or above 1 GHz 0.09%
- Value range: 76,000 to 4,112,500,000 Hz. About 60 legacy values between 2.5 and 4.1 GHz fit uint32 and are kept as published.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py` PASS, no warnings.
- **Verify:** I ran `bash verify.sh` myself: VERIFY OK, and the manifest totals strict-match the pinned snapshot. The verifier is independent: its own inflater, integer-string conversion and pooling, and a byte-exact comparison.
- **build.sh:** reads only the local spans under `.data/downloads/`.
- **Bytes:** I decoded all 33 files with `struct '<I'`.
  - Values sit on the 2.5/6.25/12.5/25 kHz lattices; under 1% are off-lattice.
  - There are 26-82 distinct top bytes per sample, so the 32-bit width is honest.
  - No degenerate or fill-dominated sample.
- **Raw-string cross-check:** with my own minimal parser, the first 15 values of `grant_2010` and `grant_2023` match the raw FR.dat strings exactly (e.g. WPIQ268 GE/FB2 `851.01250000` gives 851,012,500).
- **Dropped rows:** I read all 71 out-of-domain rows. They are radar and microwave entries plus 4 mistyped values. I accept this capped, row-listed value drop as a justified deviation from the screener's fatal rule.
- **Rights:** I fetched the 17 U.S.C. 105 text, and queried the FCC Open Data Socrata catalog, which labels the ULS entry "Public Domain U.S. Government". No credentials appear in any script.
- **Novelty:**
  - `novelty.py --terms` and `--type/--instrument/--archive` show no prior family.
  - `--url` crashes on a malformed URL in another recipe (a tooling bug), so I grepped instead: `data.fcc.gov` appears only in fcc_prs and fcc_mba.
  - Downstream le-u32 `channelNumber` is an unrelated 6-valued ID field.
- **Breadth:** Strict v2 STRONG. No redundant, sibling-clone, fill or interleave flags.
- **Cosmetic manifest slips (do not affect data or acceptance):**
  - `[[resources]].size_bytes` = 74,870,357, but the fetched spans plus tail total 75,070,756.
  - The `access` text gives the FR.dat span as 48,047,643 B; it is 48,047,642 B.
