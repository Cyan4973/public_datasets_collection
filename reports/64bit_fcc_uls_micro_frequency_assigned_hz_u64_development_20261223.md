# FCC ULS Part 101 fixed-microwave assigned frequency uint64 development

## Outcome

Accepted `fcc_uls_micro_frequency_assigned_hz_u64` after one repair cycle.

The recipe collects the licensed transmit frequency of every distinct single-frequency assignment of the Part 101 fixed point-to-point microwave services in the FCC Universal Licensing System (ULS) weekly complete microwave database (`l_micro.zip`). The three services are:
- CF: common carrier fixed.
- MG: industrial/business microwave.
- MW: public safety microwave.

A distinct assignment is one frequency at one antenna of one location of one licence. Values are exact integer Hz, stored as little-endian `uint64`, with one sample per licence-grant year.

### Relation to the 32-bit sibling

The accepted 32-bit sibling `fcc_uls_lmpriv_frequency_assigned_hz_u32` uses the same FR.dat schema, but differs in three ways:
- **Source file:** `l_LMpriv.zip`, Part 90 land mobile.
- **Value lattice:** kHz-step channels below 4.29 GHz.
- **Microwave rows:** it drops its few microwave rows at or above 2^32 Hz.

This recipe is a separate service register with GHz-scale values on MHz-step Part 101 channel plans. 89.6% of its values need the upper 32 bits. The novelty kind is new content in a known modality.

### Strict v2 result

Strict v2 rates it STRONG:
- **Own best ratio:** 8.26, top op `zl.tokenize_numeric_sorted`.
- **Production gap:** -5.47%.
- **Nearest families:** `sec_fsd_shares_preferred_stock_shares_authorized_i64` at fdist 0.479, then `gharchive_actor_id` at 0.521.
- **Warnings:** no redundant series, sibling clones, fill warnings or interleave warnings.

### What the repair fixed

The first build emitted one value per FR row, and 74% of those rows were adaptive-modulation (ACM) transmitter-mode repeats of the same assignment. The repeat rate was about 1.0x for licences granted up to 2002 and 2.3-7.2x from 2012 on. That made two row-multiplicity regimes:
- adjacent repeats of 1-3% in early samples against 72-85% in recent ones;
- zlib ratios of 3-6x early against 13-21x recent.

The repair collapses these repeats on a documented assignment key.

## Source and rights

- **Source:** `https://data.fcc.gov/download/pub/uls/complete/l_micro.zip`, the weekly complete snapshot.
  - Last-Modified `Sun, 20 Dec 2026 17:01:38 GMT`, ETag `"c8ee9cd-66313b1c28660"`.
  - 210,692,557 bytes, 40 members.
  - counts member `File Creation Date: Sun Dec 20 12:00:29 EST 2026`.
- **What is fetched:** HTTP byte ranges only, about 34.7 MB:
  - the zip tail (262,144 B);
  - `counts`;
  - the `HD.dat` span (8.7 MB);
  - the `FR.dat` span (25.7 MB).
- **Validation:**
  - Local header, method, CRC32 and inflated size are checked against the central directory.
  - Line counts must equal the archive's `counts` member (FR 3,054,289, HD 368,497).
  - Field counts must be 30 (FR) and 59 (HD).
  - Every range request carries `If-Range` with the ETag, and the ETag is re-checked at the end.
- **Pinning:** the file is replaced weekly and the server keeps no old snapshots, so no checksum can be pinned.
  - The snapshot identity is recorded in `download_meta.json`.
  - verify checks manifest totals strictly for the pinned Last-Modified and prints a drift warning otherwise.
  - Same precedent as the lmpriv sibling.
- **License:** US Government work, public domain under 17 U.S.C. 105 ("Copyright protection under this title is not available for any work of the United States Government").
  - FCC Open Data catalog entry `x28i-i4z4`, "FCC Universal Licensing System (ULS)", attribution FCC Wireless.
  - License "Public Domain U.S. Government" (`USGOV_WORKS`, terms `https://www.usa.gov/government-works`).
  - Its access points are the ULS pipe-delimited download files.
- **Privacy:** `EN.dat`, which holds licensee names and addresses, is never fetched. Call signs and system ids are used only for the FR-HD join and are never emitted.

## Shape and conversion

- **Value:** FR.dat field 11, `frequency_assigned` (decimal MHz, 8 places).
  - Build: Hz = `Decimal(s) * 10**6`.
  - verify: integer-string arithmetic.
  - No rounding, no clipping, 0 fractional-Hz values.
