# ncei_healy_hly1702_em122_xyz88_beam_incidence_angle_adjustment_i8

Native signed 8-bit **beam incidence angle adjustment** (IBA, 0.1 degree) per
beam, from the Kongsberg EM122 XYZ88 depth datagram. The data are raw `.all`
files of USCGC Healy cruise HLY1702 (Dutch Harbor to Dutch Harbor, 26 August –
14 September 2017: Chukchi shelf, Chukchi slope and Canada Basin), archived
by NOAA NCEI.

## Source

- NCEI archive (anonymous HTTPS Apache listing):
  `https://data.ngdc.noaa.gov/platforms/ocean/ships/healy/HLY1702/multibeam/data/version1/MB/em122/`.
  - It lists 451 numbered survey-line files
    `NNNN_YYYYMMDD_HHMMSS_Healy.all.mb58.gz` (0000–0450), about one hour of
    logging each, plus `9999.all.mb58.gz` and `ftprc.all.mb58.gz`. That is
    about 81 GB in total, last modified 2020-02-07.
  - `.mb58` is MB-System format 58 (MBF_EM710RAW): the bytes are the
    unmodified Kongsberg `.all` datagram stream. NCEI gzip-compressed them.
- The NODD bucket `s3://noaa-dcdb-bathymetry-pds` holds only MB-System products
  for this cruise (`generated/*.inf|.fbt|.fnv`). The recipe fetches the `.inf`
  of every eligible line (431 files, about 1.5 MB). It uses their record
  counts and depth limits.
- **Selection rule.** `download.sh` and `build.sh` re-derive it, and it must
  reproduce the 24 pinned names:
  1. Eligible lines are the numbered lines with listed size ≥ 50 MiB: 431 of
     the 451, taken in line order.
  2. Each line gets a stratum from its `.inf` `Limits` depths:
     - **shelf** if Maximum Depth < 200 m (351 lines);
     - **basin** if Minimum Depth ≥ 1500 m (25 lines);
     - **slope** otherwise (55 lines).
  3. Within a stratum of n lines, take k lines at positions
     `int((i + 0.5) * n / k)`, with k = 10 shelf, 8 slope and 6 basin.

  This gives **24 files and 3,763,814,095 bytes**.
  - Why stratify: HLY1702 is mostly shallow Chukchi shelf (25–150 m). A
    blind stride would give about 22 shelf lines and almost no slope or basin
    terrain.
  - Effect on value counts: deep lines log far fewer pings per hour (380–1,600
    vs 7,200–14,400 on the shelf). Shelf lines still hold most of the values.
- **Pinning.** NCEI publishes no checksums.
  - Payload files are pinned by exact byte count (HTTP HEAD, 2026-12-24) and
    validated by the gzip CRC32/ISIZE trailer plus a full datagram scan.
  - Build records each file's local SHA-256 in the index.
  - The 24 selected `.inf` files are pinned by size and MD5 (the S3 ETag) and
    by their parsed totals.
- **License.**
  - The NCEI ISO collection record `gov.noaa.ngdc.mgg.multibeam:HLY1702_Multibeam`
    (<https://www.ncei.noaa.gov/metadata/geoportal/rest/metadata/item/gov.noaa.ngdc.mgg.multibeam:HLY1702_Multibeam/xml>)
    lists no reuse restriction. Its only constraints are:
    - distribution and use liability disclaimers;
    - "Not to be used for navigation";
    - a "raw/preliminary data, use with caution" caveat;
    - a citation request.
  - These are the same terms as the accepted
    `ncei_healy_hly1901_em122_xyz88_beam_quality_factor_u8`.
  - Required citation: Rolling Deck to Repository (R2R) (2017): Multibeam
    collection for HLY1702: Multibeam data collected aboard Healy from
    26-Aug-17 to 14-Sep-17, Dutch Harbor, Alaska to Dutch Harbor, Alaska. NOAA
    National Centers for Environmental Information. [url], accessed 2026-12-24.
  - The `.inf` companions fall under the NODD terms for
    `noaa-dcdb-bathymetry-pds`: "open to the public and can be used as
    desired", attribution requested, no implied endorsement.

## Output

| series | role | kind | one sample = |
|---|---|---|---|
| `em122_xyz88_beam_incidence_angle_adjustment_i8` | primary | int8 | IBA of all 432 beams of every XYZ88 ping of one `.all` file, shape [pings, 432] |

- **Field.** XYZ88 beam entry `'<fffHBbBbh'` (depth, across-track,
  along-track, window length, QF, **IBA**, detection info, cleaning info,
  reflectivity). IBA is field index 5, at byte offset 15 of the 20-byte entry.
  It is copied unchanged as a two's-complement byte. (Offset 13 would fall
  inside the u16 window length.)
- **Meaning.** The sounder's real-time correction to each beam's incidence
  angle from the local seafloor slope. It forms a smooth, staircase-like
  across-swath profile per ping.
- **Not emitted:**
  - QF, which duplicates the accepted HLY1901 family;
  - detection info and cleaning info, which are bit flags;
  - reflectivity (int16);
  - depth and position (float).
- **Invalid beams.** All 432 beams are kept so the ping × beam lattice stays
  regular, including beams flagged invalid (detection-info bit 7). In the
  probes, their IBA usually continues the ping's ramp. On some shelf lines it
  is 0 (e.g. line 0177: about 15 k of the zeros in the first 2.5 MB). Each
  file's `invalid_beam_count` and `invalid_beam_zero_count` are in the index.
  No sentinel value was observed. The index also records `count_minus128` and
  `count_127` so this can be audited.

