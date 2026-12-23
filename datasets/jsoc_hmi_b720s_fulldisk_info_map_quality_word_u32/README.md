# SDO/HMI full-disk vector-inversion quality bit word (hmi.B_720s info_map), uint32

The definitive SDO/HMI full-disk vector magnetogram series `hmi.B_720s` at the
Stanford JSOC ships an `info_map` segment with every record. It holds one
packed 32-bit quality word per pixel: the VFISV Milne-Eddington inversion
writes the upper bits and the 180-degree azimuth disambiguation writes the
low bits. This recipe collects it as the single series `info_map_word_u32`.

One sample is the `info_map` file of one 720 s record: a whole 4096 x 4096 CCD
image in FITS storage order. Images are never tiled, cropped or remapped. The
native int32 words are kept bit for bit and stored as uint32, so every flag
stays in its documented bit position.

## Bit definitions

Source: JSOC segment documentation
<http://jsoc.stanford.edu/doc/data/hmi/sharp/sharp.htm>, `INFO_MAP` (inversion
section and disambiguation section), for the HMI vector pipeline of Hoeksema
et al. 2014 (*Sol. Phys.* 289, 3483).

| bits | mask | meaning | set by |
|---|---|---|---|
| 31 | 0x80000000 | missing data (every off-limb pixel; = FITS BLANK INT_MIN) | inversion |
| 30 | 0x40000000 | low \|B_los\| (< 6.2 G from the magnetogram algorithm) | inversion |
| 29 | 0x20000000 | low V signal (sum \|V_i\| < 0.206 sqrt(sum I_i)) | inversion |
| 28 | 0x10000000 | low Q or U signal (sqrt((sum Q)^2 + (sum U)^2) < 0.206 sqrt(sum I)) | inversion |
| 27 | 0x08000000 | bad pixel (\|B cos incl\| differs from B_los by > 500 G) | inversion |
| 24-26 | 0x07000000 | VFISV convergence index (CONV_FLAG) | inversion |
| 0-2 | 0x00000007 | disambiguation class: 0 not disambiguated, 1 weak field not annealed, 3 weak field annealed, 7 strong field annealed | disambig_v3 |

Convergence index: sharp.htm prints its position as `0x0[0-6]00000`, a
7-digit hex string. The recipe reads this as `0x0N000000`, the nibble under
the flag bits, because that is where the data put it. The only non-zero value
seen is 0x02000000, on 16-80 pixels per image. Those are exactly the pixels
that the accepted confid_map recipe reports as code 4, "not converged".

Every other bit (mask 0x00FFFFF8) is undocumented. build.sh and verify.sh
treat any such bit as fatal. None was seen in the probe images.

**The low bits are not the pseudo-random flip flags.** The accepted confid
recipe dropped its `disambig` series because that segment packs three boolean
azimuth-flip flags, and its middle bit is a random assignment by design. The
`info_map` low bits are a different field: a nested processing class
(0 ⊂ 1 ⊂ 3 ⊂ 7). Bit 1 is set only together with bit 0, and bit 2 only
together with bits 0 and 1. Bit 1 marks annealed regions, which are spatially
coherent: on the 2024-04-01 image, P(bit 1 set | left neighbour set) = 0.945,
against a base rate of 0.077. For bit 2 the figures are 0.79 against 0.011.
The weak-signal flags behave differently. Bits 28 and 29 come from thresholds
on noisy Stokes sums and are nearly independent between neighbours (bit 28:
0.38 against 0.35; bit 29: 0.056 against 0.029). Bit 30 is coherent (0.84
against 0.68). That salt-and-pepper texture is the native product, not an
artefact of the recipe.

### Probe statistics

Two whole images were decoded at author time: 2017-04-01, which is outside
the pinned set, and 2024-04-01, which is pinned.

- Distinct words: 34 and 38.
- Modal word: 0x80000000 (off-limb), 32.1 % and 32.0 %.
- Next most common: 0x40000001 (31.3 % / 27.3 %), 0x50000001 (14.9 % /
  15.2 %), 0x00000001 (11.4 %), 0x10000001 (5.4 % / 6.4 %), then 0x60000001,
  0x3, 0x70000001, 0x40000003, 0x7, ...
- On-disk disambiguation classes, 2024-04-01: 0: 111,557; 1: 10,413,272;
  3: 759,424; 7: 122,118.
- Per-bit shares of all pixels, 2024-04-01: bit0 67.3 %, bit1 5.25 %,
  bit2 0.73 %, bit25 58 px, bit28 23.8 %, bit29 1.98 %, bit30 46.1 %,
  bit31 32.0 %.
- Bit 27 (bad pixel) does not occur in the two probe images. confid_map
  code 5 does not occur there either. The full build finds it 3 times in
  14 images (below).

