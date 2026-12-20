# Open Data BCN noise-network 1-minute LAeq uint16 development

## Outcome

Accepted `opendata_bcn_xarxasoroll_laeq_1min_ddb_u16`. It collects the
1-minute A-weighted equivalent continuous sound level (`Nivell_LAeq_1min`)
from the fixed terminals of Barcelona's municipal environmental noise
monitoring network (*Xarxa de monitoratge de soroll ambiental*) for calendar
2025. There is one sample per (installation, month), stored as little-endian
uint16 tenths of a dB.

No environmental sound-level family exists in the local corpus, the
registry or the downstream corpus. The accepted `opendata_bcn_bicing_*` and
`opendata_bcn_trams_*` recipes come from the same CKAN portal but are
different datasets and quantities (u8 bike counts and u8 traffic-state
codes). The closest acoustic families are underwater spectral densities in
dB (32-bit float), PCM waveforms, room impulse responses and infrasound. None
is an integrated street-level LAeq. Novelty kind: new quantity.

## Source and rights

- Source: Open Data BCN `xarxasoroll-equipsmonitor-dades` (CKAN package
  `919d1ce6-6d42-4feb-b2db-3a68ff065b7c`, organization Medi ambient)
- Inputs: 12 monthly `2025_MM<Mes>_XarxaSoroll_EqMonitor_Dades_1Min.zip`
  files, 663,717,881 bytes in total. Each is a single-member deflate ZIP
  holding a 392–467 MB CSV.
- Pinning: `sources.tsv` lists each CKAN resource id, its byte size (equal to
  the HTTP Content-Length), the ZIP member name, its uncompressed size and
  its CRC-32. `download.sh` fully decompresses each file and validates the
  header and the in-month first/last timestamps.
- Installation register `XarxaSoroll_EquipsMonitor_Soroll.csv`
  (`xarxasoroll-equipsmonitor-instal`, 112,516 bytes, sha256 `b0bc66d7…`):
  used for index annotation and for the coordinates of the co-location rule.
- License: CC BY 4.0 on both packages (CKAN `license_id = CC-BY-4.0`,
  `license_url = https://creativecommons.org/licenses/by/4.0/`). Attribution:
  Ajuntament de Barcelona / Open Data BCN.
- Access: anonymous direct download; no credentials. The data contain no
  audio and no personal data.

## Shape and conversion

Each monthly CSV (`Timestamp_UTC,Timestamp_local,Id_Instal,Nivell_LAeq_1min`)
is grouped by installation and ordered in time. The natural record is one
installation's contiguous block for one local calendar month.

Each level is published as decimal text with exactly one decimal (a 0.1 dB
grid). It is converted exactly, without floating point, to `int(ddd)*10 + d`.
The result is a lossless fixed-point integer in 0.1 dB(A).

- Ordering and duplicates: one value per distinct `Timestamp_UTC`, in time
  order. For a repeated timestamp the first published row is kept (638
  conflicting and 6 same-value duplicates over the year).
- Gaps: not filled and not resampled; gap statistics go to the index only.
- Two `Timestamp_local` forms: some newer terminals write `Timestamp_local`
  as a UTC `Z` string. It is accepted only when it equals `Timestamp_UTC`.
  This covers 114 samples, and verify finds 0 instant mismatches.

Dropped rows:

- 9,171 rows (0.010%) outside 20.0–130.0 dB or malformed, all from three
  faulty-terminal episodes: 7573 in April, 20007 in August–September, and
  726 in June.

Dropped series, out of 2,213 installation-months:

- 5 with fewer than 1,000 values;
- 0 constant;
- 0 stuck (one value covering 50% or more of minutes);
- 0 byte-identical;
- 63 co-located parallel twins. These share register coordinates and
  overlap in time by at least 50% of their span; the series with more
  values is kept. Examples: 9167/9808, 9767/20004, 8911/10066, 8906/20019.

Excluded scope:

- 2026, because its files jump to 227–349 MB from March, an unexplained
  regime change.
