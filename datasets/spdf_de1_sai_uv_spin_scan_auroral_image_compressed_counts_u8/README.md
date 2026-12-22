# DE-1 SAI vacuum-UV spin-scan auroral images, native 7-bit compressed count codes (uint8)

Native `Image_Counts` (CDF_UINT1) of the vacuum-ultraviolet photometer of the
Dynamics Explorer 1 Spin-scan Auroral Imager (University of Iowa, PI L. A.
Frank, 1981-1991). The data come from NASA SPDF/CDAWeb daily files
`de_uv_sai_YYYYMMDD_v01.cdf` (product `uv_sai_cdaweb`), read from NASA's
anonymous HelioCloud S3 mirror `gov-nasa-hdrl-data1`.

- **Sample** = one spin-scan image record: 121 columns (scan lines, one per
  spacecraft spin) x 150 rows, 18,150 bytes, stored in CDF column-major order
  (column index fastest = raster order for the documented display
  orientation). The codes are the instrument's on-board quasi-logarithmic
  compression (0-127; the pinned `ExpandedCount` table maps code 127 to 1984
  counts) and are copied unchanged.
- **Homogeneity**: the UV photometer cycles among up to 12 filters, and their
  statistics differ a lot (see the 30-day probe in `manifest.toml`). Only
  filter 12 (peak 1300 Å) is kept: it was the most used filter in the
  30-day probe (642 of 1,568 frames, on 23 of 30 days, 1981-1988). Every file must
  carry the same 128-entry `ExpandedCount` table.
- **Scope**: 400 daily files evenly spaced over the 1,861 archived days
  (1981-09-23..1991-02-18). All filter-12 frames that pass the frame policy
  are kept. Days without filter 12 contribute nothing. Realized: 7,904
  frames (143,457,600 bytes) from 278 of the 400 days; of 20,186 source
  records, 12,185 were other filters, 39 overflow and 58 flat frames dropped.
- **Lean download**: about 90% of each 2-25 MB file is per-pixel float32
  geolocation. `download.sh` fetches only the 16 KiB blocks needed to walk
  the CDF structure and the `Image_Counts`, `Filter`, `Epoch` and
  `ExpandedCount` leaves. The planner in `scripts/sai.py` drives this round by
  round. Every range GET carries `If-Match` with the pinned ETag. This comes
  to about 0.46 MB per file and about 185 MB in total, against 3.98 GB for
  whole files.
- **License**: CC0-1.0 under the NASA Science Data license policy for NASA-led
  mission data. The files carry no restrictive notice, and the scripts check
  this.

## Files

| file | role |
|---|---|
| `discover.sh`, `scripts/discover.py` | authoring only: paginated S3 listing, evenly spaced selection, writes `sources.tsv` |
| `sources.tsv` | 400 pinned keys: date, key, size, ETag, LastModified (SHA-256 pinned in the scripts) |
| `download.sh` | license page check, liveness check, round-based range fetching, full inventory decode |
| `build.sh` | self-test, then `scripts/sai.py build`: samples, index and `ingest_stats.json` |
| `verify.sh` | self-test, then `scripts/verify_samples.py`: independent CDF v2 walk, byte comparison, index, totals and degeneracy checks |
| `scripts/cdf2.py` | pure-stdlib CDF v2.6 reader (4-byte offsets, GZIP CVVR, sparse block cache) and synthetic writer |
| `scripts/selftest.py` | synthetic CDF v2 round trip, planner loop, frame policy, both readers, rejection cases |

## Frame policy (build and verify)

Records are processed in order. A record is dropped, and counted under the
named reason, if:

1. Filter ≠ (12, 1300 Å): `dropped_filter`.
2. Epoch is FILLVAL or outside the file's UTC day: `dropped_time`.
3. Any code is above 127 (overflow, or FILLVAL 255): `dropped_overflow`.
4. One code covers at least 80% of pixels, or the frame has fewer than 16
   distinct codes: `dropped_flat`.
5. The frame is byte-identical to an earlier kept frame of the same day:
   `dropped_duplicate`.

## Probe notes (2026-12-22)

- **Listing**: 1,861 daily CDFs on 2 ListObjectsV2 pages (the first page alone
  is truncated at 1,000 keys), 18.4 GB in total.
- **File format**: magic `cdf26002`, NETWORK encoding, column-major, 39
  zVariables, all GZIP (CPR type 5) except Epoch.
- **Image_Counts layout**: `Image_Counts` is one CVVR starting at about
  byte 52,000 (0.2-1.0 MB compressed). `ExpandedCount` and `Intens_Tables`
  sit near the end of the file.
- **Early zlsim check** (Strict v2): run on 637 filter-12 probe frames from
  30 days, verdict OK. The nearest family was
  `goldencheetah_opendata_cycling_cadence_u8` at fdist 0.353. Polar VIS was
  not among the 10 nearest. Re-run on the realized 7,904-frame output
  (build phase): not redundant, best ratio 2.10 (top op `zl.delta_int`),
  nearest `openscore_string_quartets_mscx_note_pitch_u8` at fdist 0.275
  (threshold 0.15), then `knmi_uurgeg_hourly_visibility_vv_code_u8` at 0.277.
  Polar VIS was still not among the 10 nearest.
- **Test run**: a 3-file run of download, build and verify against a
  /tmp copy fetched 0.38-0.54 MB per file in 2 rounds. The independent
  verifier matched byte for byte.
