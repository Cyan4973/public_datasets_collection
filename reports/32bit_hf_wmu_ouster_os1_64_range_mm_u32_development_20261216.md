# WMU Ouster OS1-64 niro_2021 range-image uint32 development

## Outcome

`hf_wmu_ouster_os1_64_range_mm_u32` is accepted: per-scan raw range images from the WMU AD Assurance Lab's roof-mounted Ouster OS1-64 (Gen1, S/N 991951000513) on its Kia Niro. The scans come from the `niro_2021` collection of the Hugging Face dataset `AD-Assurance-Lab/ouster-lidar-drives`, pinned at revision `ffb426ec2b7bb88fcdaa3c9b5e16980ebaf246ad`.

This is the corpus's first range image from a spinning multi-beam lidar, at any width. The existing Ouster family, `canoe_ouster_os1_128_ambient_nir_u16`, holds the ambient near-infrared field of a different sensor, which is a different quantity. The 32-bit laser-range families hold LAS coordinates, xyz floats, planar Hokuyo float ranges, DIODE float depth, or laser-altimeter spot ranges. Strict v2 measured STRONG: the nearest family is `nasa_pds_maven_ngims_l1b_neutral_counts_u32` at fdist 0.6207.

## Source and rights

- Source: Hugging Face `AD-Assurance-Lab/ouster-lidar-drives`, revision `ffb426ec…` (lastModified 2026-11-11), `niro_2021/<drive>/lidar/scans_*.parquet`.
- Files: 47 parquet files, 13,926,891,016 B in full.
- Fetched: 216,131,115 B of `range_mm` column chunks, 370,587 B of footers and the 9,661 B dataset card.
- Dataset card SHA-256: `8209d09e8755bebdfadddb3fa2440802d95463e1bb936f3722809c28cfeea795`.
- Licence: CC BY 4.0. The card's front matter reads `license: cc-by-4.0`, and its Citation section reads "CC BY 4.0. Please cite the paper for the data you use". The Hub API returns `gated: false`, `private: false` and no `extra_gated_*` terms.
- Publisher: the recording lab (Automated Driving Assurance Lab, Western Michigan University; contact Z. D. Asher).
- Citation: Brown et al., *Sensors* 22(16):5999, 2022, doi:10.3390/s22165999, plus the dataset.

## Shape and conversion

Each natural record is one parquet row, which is one 360° scan. The record is the `range_mm` LIST<UINT32> of 65,536 values: 1024 azimuth columns × 64 beams, in the legacy `ouster_ros` azimuth-major order documented on the card.

Values are Ouster's 20-bit range field in millimetres, and `0` means no return. They are written unchanged as little-endian uint32, one file per scan.

Scope rules:
- Only `niro_2021` is used. `highway_2020` (reversed mount) and the 2023–25 recordings (new driver, `range` column, beam-major order) are excluded, so the family has one pixel order.
- From each of the 47 files, one full 50-scan row group is kept: `rg = i mod (file_rows // 50)`, so the windows move along each drive.

Decoding uses a pure-stdlib parquet reader (`scripts/owpq.py`, derived from the accepted `minipq.py`):
- thrift-compact footer and page headers
- ZSTD pages via `compression.zstd`, with the zstd CLI as fallback
- PLAIN uint32 dictionary
- RLE/bit-packed levels and indices
- rows split at repetition level 0

Nulls are fatal. The decoded chunk min/max must equal the footer column statistics. The intensity, reflectivity, noise and xyz columns are not emitted.

## Accepted output

- Primary series: `range_mm_u32` (uint32, little-endian, native_numeric)
- Samples: 2,350 scans of 65,536 values (262,144 B each)
- Primary values: 154,009,600
- Primary bytes: 616,038,400
- Drives: 11. Scans per drive range from 50 (`2021-01-18_fev_13-06-04`) to 650 (`2021-02-04_01`).
- No-return fraction: 0.38766 overall; per scan min 0.116, median 0.405, max 0.825
- Values above 65,535: 0.735% overall; present in all 2,350 scans
- Per-scan maximum: p50 152,400 mm; overall maximum 199,126 mm
- Download: 216,511,363 B, against 13.9 GB of full files

### Source artefacts kept as published

- 17 scans (0.7%) are partial records split at a scan boundary. They occur in consecutive pairs: scan N has about 330–361 empty trailing columns and scan N+1 has 289–664 empty leading columns. Fifteen are in `2021-02-04_01`, the drive the card says logged at about 3.3 Hz with dropped data. The other two are in `2021-01-18_fev_13-03-56`. These produce the highest zero fractions (up to 0.825).
- `2021-02-04_01` also has a persistent occlusion sector of about 48 all-zero columns at azimuth columns 664–712 in many scans. Its edges are ragged and not aligned to 16-column packets, so it is a physical blockage and not a packet drop.
- The `2021-01-18_fev_13-*` drives have two fixed empty columns, 603 and 982, in every scan.

The recipe README does not describe these artefacts, but the bytes are faithful copies of the source rows.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/hf_wmu_ouster_os1_64_range_mm_u32` passed with no warnings.
- **Verify:** `bash staging/…/verify.sh` exited 0 in 97 s with `{"samples": 2350, "bytes": 616038400, "zero_fraction": 0.38766, "fraction_gt_65535": 0.00735, "max_value": 199126, "verify": "ok"}`. verify re-decodes every chunk with an independent level walker and byte-compares every sample. build.sh reads only local files under `.data/downloads/`.
- **Bytes:** stdlib `array('I')` inspection of 10 samples, viewed as (1024, 64):
  - The top beam's no-return fraction is 0.42–0.96.
  - The bottom beam's median range is 6,890–7,233 mm in every drive. That matches roof height / sin(16.6°) ≈ 7 m, which physically confirms both the mm unit and the azimuth-major order.
  - The low byte is roughly uniform, so there is no lattice. The top byte is always 0 (20-bit field). Bits 16–19 are used in every scan.
  - Consecutive scans share only 0.05–2.4% exactly equal non-zero values, so they are not near-duplicates.
  - A zero-column audit of all 2,350 scans found the artefacts listed above.
- **Pins:** all 47 rows follow the documented selection rule; each has 50 rows, 3,276,800 values and ZSTD.
- **Rights:** the judge read the pinned card locally and checked its hash. A live Hub API probe confirmed the revision is ungated with `cardData.license = cc-by-4.0`. The org identity matches the card's wmich.edu contact. No credential patterns appear in any script.
- **Novelty:**
  - `novelty.py --url` matched no other recipe from this source.
  - Term hits for `ouster` were only ambient-NIR u16 families (one accepted, one blocked) and a u8 semantic-class family.
  - `--type laser_range` lists 22 families, none sharing this instrument line or archive.
  - Downstream `le-u32` has no lidar or range family.
  - Labelled `new_content_same_modality`: laser range exists at 32 bits, but no spinning-lidar range image exists at any width.
- **Strict v2 (driver):** STRONG; best_bf 3.6437, gap 3.03%, nearest fdist 0.6207. No redundant, sibling, fill or interleave warnings. The 64-beam column period is a 2-D raster of one quantity, not interleaved components.
- **Hygiene:** `scripts/__pycache__` is regenerated because `python3 -I` ignores `PYTHONDONTWRITEBYTECODE`. It is covered by `.gitignore`.
