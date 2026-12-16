# MAVEN NGIMS L1B neutral-mode raw detector counts (uint32)

Raw pulse-counting detector counts from the MAVEN **Neutral Gas and Ion Mass
Spectrometer** (NGIMS, NASA GSFC quadrupole mass spectrometer), recorded during
its neutral-mode periapsis passes through the Mars upper atmosphere. Each
sample is the integer `counts` column of one Level-1B `osnb` orbit-pass
product from the NASA PDS Atmospheres Node, in file order, stored as raw
little-endian `uint32`.

- Source: <https://atmos.nmsu.edu/PDS/data/PDS4/MAVEN/ngims_bundle/l1b/>
  (bundle `urn:nasa:pds:maven_ngims`, collection `l1b`, product version 9.1)
- License: CC0-1.0, under NASA's science data license for NASA-led mission data
  (<https://science.data.nasa.gov/about/license>). The PDS labels carry no
  restrictive notice.
- Scope: 155 periapsis passes from 2014-11-16 to 2017-11-06. They come from
  170 osnb products picked evenly by TID from the 2,468 in
  `collection_ngims_l1b_inventory.csv`, minus 15 high-altitude passes (see
  below). The split is 6 in 2014, 44 in 2015, 60 in 2016 and 45 in 2017. The
  download is 2,295,736,825 bytes. The primary output is 6,365,297 values
  (25,461,188 bytes), with 26,137-43,726 values per sample (median 40,556).

## Material

Each L1B row is one integration of about 30 ms at one mass-to-charge setting.
The instrument steps through its neutral mass table (m/z 2-46, plus table
codes 162-344, repeats and occasional extended scans). It alternates blocks of
**closed-source neutral (`csn`)** and **open-source neutral beaming (`osnb`)**
tuning, both on the same detector. The two tunings are kept interleaved in
file order: that interleaving is the instrument's own measurement cycle, and
both blocks hold the same quantity (raw counts per integration, same detector,
multiplier 2, filament 2). Values are heavy-tailed. Across the 155 passes,
23.9% of the values are zero, 2.80% are above 65,535 and the maximum is
423,665, so the upper bytes of uint32 are genuinely used. One pass (TID 17764,
2015-11-03, periapsis 154 km) has a maximum of only 6,628. It is a natural
low-signal pass and is kept.

Not collected: ion-mode products (`osion`, `ibion`, `obion`), housekeeping
(`cal-*`), raw packets (`l1a`), derived densities (`l2`/`l3`), and the derived
rate columns (`cps_*`, `bkgd`). MASS and the time stamps are not emitted. Each
sample is aligned row-for-row with its source CSV, so they can be re-derived
from the pinned source.

## Homogeneity policy

Every row of a kept file must have `focus_mode` ∈ {csn, osnb},
`multiplier` = 2 and `filament` = 2. A file that breaks this anywhere is
excluded whole and listed in `filtered/<id>/ingest_stats.json`, so two gains
are never mixed. More than 10% of files excluded is fatal. All 155 files pass
(0 excluded).

**Periapsis passes only.** Every file's minimum `alt_iau` must be below
500 km, otherwise build and verify fail. The realized range is 120-181 km,
recorded per sample as `min_alt_km`. The osnb collection also holds
high-altitude background passes at 4,300-6,000 km that never reach the
atmosphere. Their counts top out at a few thousand, a different regime. From
2017-11 on, NGIMS periapsis science runs in ion mode (`osion`), and the
roughly 2 osnb products per month that remain are all such high-altitude
passes. The first download used the original 170-file selection. It held 15
of these passes (TIDs 16551, 17127 and 22395 from 2015-2017, plus all 12
post-2017 picks). They were found at build time by altitude, not by counts
values, and removed from `files.tsv` (`scripts/select_files.py`,
`HIGH_ALTITUDE_TIDS`). So the dataset covers 2014-2017 only.

## Files

- `discover.sh` + `scripts/select_files.py`: documents how `files.tsv` was
  resolved. Steps: the inventory, the selection rule, HEAD for the exact
  served size, and the PDS4 label for the record count and header length. The
  label `file_size` is stale (a few hundred bytes off) and is not used.
- `files.tsv`: the 155 pinned products (TID, directory, file, size, records,
  header bytes, start/stop UTC).
- `download.sh`: resumable curl passes (3 parallel, retry on all errors; the
  server often sends empty replies on new connections). It promotes a `.part`
  file only at the pinned size and after a full decode, then re-checks
  everything.
- `build.sh` → `scripts/ngims.py build`: writes the samples, the index
  (`index/<id>/samples.jsonl`) and the ingest stats.
- `verify.sh` → `scripts/verify_ngims.py`: an independent csv-module parse by
  header name. It byte-compares the samples and checks the index, the
  exclusions and the manifest totals. It rejects degenerate samples.
- `scripts/selftest_ngims.py`: a synthetic self-test of both decoders. It runs
  first in every script.

## Notes

- The number in the file name is the experiment **TID**, not the orbit. The
  `orbit` column (for example 2606 for TID 18712) is recorded in the index as
  `orbits`.
- The 2016/10/ Apache listing fails on the server, but the files in it are
  served normally. The selection uses the collection inventory, not the
  listings.
