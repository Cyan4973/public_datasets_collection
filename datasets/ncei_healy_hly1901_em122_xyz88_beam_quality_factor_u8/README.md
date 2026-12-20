# ncei_healy_hly1901_em122_xyz88_beam_quality_factor_u8

Native uint8 **per-beam sounding quality factor** (QF) from the Kongsberg EM122
XYZ88 depth datagram. The data are raw `.all` files of USCGC Healy cruise
HLY1901 (Bering Sea, Chukchi Sea and Canada Basin, 5–23 August 2019),
archived by NOAA NCEI.

## Source

- NCEI archive (anonymous HTTPS Apache listing):
  `https://data.ngdc.noaa.gov/platforms/ocean/ships/healy/HLY1901/multibeam/data/version1/MB/em122/`.
  - It lists 398 numbered survey-line files `NNNN_YYYYMMDD_HHMMSS_Healy.all.mb58.gz`
    (0000–0397; 0368 is absent), about one hour of logging each, about 54 GB
    in total.
  - It also lists three odd entries (`9999.all.mb58.gz`,
    `9999_190808053711_tmp.all.mb58.gz`, `ftprc.all.mb58.gz`).
  - `.mb58` is MB-System format 58 (MBF_EM710RAW): the bytes are the
    unmodified Kongsberg `.all` datagram stream. NCEI gzip-compressed them.
- The NODD bucket `s3://noaa-dcdb-bathymetry-pds` holds only MB-System products
  for this cruise. The recipe fetches the 22 matching `generated/*.inf` files
  to cross-check ping counts.
- Selection rule, which `download.sh` re-derives from the live listing:
  1. Take the numbered lines whose listed size is ≥ 5 MiB. That gives 395
     files: lines 0307, 0376 and 0397, under 3 MB each, drop out.
  2. Sort them by line number.
  3. Take every 18th, starting at the first.

  This gives **22 files, 2,982,536,762 bytes**, spread over the whole cruise.
  Depths range from about 25 m (Bering/Chukchi shelf) to 3,200 m (Canada
  Basin / Chukchi Borderland), going by the `.inf` files. The stride was
  chosen to keep the download near 3 GB under the driver's 5 GB cap.
- Pinning: NCEI publishes no checksums. Files are pinned by exact byte count
  (HTTP HEAD, 2026-12-19) and validated by the gzip CRC32/ISIZE trailer plus a
  full datagram scan. Build records each file's local SHA-256 in the index.