The index records per-bit counts, class, nibble and convergence histograms
and the full word histogram for every sample. build_report.json pools them.

### Per-bit counts per image (realized build)

Pixels with each bit set, out of 16,777,216 per image. Bits that never occur
are omitted: 3-23 and the convergence bits 24 and 26 are zero in every image.

| image | bit0 | bit1 | bit2 | bit25 | bit27 | bit28 | bit29 | bit30 | bit31 |
|---|---|---|---|---|---|---|---|---|---|
| 2020-04-01 | 11,294,481 | 272,800 | 13,387 | 55 | 0 | 3,716,647 | 339,246 | 8,322,586 | 5,371,188 |
| 2020-10-01 | 11,251,577 | 299,262 | 18,931 | 68 | 0 | 3,787,016 | 327,340 | 8,205,612 | 5,414,611 |
| 2021-04-01 | 11,296,187 | 334,528 | 18,567 | 30 | 0 | 3,686,662 | 333,358 | 8,232,512 | 5,369,255 |
| 2021-10-01 | 11,248,523 | 520,479 | 68,182 | 63 | 0 | 3,799,411 | 316,710 | 8,025,328 | 5,417,641 |
| 2022-04-01 | 11,297,835 | 890,014 | 179,291 | 49 | 0 | 3,733,124 | 333,211 | 7,766,181 | 5,367,828 |
| 2022-10-01 | 11,246,317 | 863,981 | 153,970 | 54 | 1 | 3,769,899 | 319,354 | 7,737,378 | 5,419,880 |
| 2023-04-01 | 11,300,589 | 1,002,026 | 127,948 | 50 | 0 | 3,626,941 | 312,718 | 7,662,234 | 5,365,050 |
| 2023-10-01 | 11,245,680 | 1,057,516 | 177,088 | 44 | 0 | 3,802,643 | 310,448 | 7,495,102 | 5,420,374 |
| 2024-04-01 | 11,294,814 | 881,542 | 122,118 | 58 | 0 | 3,985,753 | 332,193 | 7,739,651 | 5,370,845 |
| 2024-10-01 | 11,249,441 | 1,337,699 | 257,850 | 69 | 0 | 3,882,305 | 309,207 | 7,157,327 | 5,416,341 |
| 2025-04-01 | 11,295,535 | 1,183,046 | 237,406 | 56 | 2 | 3,817,182 | 324,271 | 7,389,512 | 5,370,297 |
| 2025-10-01 | 11,248,854 | 1,134,080 | 243,614 | 63 | 0 | 3,872,829 | 323,052 | 7,370,787 | 5,417,127 |
| 2026-04-01 | 11,298,738 | 949,570 | 170,787 | 44 | 0 | 3,901,194 | 364,291 | 7,587,464 | 5,367,265 |
| 2026-10-01 | 11,247,620 | 566,049 | 66,275 | 54 | 0 | 3,978,942 | 370,058 | 7,882,309 | 5,418,602 |

Readings:

- Bits 1 and 2 (annealed classes 3 and 7) follow the solar cycle. They rise
  from 0.27 M and 13 k pixels at the 2020 minimum to 1.34 M and 258 k in
  2024-10, then fall back. Bit 30 (low |B_los|) moves the other way. This is
  the active-region field the disambiguation anneals. It is not the
  pseudo-random flip bit of the `disambig` segment.
- Bit 0 is roughly constant at about 11.25-11.30 M pixels. It is set on
  every on-disk pixel except the about 111 k class-0 pixels, which are a
  fixed ring just inside the limb.
- Bit 31 alternates between about 5.37 M (April) and 5.42 M (October)
  pixels. This is the annual change of the solar radius as seen from SDO.
- Bit 25 (convergence index 2) is set on 30-69 pixels per image. Bit 27
  (bad pixel) appears as `0x08000000` once in 2022-10-01 and as `0x08000007`
  twice in 2025-04-01. These are documented bits and are kept verbatim.
- Realized distinct words per image range from 33 to 40. The modal word is
  always 0x80000000, with a share of 0.320-0.323.

### Missing data = the solar limb

FITS BLANK INT_MIN is the documented "missing data" word 0x80000000 and is
kept verbatim. sources.tsv pins each record's CRPIX1/2, CDELT1 and RSUN_OBS,
taken from jsoc_info. On the 2024-04-01 image:

- the farthest non-missing pixel is 1905.4571 px from (CRPIX - 1), against
  R = RSUN_OBS / CDELT1 = 1905.4569 px;
- 0 of 11.36 M pixels inside R - 4 px are missing;
- valid count / (pi R^2) = 0.999999.

build.sh, check_payload.py and verify.sh enforce the same rules:

- no non-missing pixel beyond R + 1 px;
- missing pixels inside R - 2 px at most 0.1 % of that area;
- valid count / (pi R^2) between 0.998 and 1.002;
- bit 31 combined with other bits only as a limb-tagged missing word (below).

**Limb-tagged missing words.** The 2021-10-01 file has 19 pixels with the
word 0x80000001: missing data plus disambiguation class 1 (weak field, not
annealed). The file's DATASUM and CHECKSUM match the pin, so these words are
genuine. All 19 lie on the east limb, 0.89-2.68 px inside R. The inversion
left these limb pixels as missing, and the disambiguation step still wrote a
class into them. The first download rejected the file under the stricter rule
"bit 31 only as the exact word 0x80000000". The words are kept verbatim. All
three checkers now allow 0x80000000 | c only with c in {1,3,7}, only at
R - 4 <= r <= R + 1 px, and at most 1000 per image. Every other combination
with bit 31 is fatal. They are counted as non-missing pixels (top nibble 0x8)
in the per-sample histograms. The index records `limb_tagged_missing_words`
and the radial range `limb_tagged_dr_px` for each sample. The selftest checks
legal and illegal placements.

## Relation to confid_map (the main overlap risk)

`jsoc_hmi_b720s_fulldisk_disambig_confid_codes_u8` (accepted, 8-bit) collects
the `confid_map` segment of the **1 Jan / 1 Jul** records of the same series.
confid_map is a 0..6 index computed from the same inversion conditions. A
joint decode of the 2024-04-01 `confid_map` (one 3 MB author-time probe file;
this recipe never fetches it) and `info_map` gives:

- H(confid_map | info_map) = 0. confid_map is an exact function of the
  info_map top byte: the number of weak-signal flags among bits 28-30 gives
  codes 1-3, a non-zero convergence nibble gives 4, missing gives 6.
- H(info_map) = 2.58 bits/px, H(confid_map) = 1.95 bits/px, and
  H(info_map | confid_map) = 0.64 bits/px. info_map adds which weak-signal
  flags fired (e.g. code 1 splits into 0x40 low-B_los-only and 0x10
  low-Q/U-only) and the disambiguation class.

So info_map carries strictly more information than confid_map, as a packed
bit word with a different byte regime and width. Its records (1 Apr / 1 Oct)
are disjoint from confid_map's (1 Jan / 1 Jul), so no file or record is
shared. Even so, the two series are not independent physics: both report the
pipeline state of the same inversion. A judge may weigh this.

Other neighbours:

- `nasa_heliocloud_sdo_hmi_vector_br_i32` uses hmi.B_720s records too, but
  collects the re-gridded Br field values from the HelioCloud bucket. That is
  a different quantity and a different file.
- `jsoc_hmi_sharp_patch_masks_u8` collects SHARP `conf_disambig` cutouts:
  a different series and a different quantity.

## Byte-level breadth (Strict v2: author-time probe, then final run)

`zlsim.py gate` was run on the two probe images (2017-04-01, 2024-04-01) with
a temporary manifest under /tmp. Results:

- verdict STRONG, nearest family `mpc_gnatsgo_nccpi3all_crop_productivity_f32`
  at fdist 0.650;
- best_bf 14.38, top op `zl.tokenize_numeric`, gap -3.9 %;
- mode share 0.327, so no fill warning.

fdist to the 32-bit flag-word families, computed in the same standardized
V2 space:

| family | fdist |
|---|---|
| `mpc_sentinel3_olci_lfr_lqsf_flag_word_u32` | 0.931 |
| `noaa_goes18_abi_l2_aicef_ice_concentration_pqi_word_u32` | 0.994 |
| `mast_jwst_nircam_sw_rate_dq_flag_word_u32` | 1.309 |
| `irsa_spherex_qr2_l2_flags_bitfield_word_u32` | 1.358 |
| `nasa_heliocloud_sdo_hmi_vector_br_i32` | 1.230 |

**Final run on the 14 built samples (2026-12-22).** `gate.py` passes with no
warnings: 234,881,024 values, 939,524,096 bytes, 14 samples. `zlsim.py gate`
(Strict v2) gives:

- verdict STRONG, with no redundant series, sibling clones, fill warnings or
  interleave warnings;
- best_bf 14.458, top op `zl.tokenize_numeric_sorted`, production geomean
  13.85, gap -4.0 %;
- mode share 0.332;
- nearest neighbours (fdist / d_bf):
  - `mpc_gnatsgo_nccpi3all_crop_productivity_f32`: 0.651 / 0.99
  - `noaa_ocs_bluetopo_4m_bathymetry_elevation_f32`: 0.686 / 0.46
  - `macrostrat_units` t_interval_age: 0.696 / 0.23
  - `nasa_gliht_lidar_canopy_height_model_f32`: 0.779 / 0.82