- 2024, the same regime and not needed for volume.
- The 2015–2023 hourly aggregates, a different quantity.

## Accepted output

- Source rows: 92,543,319 (12 months, 172–184 retained installations per month)
- Primary samples: 2,145 installation-months from 237 installations
- Primary values: 90,352,162
- Primary bytes: 180,704,324
- Minimum sample: 1,440 values (the README's "1,022" is stale)
- Median sample: 43,539 values
- Maximum sample: 44,701 values (October has 745 local hours)
- Value range: 200–1094 (20.0–109.4 dB). Per-sample distinct values range
  from 151 to 686, median 424.
- Largest top-value share: 0.120 (7573/2025_04); the median is 0.010.
- Aggregate decoded SHA-256 (concatenation in index order):
  `932cd2d0997f3a93e708482013b80b43618d832dc62a17d14063d268b5e343e0`
- Strict v2: verdict OK. Nearest family is `zenodo_nanopore_slow5_i16`:
  fdist 0.1395, d_bf 5.55%, c_top3 5.65%, gap 0.13% vs 0.16%. Best ratio
  2.149, top operation `zl.tokenize_numeric_sorted`. No redundant series, no
  sibling clones, no fill warnings and no interleave warnings.

## Judge checks

- `gate.py staging/opendata_bcn_xarxasoroll_laeq_1min_ddb_u16`: PASS, no
  warnings.
- I ran `bash verify.sh` myself: exit 0. All 12 months were re-derived
  independently and compared byte for byte, with `local_mismatch=0` in
  every month. Result: `VERIFY OK samples=2145 values=90352162
  bytes=180704324 median_values=43539`. build.sh and its scripts contain no
  network calls.
- Bytes, read with `struct '<H'`:
  - The 2025_04/7573 sample head (649, 531, 587, …) equals its raw CSV rows
    (64.9, 53.1, 58.7, …).
  - Random samples look like noisy diurnal series: means 53–62 dB, delta
    entropy 6.9–8.4 bits, zlib 1.5–1.7x.
  - The share of values ending in 0 is 0.096–0.104 at p1/p99 in every
    sample, so no terminal reports on a coarser 1 dB grid. Older and newer
    (Z-timestamp) terminals have the same median.
- Near-duplicate scan: index-aligned pairwise comparison of the gapless kept
  series.
  - 2025_07: 6,216 pairs, maximum equal-minute share 1.5%.
  - 2025_10: 2,346 pairs, maximum 2.5%. That pair is C València 275 vs 291:
    different coordinates on the same traffic street, hourly correlation
    0.98. That is natural correlation, not a clone.
  - In the raw 2025_04 CSV, twins 9808 and 9167 have different
    second-offsets and no common timestamps, confirming they are two real
    concurrent instruments.
- Residual defects, together about 0.006% of values:
  - 7573/2025_04 ends in a stuck-sensor tail: runs of 1,733 and 1,423 values
    at 28.5 dB and 1,395 at 36.6 dB, as published in the CSV. It is the
    only sample with a constant run of 60 or more (the next longest is 19).
  - 20007/2025_08 keeps 571 readings below 25 dB.
- Rights: I fetched CKAN `package_show` for both packages. Both report
  CC-BY-4.0, and all 12 pinned resource ids and sizes match `sources.tsv`.
- Novelty:
  - Terms-only `novelty.py` (xarxasoroll, LAeq, noise level, sound level,
    soroll, decibel, noise monitor) finds no registry or downstream hits.
  - `--type`, `--instrument` and `--archive` each return 0.
  - The vocabulary has no environmental sound-level type.
  - `novelty.py --url` crashed with a urlparse "Invalid IPv6 URL" error on
    another recipe's URL. URL novelty was checked instead by grepping the
    repository outside `.data` (xarxasoroll/LAeq appear only in this card
    and its ledger row) and the `datasets/*/manifest.toml` files (the portal
    host appears only in bicing and trams).
