# EM122 XYZ88 beam incidence angle adjustment int8 development

## Outcome

Accepted `ncei_healy_hly1702_em122_xyz88_beam_incidence_angle_adjustment_i8` with no repair cycle.

**What it emits:** the native signed 8-bit per-beam beam incidence angle adjustment (IBA, 0.1 degree) from the Kongsberg EM122 XYZ88 ('X', 0x58) depth datagram.
- **Source:** USCGC Healy cruise HLY1702, Dutch Harbor to Dutch Harbor, 26 August – 14 September 2017, covering the Chukchi shelf, the Chukchi slope and the Canada Basin.
- **Novelty:** the corpus's first multibeam incidence-angle adjustment at any width.
- **Related Kongsberg families already in the corpus:**
  - HLY1901 EM122 XYZ88 quality factor (u8): a different cruise's files and a different field;
  - EX1706 EM302 beam pointing angle (i16);
  - EM2040 seabed image (i16);
  - EM302 water column (i8);
  - EM304 #MRZ soundings (f32).

## Source and rights

### Source

- **Archive:** NOAA NCEI multibeam archive, anonymous HTTPS Apache listing `https://data.ngdc.noaa.gov/platforms/ocean/ships/healy/HLY1702/multibeam/data/version1/MB/em122/`.
- **Listing contents:** 454 entries, of which 451 are numbered survey lines 0000–0450 (about 81 GB, last modified 2020-02-07).
- **Format:** `.all.mb58.gz` is the unmodified Kongsberg `.all` datagram stream (MB-System format 58), gzip-compressed by NCEI.

### Companions

- All 431 MB-System `.inf` files of the eligible lines, from the NODD bucket `noaa-dcdb-bathymetry-pds`.
- The 24 selected ones are pinned by size, MD5 (S3 ETag), record count and beam total.
- They are used only for stratum assignment and ping-count cross-checks; nothing from them is emitted.

### Selection

1. Eligible lines are the numbered lines with listed size ≥ 50 MiB: 431 lines, in line order.
2. Each line gets a stratum from its `.inf` depth limits:
   - shelf if Maximum Depth < 200 m: 351 lines;
   - basin if Minimum Depth ≥ 1,500 m: 25 lines;
   - slope otherwise: 55 lines.
3. Within a stratum of n lines, take positions `int((i + 0.5) · n / k)`, with k = 10 shelf, 8 slope and 6 basin.

This gives 24 files and 3,763,814,095 bytes. Each file is pinned by exact byte count and validated by:
- the gzip CRC32/ISIZE trailer;
- a full datagram scan (STX, ETX, 16-bit checksum, model 122);
- XYZ88 serial 106, 432 beams and length 40 + 20·432;
- monotonic time and ping counter;
- the `.inf` record count.

### Rights

- **Collection record:** the NCEI ISO record `gov.noaa.ngdc.mgg.multibeam:HLY1702_Multibeam` sets no reuse restriction. Its constraints are:
  - distribution and use liability disclaimers;
  - "Not to be used for navigation";
  - a raw/preliminary-data caution;
  - "Cite as: Rolling Deck to Repository (R2R) (2017): Multibeam collection for HLY1702 … NOAA National Centers for Environmental Information."
- These are the same terms as the accepted HLY1901 recipe, and the manifest reproduces the citation.
- **`.inf` companions:** NODD terms apply ("can be used as desired", attribution requested).
- **Safety:** open-ocean hydrography, no personal data.

## Shape and conversion

- **Natural record:** one raw `.all` survey-line file, about one hour of logging.
- **Sample:** the IBA byte of all 432 beams of every XYZ88 ping, in file order, shape [pings, 432].
  - IBA is byte 15 of each 20-byte beam entry (`'<fffHBbBbh'` field 5).
  - It is copied unchanged as int8, with no rescaling or remap.
- **Not emitted:**
  - depth;
  - across/along-track position;
  - window length;
  - quality factor (covered by HLY1901);
  - detection and cleaning info (flags);
  - reflectivity;
  - all other datagram types.
- **Invalid beams:** beams flagged invalid (detection-info bit 7) are kept so the lattice stays regular, and counted per file in the index.
  - Overall they are 10,889,672 beams (21.3 %); per file the share ranges from 3.4 % to 36.2 %.
  - Their IBA mostly continues the ping's ramp. 812,469 invalid beams carry 0, mostly on line 0177.