- **Join:** each FR row is joined on `unique_system_identifier` to HD.dat (status, radio service code, grant date).
- **Selection by code and record shape, never by value:**
  - Services other than CF/MG/MW are excluded: 164,731 rows, mostly NN, AS, TP, PF, CT and TI.
  - Rows whose `frequency_upper_band` defines a band range are excluded: 8,192 rows.
- **Dropped and counted:**
  - grant date empty 277, placeholder before 1934 4;
  - blank frequency 42;
  - no HD match 0.
- **Out-of-band rows:** 2 rows (MW/MO UHF, 464.8 and 469.8 MHz, FR lines 43,461 and 43,462) are kept as published and listed. Build and verify are fatal above 2,000 such rows.
- **Transmitter-mode collapse:**
  - Key: `(unique_system_identifier, location_number, antenna_number, integer Hz)`.
  - First occurrence in published FR.dat order is kept.
  - 2,119,490 of 2,881,043 eligible rows are dropped: CF 1,224,139, MG 668,322, MW 227,029.
  - The same channel on another antenna, location or licence is kept.
- **Samples:**
  - One per HD grant year, in FR.dat order of first occurrence.
  - Sparse early years are pooled ascending until a pool holds 1,000 values: `grant_1980_1985`, `grant_1987_1988`, `grant_1989_1990`.
- **License statuses:** all kept, as published: A 400,359, C 275,294, E 81,362, T 4,538.

## Accepted output

- **Primary samples:** 40
- **Primary values:** 761,553
- **Primary bytes:** 6,092,424
- **Minimum sample:** 1,197 values (`grant_1986`)
- **Median sample:** 10,629.5 values
- **Maximum sample:** 65,592 values (`grant_2021`)
- **Distinct values:** 3,743 overall, 207 to 1,853 per sample
- **Top-value share per sample:** 0.8% to 4.7%. Most common overall: 10.755 GHz (12,328, 1.6%).
- **Adjacent-repeat share per sample:** 0.55% to 6.40%
- **Range:** 464.8 MHz to 39.925 GHz
- **Share at or above 2^32 Hz:** 89.6% overall, at least 44.4% per sample
- **Kept by service:** CF 407,364, MG 251,333, MW 102,856
- **Aggregate SHA-256** of the sample bytes in index order: `0d8a0da4afe0e9abc239b9d22ee1faa4e66419d02032c97e5653d6a52ff1ea58`

## Judge checks

- **Gate:** I ran `gate.py` myself: PASS, no warnings, the totals above.
- **verify.sh:** I ran it myself: VERIFY OK in 9.4 s.
  - Independent re-derivation with its own inflater, MHz-to-Hz conversion, assignment key and pooling.
  - Byte-for-byte sample comparison.
  - Manifest totals match the pinned snapshot.
  - build.sh reads only the local `.data/downloads` spans, and the build and verify scripts make no network calls.
- **Sample bytes:** I unpacked all 40 samples with `struct '<Q'`.
  - Ranges and lattices fit Part 101: 928 MHz MAS, 2, 6, 10-11, 17-19 and 21-23 GHz.
  - 100% are whole Hz and 95% are multiples of 1 kHz.
  - The upper dword takes values 0-9.
  - Per sample: zlib-9 3.1-9.1x, xz 3.9-11.6x, adjacent repeats 0.55-6.4%. Early and recent samples now look alike; there is no longer a split.
- **Own FR.dat re-parse:**
  - Same counts: 761,553 kept, 2,119,490 dropped.
  - Every dropped row differs from its kept twin only in mode or equipment fields: 26 frequency_number, 20 EIRP, 22 transmitter model, sometimes 21 make, 17 tolerance or 29.
  - The remaining same-frequency reuse at one location is 1.02-1.9x per grant year: genuine reuse on different antennas or paths.
- **README figures:** the 2017-2026 share of distinct assignments (478,252, 62.8%) matches my sum.
- **Rights:**
  - I fetched the FCC Open Data record myself (USGOV_WORKS, "Public Domain U.S. Government").
  - I confirmed the 17 U.S.C. 105 text on govinfo.
  - No credentials in any script.
- **Novelty:**
  - `novelty.py --terms` finds no other use of `l_micro.zip`; `--url` crashes on an unrelated malformed corpus URL, so I checked by grep.
  - `--type` lists only the 32-bit Part 90 sibling.
  - The downstream le-u64 corpus has no comparable family.
  - Driver Strict v2: STRONG, no redundant series or warnings.
- **Nit, not blocking:** the manifest description's "typical values 0.95-40 GHz" understates the 928 MHz MAS channels that the output contains.
