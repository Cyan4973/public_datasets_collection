# EM122 XYZ88 beam quality factor uint8 development

## Outcome

Accepted `ncei_healy_hly1901_em122_xyz88_beam_quality_factor_u8` after one documentation-only repair cycle.

The recipe emits the native uint8 per-beam bottom-detection quality factor from the Kongsberg EM122 XYZ88 ('X', 0x58) depth datagram of USCGC Healy cruise HLY1901 (Bering Sea, Chukchi Sea and Arctic Ocean, 5–23 August 2019). Kongsberg defines the quality factor as QF = 250 · sd / dr: the standard deviation of the range detection scaled by the detected range. Larger values mean a less certain detection.

This is the corpus's first multibeam sounding quality factor. Existing Kongsberg families emit other quantities:
- EM2040 seabed-image backscatter (i16);
- EM302 water-column amplitude (i8);
- EM304 #MRZ depth, across-track position, travel time and reflectivity (f32).

## Source and rights

- **Source:** NOAA NCEI multibeam archive, anonymous HTTPS Apache listing `https://data.ngdc.noaa.gov/platforms/ocean/ships/healy/HLY1901/multibeam/data/version1/MB/em122/`.
  - The listing has 401 `.all.mb58.gz` entries: 398 numbered lines 0000–0397 (0368 absent) and 3 odd entries, about 54.0 GB in total.
  - `.mb58` is MB-System format 58, i.e. the unmodified Kongsberg `.all` datagram stream, gzip-compressed by NCEI.
- **Companions:** 22 MB-System `.inf` files from the NODD bucket `noaa-dcdb-bathymetry-pds`, pinned by size and MD5 and used only to cross-check ping counts.
- **Selection:** numbered lines with listed size ≥ 5 MiB (395 files), sorted by line number, every 18th from the first. That gives 22 files and 2,982,536,762 bytes. Each file is pinned by exact byte count and validated by the gzip CRC32/ISIZE trailer plus a full datagram scan.
- **Rights:**
  - The NCEI ISO collection record `gov.noaa.ngdc.mgg.multibeam:HLY1901_Multibeam` sets no reuse restriction. Its constraints are liability disclaimers, not-for-navigation, a raw/preliminary-data caution, and the citation "Rolling Deck to Repository (R2R) (2019): Multibeam collection for HLY1901 ... NOAA National Centers for Environmental Information." The manifest reproduces that citation.
  - The NODD terms ("open to the public and can be used as desired", attribution requested, no endorsement) cover the `.inf` bucket.
  - The material is open-ocean hydrography with no personal data.

## Shape and conversion

- **Natural record:** one raw `.all` survey-line file (about one hour of logging).
- **Sample:** the QF byte (offset 14 of each 20-byte beam entry) of all 432 beams of every XYZ88 ping, in file order, shape [pings, 432], copied unchanged.
- **Not emitted:** depth, across/along-track position, reflectivity, detection info and every other datagram type.
- **Invalid beams:** beams flagged invalid (detection-info bit 7) are kept as logged and counted per file in the index. They are 3.03% overall, 0.22–14.96% per file, and 44.15% on the deep slope line 0324 (1,332–2,020 m).
- **Datagram checks:** every datagram is checked for framing, checksum and model 122. Every XYZ88 datagram must have serial 106, 432 beams and length 40 + 20·432.
- **Ping counts:** every file's ping count equals its `.inf` record count exactly.

## Accepted output

- Primary samples: 22
- Pings: 126,540
- Primary values = bytes: 54,665,280
- Minimum sample: 292,032 values (line 0161, 676 pings)
- Median sample: 2,177,496 values
- Maximum sample: 6,101,568 values (line 0342, 14,124 pings)
- Decompressed source stream: 4,731,092,138 bytes
- Value range: 0–254 (255 never occurs); 249–255 distinct values per file
- Largest single-value share per file: 1.1–17.1%; 254 is 0.74% overall
- Per-file median QF:
  - shallow shelf lines (25–224 m): 31–96;
  - slope/basin lines (263–3,220 m): 5–16;
  - shelf-break line 0305: 33.
- Strict v2: OK.
  - Nearest family `tr_train:cov_hillshade`: fdist 0.067, d_bf 14.3%, c_top3 14.3%.
  - Closest near-miss is solar radio spectrograph band B: fdist 0.150, c_top3 0.095, but d_bf 5.4%, just above the 5% threshold, so not a clone.
  - Top op `zl.sparse_num`, best_bf 1.786, gap −0.28%.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh:** I ran it myself; it exited 0. The independent zlib + `struct.iter_unpack` decoder matched all 22 samples byte for byte, and the index stats and manifest totals agreed.
- **Third decoder:** my own gzip + struct decoder in `/tmp` matched the whole of line 0161 and the first 300 and 400 pings of 0287 and 0324. The neighbouring depth and across-track fields are physically consistent (about 3,000 m with ±5.4 km swath; about 92 m with ±150 m).
- **Invalid beams:** they carry ordinary QF distributions, not fill values.
- **Repaired documentation:** every claim checked out against the index and the local `.inf` Minimum/Maximum Depth:
  - the QF–depth relation;
  - the 0324 depth;
  - the 0305 shelf-break nuance;
  - the 3.0% invalid share;
  - the 0.74% share of 254.
- **Listing:** 401 entries, 398 numbered lines, 395 eligible; the stride reproduces the 22 pinned names.
- **Rights:** I fetched the NCEI ISO XML myself and confirmed the constraints and the citation text.
- **Novelty:** `novelty.py` (via a tolerant wrapper, because the tool crashes on an existing malformed corpus URL) found nothing outside this candidate for healy/HLY1901/EM122/XYZ88/quality factor, and 0/0/0 for type, instrument and archive.
- **Safety:** no network or credential code in `build.sh` or `verify.sh`.