All four are far outside the clone thresholds (fdist 0.15, d_bf 0.05). None
of the 32-bit flag-word families is among the nearest.

## Scope and homogeneity

- **Epochs:** 14 semiannual epochs at 00:00:00 TAI on 1 Apr / 1 Oct, from
  2020-04-01 to 2026-10-01. Each target month takes the first day 1..7 whose
  record passes the filters, and day 1 passed for all 14. The 1 GB cap
  (14 x 67,108,864 bytes) bounds the count. The most recent 14 Apr/Oct slots
  were chosen so the set spans the 2020 solar minimum and the cycle-25 rise,
  maximum (2024-2025) and early decline. All 21 Apr/Oct slots from 2016-10
  would be 1.41 GB.
- **Record filter:** QUALITY == 0x00000000.
- **One processing regime.** Every pinned record has:
  - INVCODEV `vfisvcombine FD10 2013 Apr. 30; uses time-dependent HMI filter phase maps`
  - CODEVER5 `disambig_v3.c,v 1.18 2015/04/23`
  - AMBCODEV `disambig_v3 2013 Dec 06`
  - AMBGMTRY 2
  - AMBNEROD 1

  Pre-2016-05 records use older inversion builds, as recorded by the confid
  recipe's survey.

  One pinned record was reprocessed later: 2025-04-01 has processing DATE
  2026-11-02, with the same version keywords. sources.tsv pins the DATE.
  resolve_plan.py fails if it changes, and the recipe must then be
  re-pinned.
- **Volume:**
  - samples: 14, each 16,777,216 values (67,108,864 bytes)
  - primary output: 939,524,096 bytes
  - download: 648,636,480 bytes of RICE_1 FITS (46.1-46.5 MB per file)
- **Sample naming:** `samples/<id>/info_map_word_u32/<YYYYMMDD>.u32`.

## Pipeline

- `discover.sh` (author time only) runs one `jsoc_info op=rs_list` query over
  days 1..7 of the 14 target months. It applies the epoch and regime rule,
  then sends a paced `curl -I -L` (size) and a 5,760-byte range GET (DATASUM,
  CHECKSUM, ZBITPIX, BLANK) per chosen file. It writes `sources.tsv` and
  sends no export requests.
- `download.sh`:
  1. Checks `sources.tsv`: sha256, 14 records, 1 Apr / 1 Oct only, aggregate
     size, one regime, QUALITY 0.
  2. Fetches evidence, warn-only: the CC0 notice, sharp.htm and the arXiv
     abstract.
  3. Runs one `jsoc_info` query to resolve the current SUMS directories and
     re-confirm the pinned keywords.
  4. Fetches each file with resumable `curl -fL -C - --retry 10
     --speed-limit 1024 --speed-time 120` into a `.part` file, without
     `--max-time`. It then checks the pinned size and runs
     `scripts/check_payload.py`: full decode, header regime, DATASUM and
     CHECKSUM (self-consistent and equal to the pins), word rules and limb
     geometry. All 14 files are required.
- `build.sh` first runs `scripts/selftest.py`, which takes about 30 s:
  - A CFITSIO `fits_rcomp` (32-bit) port encodes synthetic rows that
    exercise every block code (-1..25), wraparound and short final blocks.
    Both decoders must reproduce them exactly and must reject truncated and
    over-long tiles.
  - A synthetic info_map-like 4096 x 4096 FITS file with a real ASCII
    CHECKSUM must decode identically through both paths. Five header and
    checksum corruptions must be rejected.
  - The word and limb rules must accept the clean image and reject nine
    corruptions.

  Build then runs `scripts/build.py`, which decodes the 14 files in parallel
  in about 6 s per file.
- `verify.sh` runs `scripts/verify.py`, about 8 s per file. It has its own
  header walker, its own checksums and a byte-wise Rice decoder (a port of
  CFITSIO `fits_rdecomp`). It compares every row byte for byte, recounts the
  index statistics and re-applies the word and limb rules with its own
  row-scan geometry. It also checks non-degeneracy:
  - at least 8 distinct words;
  - modal share below 0.80;
  - at least 4 populated top nibbles and 3 populated disambiguation classes
    per image;
  - bits 0, 1, 2, 28, 29, 30 and 31 populated in the series.

  Last, it checks scope, the manifest totals, the floor and the cap.

Decoder validation on real data: both decoders reproduce the 2024-04-01 file
(DATASUM verified) identically, and the limb geometry matches to 0.0002 px.

## License

CC0-1.0, per the JSOC CC0 notice (<http://jsoc.stanford.edu/JSOC_Data_Policy.html>),
which covers the `hmi.X` series. Credit "Courtesy of NASA/SDO and the HMI
science team" and cite Hoeksema et al. 2014.