- License:
  - The raw `.all.mb58.gz` files are distributed by NOAA NCEI under the NCEI
    ISO collection record `gov.noaa.ngdc.mgg.multibeam:HLY1901_Multibeam`
    (<https://www.ncei.noaa.gov/metadata/geoportal/rest/metadata/item/gov.noaa.ngdc.mgg.multibeam:HLY1901_Multibeam/xml>).
    That record lists no reuse restriction. Its only constraints are
    liability and not-for-navigation disclaimers, a "raw/preliminary data,
    use with caution" caveat, and a citation request.
  - The data were collected by the NSF Rolling Deck to Repository (R2R)
    program aboard USCGC Healy.
  - Required citation: Rolling Deck to Repository (R2R) (2019): Multibeam
    collection for HLY1901: Multibeam data collected aboard Healy from
    02-Aug-19 to 23-Aug-19, Nome, Alaska to Nome, Alaska. NOAA National
    Centers for Environmental Information.
    https://data.ngdc.noaa.gov/platforms/ocean/ships/healy/HLY1901/multibeam/data/version1/MB/em122/,
    accessed 2026-12-19.
  - The `.inf` companions come from the same DCDB archive's NODD bucket
    `s3://noaa-dcdb-bathymetry-pds`. The NODD registry terms for that bucket
    say "open to the public and can be used as desired", request
    attribution, and forbid implying endorsement. Supplementary evidence:
    <https://github.com/awslabs/open-data-registry/blob/main/datasets/noaa-dcdb-bathymetry-pds.yaml>.
    The accepted Rainier EM2040 and EX1711 EM302 recipes cite the same terms.

## Output

| series | role | kind | one sample = |
|---|---|---|---|
| `em122_xyz88_beam_quality_factor_u8` | primary | uint8 | QF of all 432 beams of every XYZ88 ping of one `.all` file, shape [pings, 432] |

- **QF definition** (Kongsberg EM datagram formats): QF = 250 · sd / dr, the
  standard deviation of the range detection scaled by the detected range.
  Larger means a less certain detection.
- **Profile shape:** each ping is a port-to-starboard profile.
  Amplitude-detected beams near nadir and phase-detected beams in the outer
  swath give distinct plateaus.
- **What is kept:** the QF byte (offset 14 of each 20-byte beam entry), copied
  unchanged.
- **What is not emitted:** depth, position, reflectivity, detection info and
  the other beam fields. They are siblings at other widths and semantics.
- **Invalid-beam policy:** all 432 beams are kept natively, including beams
  flagged invalid (detection-info bit 7): 3.0 % of all realized beams, 0.2-15 %
  per file, except line 0324 at 44 %, a deep slope line (1,332–2,020 m per its
  `.inf`). Their QF stays as logged,
  and per-file counts are in the index.

## Decoding and checks

`scripts/em122_xyz88.py` handles download validation and build.

- It streams each `.gz` through `gzip` and never writes the `.all` to disk.
- It walks every datagram: u32 length, STX 0x02, type, model, ETX 0x03 and the
  16-bit byte-sum checksum.
- **Fatal:**
  - model ≠ 122 on any datagram;
  - on an XYZ88 datagram: serial ≠ 106, N ≠ 432, length ≠ 40 + 20·N, or
    valid detections > N;
  - decreasing XYZ88 timestamps or duplicate pings;
  - an XYZ88 ping count that differs from the `.inf` "Number of Records" by
    more than max(2, 1 %).
- **Framing errors** are resynchronised: at most 16 spans and max(0.1 %,
  64 KiB) per file, each logged.
- `selftest` runs the walker on synthetic datagram streams. It covers clean
  streams with several read-chunk sizes, junk between datagrams, a broken
  checksum, wrong model/beam count/serial, time reversal and truncated gzip.
  `download.sh` runs it first.

`scripts/verify_em122.py` is an independent reader.

- It decompresses with zlib (multi-member, CRC checked) and unpacks beams
  with `struct.iter_unpack`.
- It compares every sample byte for byte and recomputes the index statistics.
- It checks manifest totals and rejects degenerate samples: < 32 distinct
  values, range < 50, or one value > 50 %.

## Probe facts (2026-12-19)

- The first 2 MB of line 0016 decompressed to 3.2 MB. All 2,077 datagrams were
  model 122 and every checksum matched.
- That prefix held 82 XYZ88 pings: all with N = 432, serial 106, length 8,680.
- QF in that prefix: 5..254, 176 distinct values, p50 44, top value 2.1 %,
  41 values of 254, no zeros.
- Detection info in that prefix: 0 (amplitude) 55 %, 1 (phase) 44 %, 129
  (invalid) 1.2 %.
- The `.inf` files give 676–14,124 pings per file, about 54.7 M beams in total.
  Shallow lines log many more pings per hour than deep ones. The expected
  primary output is about 54.7 MB.

## Realized output (build 2026-12-19)

- 22 samples, 126,540 pings, 54,665,280 uint8 values (= bytes); every file's
  ping count equals the `.inf` record count exactly; no unframed spans.
- Per file: 676-14,124 pings; values 0..254 (255 never occurs); 249-255
  distinct values; median QF 5-96; largest single-value share 1.1-17 %
  (line 0161, value 3); 254 is 0.74 % overall, at most 2.7 % per file.
- QF against depth (depths from the `.inf` files): median QF is **high** on the
  shallow Bering/Chukchi shelf lines (25–224 m; per-file medians 31–96) and
  **low** on the slope/basin lines 0144, 0161, 0179, 0197, 0269 and 0324
  (263–3,220 m; per-file medians 5–16). The shelf-break line 0305 (144–507 m)
  has median 33. This is expected from QF = 250 · sd / dr: the detected range
  dr is large in deep water.

## Run

```bash
bash staging/ncei_healy_hly1901_em122_xyz88_beam_quality_factor_u8/download.sh
bash staging/ncei_healy_hly1901_em122_xyz88_beam_quality_factor_u8/build.sh
bash staging/ncei_healy_hly1901_em122_xyz88_beam_quality_factor_u8/verify.sh
```
