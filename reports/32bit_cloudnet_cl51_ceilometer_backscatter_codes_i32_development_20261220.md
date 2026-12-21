# Vaisala CL51 ceilometer backscatter codes int32 development

## Outcome

Accepted `cloudnet_cl51_ceilometer_backscatter_codes_i32`.

The recipe decodes the native data-message backscatter profiles of three Vaisala CL51 lidar ceilometers from their daily raw log files, archived by ACTRIS Cloudnet:

| Site | Operator | Serial | Files |
|---|---|---|---|
| Ny-Alesund | AWI | F0520002 | `naYYMMDD.cl` |
| Neumayer III | AWI | F3460002 | `nmYYMMDD.cl` |
| Chilbolton | UKRI/STFC | K0150001 | `CYMMDD00.DAT` |

It is the fourth local `atmospheric_lidar_backscatter` family, after:
- the Lufft CHM15k `beta_raw` float32;
- the Vaisala LD40 non-negative codes as uint16;
- the MiniMPL count rate float32.

It is the first Vaisala CL31/CL51 material locally or downstream. Its representation also differs from those families: signed integer codes whose noise floor straddles zero, with range-squared noise growth and sparse liquid-cloud returns beyond 2^15. Strict v2 measures it OK.

## Source and rights

- **Source:** ACTRIS Cloudnet raw-files API, `https://cloudnet.fmi.fi/api/raw-files/{uuid}` and `https://cloudnet.fmi.fi/api/download/raw/{uuid}/{filename}`.
- **Pinning:** 21 files, pinned in `sources.tsv` by uuid, filename, size and API MD5. `sources.tsv` is pinned by SHA-256 `2a921279...` in `scripts/cl51.py`.
- **Record checks:** each per-uuid API record is re-checked for status `processed`, site id, instrument uuid, serial and `instrumentId = cl51`.
- **Download:** 750,131,403 bytes, fetched whole (the endpoint ignores Range).
- **Licence:** CC BY 4.0. docs.cloudnet.fmi.fi, section "License": "Cloudnet data is licensed under a Creative Commons Attribution 4.0 international licence." The statement is portal-wide. The same raw-files API and licence basis underlie the accepted `cloudnet_lindenberg_ld40_spf_backscatter_u16`, `cloudnet_lindenberg_fd12p_visibility_mor_u16` and `cloudnet_neumayer_minimpl_raw_copol_count_rate_f32`.
- **Attribution:** ACTRIS Cloudnet; AWI (Ny-Alesund, Neumayer); UKRI/STFC (Chilbolton).

## Shape and conversion

**Natural record.** One daily raw log file per sample. Each kept message is CL51 data message 2, subclass 6, with parameter line `00100 10 1540` (SCALE 100 %, 10 m, 1540 gates = 0-15.39 km). Its 7,700-hex-digit profile line is split into 1,540 five-digit groups and converted as:

```
v = int(g, 16)
v -= 0x100000 if v >= 0x80000
```

Values are packed as `<i`. Profiles are stacked in file order into a (profiles × 1540) matrix.

**Kept but not emitted.** Status, sky-condition and parameter lines and the logger timestamps are validated but not emitted.

**Drop rules** (identical in build and verify):
- framing
- CRC-16/CCITT
- parameters
- hex
- alarm
- date
- monotonic time
- constant profile

**Header variants.** `CL010126` (Ny-Alesund), `CL010326` (Chilbolton, and Neumayer up to early 2024) and `CL221026` (Neumayer from 2024-06). They differ only in unit id and firmware level.

**Excluded sites.** Other Cloudnet CL51 sites publish 6-hour, hourly or 5-minute files. They are excluded rather than stitched.

## Accepted output

- Samples: 21. Seven per site, on fixed nominal dates spread over seasons:
  - Ny-Alesund: 2017-2025.
  - Neumayer: 2023-2026.
  - Chilbolton: 2015-2025.
- Messages: 95,291. Kept profiles: 95,290. Dropped: 1 (alarm status, Ny-Alesund 2025-05-15).
- Primary values: 146,746,600.
- Primary bytes: 586,986,400.
- Sample size by site:

  | Site | Profiles per sample | Bytes per sample |
  |---|---|---|
  | Chilbolton | 2,880 | 17,740,800 |
  | Ny-Alesund | 5,215-5,442 | 32.1-33.5 MB |
  | Neumayer | 5,400-5,401 | 32.1-33.5 MB |

- Median sample: 8,200,500 values.
- Value range: -27,399..170,864.
- Beyond the int16 range: 7,673 values (0.005%), in 13 of 21 samples. The other 8 samples (3 Ny-Alesund, 4 Neumayer) fit in int16.
- Per-sample statistics:
  - negative fraction: 0.33-0.51;
  - distinct values: 6,384-42,101;
  - modal share: 0.20-2.12%.