## Decoding and checks

`scripts/em122_xyz88.py` handles download validation, selection and build.

- It streams each `.gz` through `gzip` and never writes the `.all` to disk.
- It walks every datagram: u32 length, STX 0x02, type, model, ETX 0x03 and the
  16-bit byte-sum checksum.
- **Fatal:**
  - model ≠ 122 on any datagram;
  - on an XYZ88 datagram: serial ≠ 106, N ≠ 432, length ≠ 40 + 20·N, or
    valid detections > N;
  - decreasing XYZ88 timestamps;
  - a ping counter that does not strictly advance (mod 2¹⁶), or a duplicate
    ping;
  - an XYZ88 ping count that differs from the `.inf` "Number of Records" by
    more than max(2, 1 %).
- **Framing errors** are resynchronised: at most 16 spans and max(0.1 %,
  64 KiB) per file, each logged.
- `selftest` runs the walker on synthetic streams. It covers clean streams
  with three chunk sizes, junk, a checksum break, wrong model, beam count or
  serial, time reversal, a duplicate or backward ping counter, a counter wrap,
  truncated gzip, signed statistics including −128/127, `.inf` parsing and the
  strata thresholds. `download.sh` and `build.sh` run it first.

`scripts/verify_em122.py` is an independent reader.

- It decompresses with zlib (multi-member, CRC checked) and unpacks with
  `struct.iter_unpack`.
- It compares every sample byte for byte.
- It recomputes the stored-int8 statistics, invalid-beam counts and `.inf`
  ping counts, and checks the manifest totals.
- **Degeneracy floor.** It is relaxed on purpose from the HLY1901 QF
  thresholds, because IBA's natural range is a few tens of 0.1-degree steps:
  - per sample: ≥ 3 distinct values, range ≥ 2, top value ≤ 97 %;
  - across the family: ≥ 32 distinct values, range ≥ 50, median top-value
    share ≤ 50 %, and at most 4 samples above 80 %.

## Realized build (2026-12-24)

- 24 samples, 51,146,208 int8 values and bytes. For every file the XYZ88
  ping count equals the `.inf` record count (`ping_minus_inf_records` = 0).
- No unframed spans, and no −128 or 127 values in any file.
- Family statistics:
  - 80 distinct values, range −63..+16;
  - median top-value share 0.142;
  - Strict v2 mode share 0.30.
- **Per-file spread:**
  - most shelf and slope ramp lines have 17–59 distinct values and a top share
    of 4–34 %;
  - basin lines have 15–30 distinct values, are mostly positive (0..+14) and
    nearly uniform over steps.
- **Narrowest samples**, kept because they are what the selection rule picks
  and they pass the relaxed floor:
  - 0245 (slope, 1,079–1,396 m): only {−1, 0, 1}, with 0 at 62.7 %, 1 at
    37.3 % and −1 in 32 beams;
  - 0279 (slope, 972–1,677 m): 18 values, 0 at 83.5 %;
  - 0177 (shelf): 68 values, 0 at 62 %; about half its zeros (381 k of
    1.92 M) are invalid beams.
- **Invalid beams** (detection-info bit 7): 3 % to 36 % of beams per file.
  Most carry the ping's ramp value. Zero is common among invalid beams only on
  0177 and on a few flat shelf lines.
- **Strict v2** (`tools/autocollect/strict_v2.py gate`): verdict STRONG, no
  clone, no fill or interleave warning.
  - Nearest neighbours: `srsp_scotland_phase1_lidar_scan_angle_i8` (fdist
    0.44, d_bf 0.10), TCGA ASCAT3 copy number u8 (0.45) and DWD frost depth
    u8 (0.47).
  - OSI SAF ice type i8 is at 0.57, and the HLY1901 QF u8 family is not among
    the 10 nearest.
  - Best depth-3 bruteforce ratio 32.2 (`zl.delta_int`); production gap
    −2.5 %.

## Probe facts (2026-12-24)

- **Datagram checks.** 2.5–6 MB range prefixes of about 55 lines (every 15th
  line, all 24 selected, and 8 more) were checked. All datagrams were model 122 and all
  XYZ88 pings had serial 106, N = 432 and length 8,680. Ping counters
  advanced by exactly 1.
- **IBA in the selected prefixes, flat shelf:**
  - 0022, 0100, 0214: −14..0, with −1/−2/0 at about 90 %;
  - 0177: 0 at 83 %, range −63..2.
- **IBA in the selected prefixes, ramp-shaped lines** (−24..0 or wider, near
  uniform over steps): 0003, 0062, 0140, 0229, 0310, 0346, 0383, 0421, 0440,
  0447.
- **IBA in the selected prefixes, Canada Basin:**
  - 0253–0274: mostly positive (−15..+16 overall, 0..+10 or so typical),
    near-uniform over steps.
- **Narrowest selected prefixes:** 0245 (values {0, 1}, 0 at 60 %) and 0279
  (values {0, 1}, 0 at 89 %), both slope lines at 1,000–1,700 m. Only a
  prefix was seen, so whole-file values may differ.
- **Expected output:** the `.inf` files give 379–14,397 pings per file,
  about 51.1 M beams, so the primary output should be about 51.1 MB.

## Run

```bash
bash staging/ncei_healy_hly1702_em122_xyz88_beam_incidence_angle_adjustment_i8/download.sh
bash staging/ncei_healy_hly1702_em122_xyz88_beam_incidence_angle_adjustment_i8/build.sh
bash staging/ncei_healy_hly1702_em122_xyz88_beam_incidence_angle_adjustment_i8/verify.sh
```
