# MetaboLights MTBLS13712: Agilent 6890 GC + 5975 MSD full-scan centroid m/z words (uint16)

The primary series holds the native ChemStation **m/z words** (m/z × 20, i.e. a
0.05 Th lattice) of every detected ion, in every electron-impact full-scan
spectrum. There is one sample per GC-MS injection, for all 333 experimental runs
of MetaboLights study
[MTBLS13712](https://www.ebi.ac.uk/metabolights/MTBLS13712). The study is
*Cuticular hydrocarbon profiles of Formica sanguinea and their Formica fusca
slaves over the colony development*: hexane extracts of ant cuticles, Agilent
6890 GC on a DB-5ms column, Agilent 5975 single-quadrupole MSD, EI, acquired
2018-2022.

## License

CC0 1.0. `i_Investigation.txt` contains `Comment[License]<TAB>CC0 1.0 Universal`.
`download.sh` re-fetches the file on every run and fails unless that exact single
line is present, the Study Identifier is `MTBLS13712`, and the Study Design Type
lists `Agilent 6890 GC` and `Agilent 5975 MSD`.

## Why the m/z word is a primary measurement here

In `metabolights_mtbls13943_agilent_gcms_abundance_codes_u16`, the mass word is
emitted as an *auxiliary* series. There it serves as alignment metadata for that
recipe's primary, the packed abundance codes. This recipe makes the opposite
choice, deliberately.

- The word is the **centroid m/z of each ion the quadrupole detected above
  threshold** (threshold 150, scan 40-600 Th in `acqmeth.txt`). It has
  genuine magnitude meaning: nominal fragment mass plus a mass-defect offset.
  For the long-chain cuticular hydrocarbons that dominate these extracts, the
  offset grows with mass. Which ions appear changes scan by scan with the
  eluting compound. It is a measured spectrum coordinate, not an index.
- This is a different study, different files and a different instrument
  generation (6890/5975, `MSD` model string, method
  `D:\MSDCHEM\1\METHODS\TH_STD_AUTO.M`) from MTBLS13943 (5977B, `ScanSIM_Trp_MSTFA_2`).
  The m/z word of this format is not a primary anywhere in the corpus.
- The interleaved **abundance words are not emitted**, not even as auxiliary.
  They are the format line already collected as the MTBLS13943 primary, and
  emitting them would make this recipe a width/format clone. They are decoded
  only to check every scan's stored TIC, which validates the pair framing.

### Probed regime

Four complete runs were decoded with the recipe parser: TW322 (smallest),
TW003, TW253a and TW108 (largest), with 69,154 to 1,773,508 peaks each.

- Observed m/z words 800..11998 (m/z 40.0-599.9); 699-4,790 distinct codes per
  run; the most frequent code takes at most 5.8% of a run's peaks.
- `xz -9` 3.4-3.9x and `zlib -9` 2.6-3.1x on the little-endian stream. The
  scout measured xz 3.23x on a 129k-value prefix of TW003. For comparison, the
  abundance words of the same runs give xz 1.35-1.64x.
- Code mod 20 clusters on {0, 18, 2} for 85-93% of peaks in TW322, TW003 and
  TW253a, and 58% in the hydrocarbon-rich TW108, where 2/4/6/8 dominate
  (larger mass defects).
- Within a scan the words strictly descend. The most frequent deltas are 20,
  18 and 22, then 40, 42 and 38. Scans average about 19 peaks (max about 127),
  so each run is a sequence of short descending runs.

## Files and format (re-verified, not copied from MTBLS13943)

`FILES/RAW_FILES/` holds 342 ZIP archives: 333 `TW*` experimental runs and 9
`STDH*` alkane-standard injections, which are **excluded**. Every archive
holds one `<run>.D/` directory with `DATA.MS` (DEFLATE, general-purpose flag
0x808: data descriptor plus UTF-8 name), `acqmeth.txt`, `tic_front.csv` and ini
files. `discover.sh` matches the member name case-insensitively against
`<run>.D/DATA.MS`. All 333 runs are upper-case `DATA.MS`.

`DATA.MS` layout (big-endian), checked for every run by the decoder:

| offset | content |
| --- | --- |
| 0x000 | pascal `2` (version) |
| 0x004 | pascal `GC / MS DATA FILE` (upper case in this study; MTBLS13943 has `GC / MS Data File`) |
| 0x018 | pascal data name, space padded, must equal the run name |
| 0x0D0 / 0x0E4 | MS model `MSD` / method `TH_STD_AUTO` |
| 0x104 | u32 index start word, index start = 2w-2 |
| 0x10A | u16 data start word, data start = 2w-2 (5768 in all runs) |
| 0x116 | u32 scan count (8473 in all runs) |

Each scan record has these fields:

- `u16 wc` (= 14 + 2·npairs)
- `u32 rt_ms`
- `u16 wc-8`, `u16 1`, `u16 0`
- `u16 npairs`
- base-peak pair
- npairs × (`u16 mass word`, `u16 abundance word`)
- `u16 5`, `u16 4`, `u16 TIC hi`, `u32 TIC lo`

After the last scan come two N × 12-byte index tables, (start word, rt, TIC)
and (start word, rt, other), then fewer than 512 zero bytes of padding to a
512-byte multiple. This layout differs from the MTBLS13943 v2 files, which end
with a single index table and no padding.

The decoder (`scripts/mtbls13712_gcms.py`) fails a run unless every one of
these holds:

- the header strings and offsets above
- every record consumes exactly its size field, with the fixed header and
  trailer words
- retention times strictly increase
- m/z words strictly descend within each scan and stay within 800..12000
- the decoded abundance sum is within 1% (+npairs) of the stored TIC
- the scan chain ends exactly at the header's index start
- both index tables agree with every scan (start word, rt, TIC)
- only zero padding follows

Before every download, `download.sh` runs a self-test on a synthetic
`DATA.MS` inside a real ZIP. It checks plain and data-descriptor members and
rejects 10 structural and 2 integrity corruptions.

A prefix probe decoded the first 16 KiB of all 333 members. Every header
matches: data name = run, `TH_STD_AUTO`, `MSD`, 8473 scans, data start 5768.
In every run, the uncompressed size equals index start + 24·N rounded up to
512, so no header-declared truncation was found.

## Source damage

MTBLS13943 had CRC-consistent `data.ms` files that were zero-filled to EOF. Full
members were decoded here for only 4 runs, all clean, so the remaining runs are
checked at download time. `download.sh` separates the two kinds of failure:

- **Integrity** failures (wrong Content-Range, local header, DEFLATE end, data
  descriptor, size or CRC32) are retried and resumed, and are fatal after 6
  attempts.
- **Source damage** is a CRC-valid member that fails the strict decode. Such a
  member is moved to `downloads/<id>/quarantine/` with its error message. The
  other runs still finish, then the script fails and lists the damaged runs.

Such runs are then excluded from `members.tsv`, from `discover.sh` `EXCLUDE`
and from the expected totals, and documented here. They are never padded or
repaired. No damaged run is known at authoring time.

## Acquisition

`download.sh` makes one HTTP range GET per run. The range covers the local
header, the DEFLATE data and the 16-byte data descriptor, and ends right before
the next member's local header. Offsets, sizes, CRC32, member name and archive
size are pinned in `members.tsv`, which `discover.sh` produced from 8 KiB
suffix ranges on each central directory.

The total is 333 members and 570,229,493 bytes. The run fetches members
sequentially: parallel requests drew many 503s during probing.

Every response must be a 206 whose Content-Range ends at the pinned range end
with the pinned archive size. Partial transfers are resumed with a suffix range
into `.part` files. A member is renamed into place only after the full
integrity and decode check.

The EBI host sits behind the local fwdproxy, which intermittently answers HTTPS
CONNECT with 503. Each request therefore tries `https://` briefly and falls
back to `http://` for the same path. Integrity rests on Content-Range, CRC32 and
the decode, not on TLS. Transfers are bounded by `--speed-limit 1024
--speed-time 120`, never by `--max-time`. Validated members are cached across
re-runs (`FORCE_DOWNLOAD=1` refetches).

## Output

| series | role | content |
| --- | --- | --- |
| `mz_codes_u16` | primary | m/z words of all scans of one run, scan order, descending within scan, uint16 LE, `<run>.bin` |
| `scan_pair_counts_u16` | auxiliary | npairs per scan (8473 per run, including empty scans), the scan boundaries of the primary |
| `scan_retention_ms_u32` | auxiliary | retention time per scan, ms |

The expected scope is 333 samples, about 160 M primary values (about 321 MB),
with a median of about 420k values per run. The range runs from about 69k
values (TW322) to 1.77M (TW108). Runs are natural records and are not sharded.
`total_size_bytes` is filled from the realized build.

`verify.sh` re-derives every sample independently. It does not import the
build decoder, and it walks index table 1 instead of the length chain. It
compares SHA-256 of every file, every index row (min, max, counts) and the
manifest totals. It rejects primary samples with fewer than 1000 values, fewer
than 200 distinct codes, any single code above a 20% share, or less than 40%
of codes on the near-nominal lattice (mod 20 in {16, 18, 0, 2, 4}).

## Notes and caveats

- The ISA assay table lists "Scan m/z range 40-1000". The per-run
  `acqmeth.txt` (TW003) says Low Mass 40.0 and High Mass 600.0, and every
  observed word is ≤ 11998. The decoder enforces 40-600, so a run with a
  different scan range would fail loudly instead of slipping in.
- Strict v2 risk: per-scan descending sawtooth runs could resemble other
  sorted-index streams at 16 bits. The 20±2 nominal-mass delta lattice and the
  mod-20 clustering are distinctive.
- `novelty.py` in the repository crashes with "Invalid IPv6 URL" on some other
  recipe's URL. That is a tool bug, not a candidate issue. The scout's patched
  run found no MTBLS13712 match in recipes, registry, ledger or downstream.