- **Semantics note (judge):** the manifest describes IBA as a correction "from the locally estimated seafloor slope". The bytes show more than slope:
  - every ping is a smooth V profile, symmetric about nadir, whose magnitude grows with beam angle;
  - it is negative on the summer Chukchi shelf (−3..0 at about ±60°) and positive over the 3 km Canada Basin (+13..0), even on a nearly flat floor;
  - that is consistent with a ray-bending (refraction) component, on top of asymmetric slope-dependent departures (for example 0447: −35 port vs −24 starboard).

  Kongsberg's public format documentation names the field only as "Beam incidence angle adjustment (IBA)". Readers should treat the slope wording as incomplete. The emitted bytes are unaffected.

## Accepted output

- Primary samples: 24.
- Pings: 118,394.
- Primary values = bytes: 51,146,208.
- Sample sizes:
  - minimum: 163,728 values (line 0270, basin, 379 pings);
  - median: 2,861,136 values;
  - maximum: 6,219,504 values (line 0421, shelf, 14,397 pings).
- Values by stratum: shelf 37,284,624; slope 12,230,784; basin 1,630,800.
- Decompressed source stream: 5,941,825,810 bytes.
- Value range: −63..+16 across the family, with 80 distinct values.
  - No −128 or 127.
  - Top values: −1 at 15.7 %, −2 at 15.5 %, 0 at 12.1 %.
  - 83.3 % of values are negative and 4.6 % positive.
- Per file:
  - shelf lines have max 0 (0177: max +4) and 11–68 distinct values;
  - slope ramps reach −61 (0095);
  - basin lines span about −16..+16 with 15–30 distinct values;
  - largest top-value share: 3.8 % (0447) to 83.5 % (0279).
- Narrowest members, kept because the fixed rule picked them:
  - 0245 (slope, 1,079–1,396 m): {−1, 0, 1}, with 0 at 62.7 %;
  - 0279 (slope, 972–1,677 m): 0 at 83.5 %.

  Both are genuine near-zero deep-slope regimes, not fill.
- Strict v2: STRONG.
  - Nearest family: `srsp_scotland_phase1_lidar_scan_angle_i8`, with fdist 0.4386, d_bf 0.10 and c_top3 0.37.
  - Best_bf 32.2 (`zl.delta_int`); gap −2.5 %.
  - No redundant, sibling, fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh:** I ran it myself; it exited 0 in 57 s.
  - The independent zlib + `struct.iter_unpack` decoder matched all 24 samples byte for byte.
  - Index statistics, invalid counts, `.inf` ping counts (difference 0 everywhere) and manifest totals agreed.
  - The family floor was met: 80 distinct values, range 79, median top share 0.142, one sample with top share above 80 %.
- **Third decoder:** my own gzip + sequential struct walker in `/tmp` matched the first 300 pings of 0100 (shelf), 0262 (basin) and 0447 (slope) byte for byte.
  - It checks framing and checksum itself.
  - The neighbouring depth and across-track fields confirm the offset: 36 m with ±60 m swath; 3,156–3,020 m with ±4.05 km; 504–539 m with ±1.14 km.
- **Fill and duplication:**
  - All-zero pings occur only in 0177 (38 of 7,182) and 0279 (7 of 663).
  - Ping-to-ping duplicates occur only in 0245 (10 %) and 0279 (14 %).
  - zlib-9 ratios are 12–36× per file, apart from 0245 (177×) and 0279 (74×).
- **Selection:** the build log re-derives the strata (351/55/25) and reproduces the 24 pinned names from the local listing and `.inf` files. The download log shows 24/24 full datagram validations.
- **Rights:** I fetched the NCEI ISO XML myself (82,694 bytes) and confirmed the constraint and citation text.
- **Novelty:**
  - `novelty.py --terms` found only the HLY1901 QF recipe (different files, different field) and this candidate.
  - `--type` returned 0 matches; `--instrument` and `--archive` returned 1 match each (HLY1901).
  - `--url` crashes on an existing malformed corpus URL (a known tool bug), so I grepped the manifests by hand.
- **Safety:** `build.sh`, `verify.sh` and `verify_em122.py` contain no network or credential code. `build.sh` reads only local files under `.data/`.