- Aggregate decoded SHA-256, all samples in sorted path order: `f1cb61274d44832b9fa91b2940fa9cf07591e95a9a66565c5de9114c3ce735e9`.
- Strict v2: OK.
  - Nearest: local `encode_rnaseq_star_bam_template_length_i32` (fdist 0.274, d_bf 0.026, c_top3 0.037).
  - best_bf 2.83 with top op `zl.delta_int`; gap_pct -0.85.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Width caveat (accepted)

The upper 16 bits are almost always sign extension: hi16 is 0 or -1, apart from rare values of 1-2. Lane 2 takes 2-4 distinct values and lane 3 takes 2. The family is still not a widened or hollow code, for three reasons:

1. The native field is a 20-bit two's-complement code (range -524,288..524,287). No narrower standard width holds the realized values losslessly.
2. Values leave the int16 range in 13 of 21 samples, in up to 23% of a day's profiles: 662 of 2,880 at Chilbolton 2025-10-15 and 482 of 5,400 at Neumayer 2023-02-15.
3. Every beyond-int16 value is a positive code inside a contiguous high-backscatter layer (neighbours above 5,000), at liquid-cloud or fog heights.

This matches the accepted `openneuro_ds006812_slaser_mrs_twix_fid_f32` (median 0.024% beyond int16) and the EarthScope MT LFE series (0.57%). The README states the share plainly, and samples were not chosen to inflate it.

## Judge checks

- **Gate.** `python3 tools/autocollect/gate.py staging/cloudnet_cl51_ceilometer_backscatter_codes_i32`: PASS. Its single hollow-width warning came from a partial scan (-21,811..44,574) and is answered above from the full data.
- **verify.sh.** I ran `bash staging/cloudnet_cl51_ceilometer_backscatter_codes_i32/verify.sh` myself: exit 0. The selftest passed (16 synthetic messages, 12 negative cases). All 21 samples were re-decoded by the independent regex decoder (int.from_bytes + xor sign extension) and are byte-identical. The index fields and manifest totals were recomputed, and the beyond-int16 total is 7,673.
- **Local-only build.** `build.sh`, `verify.sh` and `cl51.py` make no network calls and contain no credentials. `sources.tsv` matches its pinned SHA-256.
- **Own decode.** My own minimal decoder matches the stored rows for nm230215.cl message 2000, C1021500.DAT message 1500 and na191015.cl message 4000.
- **Byte checks:**
  - 0 duplicate profiles in the checked samples.
  - Even- and odd-aligned adjacent-gate equality rates are the same, so there is no 20 m data duplicated onto 10 m gates.
  - Clear-sky range-squared noise is consistent across all sites and both firmware levels: top-gate SD ~550-700, 7-8 km SD ~150, ratio ~3.9.
- **Homogeneity probes:**
  - Low-noise far-range profiles occur only under instrument sky codes 1-4, never under code 0. They appear under SW 1.0x and under SW 2.10 (303 profiles at Neumayer 2026-05). This is condition-driven native output, not a regime split.
  - The pulse qualifier is L0032HN15 or L0032LN15: automatic receiver-gain switching on a sensitivity-normalized profile, so the unit and lattice are the same.
  - Every kept message has parameter line `00100 10 1540`.
- **Rights.** I fetched docs.cloudnet.fmi.fi myself and confirmed the CC BY 4.0 sentence. The per-uuid API record confirms site, instrument model Vaisala CL51 and serial.
- **Novelty.**
  - `novelty.py --terms cl51 ceilometer vaisala CL31` finds CL51 only in this candidate, and nothing downstream.
  - `--instrument vaisala_cl51_ceilometer` returns 0 families. `--type atmospheric_lidar_backscatter` returns 3. `--archive cloudnet.fmi.fi` returns 5.
  - The `--url` path crashed on every input ("Invalid IPv6 URL", a novelty.py bug triggered by some recipe's bracketed URL). I replaced it with a manifest grep: no `datasets/` manifest references `instrument=cl51` or `cl31`.
  - Label: `new_content_same_modality`, a new instrument line within atmospheric lidar backscatter.
- **Caveats for the record:**
  - The int32 upper half is mostly sign extension (see Width caveat).
  - Compression-wise it is close to the BAM template-length i32 family (d_bf 2.6%), which is not a clone only because its feature distance is 0.274.
  - The scout card's 7-site title is aspirational. The manifest and README correctly narrow it to the 3 realized sites.
