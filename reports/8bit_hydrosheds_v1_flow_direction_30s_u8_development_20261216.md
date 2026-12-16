# HydroSHEDS v1 30 arc-second drainage direction uint8 development

## Outcome

Accepted `hydrosheds_v1_flow_direction_30s_u8`.

The recipe collects HydroSHEDS v1 drainage direction (DIR) at 30 arc-seconds:
- For every land cell, DIR gives the ESRI D8 code of the steepest down-slope neighbour on the hydrologically conditioned, river-burned HydroSHEDS surface.
- Codes: 1=E, 2=SE, 4=S, 8=SW, 16=W, 32=NW, 64=N, 128=NE; 0 = ocean outlet or inland sink.
- The producer stores DIR natively as uint8.
- There is one sample per core continental raster, six in total.

Relation to the accepted sibling `hydrosheds_v1_flow_accumulation_30s_u32` (ACC):
- ACC is derived from DIR (TechDoc §3.8), but the two are different files (`hydrosheds-v1-dir` vs `hydrosheds-v1-acc` buckets) and different quantities.
- DIR holds 9-symbol routing codes; ACC holds heavy-tailed upstream counts.

Novelty and breadth:
- No drainage-direction family exists at any width locally, in the registry, in the ledger or downstream.
- Novelty: `new_quantity` within the geospatial-raster modality.
- Measured breadth: Strict v2 **STRONG**. The nearest family is `tr_train:cms__collection22._0.Tau_idAntiEle` (fdist 0.692, d_bf 0.316, c_top3 0.403). Best depth-3 ratio 2.963 (`zl.tokenize_numeric_sorted`), transformer gap -13.92%.

## Source and rights

- Source: the official HydroSHEDS server, Backblaze B2 bucket `hydrosheds-v1-dir`, uploaded 2022-04-08.
  - URL pattern: `https://data.hydrosheds.org/file/hydrosheds-v1-dir/hyd_<region>_dir_30s.zip`
- Download: 6 zips, 66,424,567 bytes.
  - Each zip is stored (uncompressed), with two members: the GeoTIFF and the TechDoc PDF.
  - Pinned and enforced: size, Backblaze SHA-1, SHA-256, member list, member CRC32 and the GeoTIFF layout.

| region | zip bytes | zip sha256 |
|---|---:|---|
| af | 14,601,343 | `01bbc541d53c46da1b8c51a7244b806d06c7651f3fe32dca5d9764fcf8bed8d2` |
| as | 12,215,300 | `c0fee7feabe13822515014e41205d3f8888788f423d060b5d111ac4a38f07406` |
| au | 7,179,698 | `3939b25bd6144e67077ee2a20712e8c2c1551aaf0faf8fa1585998ecb5f21bf1` |
| eu | 12,603,455 | `3f96e70c8a8d67fd073407466065604d96f8affe64601614e341e96fa3c963e3` |
| na | 10,475,242 | `a0d15bde15517d3f0f70bcf5e8551be6b19fe592fd74e70cc80b29d2345efd9c` |
| sa | 9,349,529 | `cb66a9c35a40c7a92eacb286ef8365a8f6fb5b4d59301bcd51437b1540294eb7` |

- License: the HydroSHEDS version 1 License Agreement (WWF), in Appendix A of TechDoc v1.4.
  - PDF sha256 `66d20ae9365c9c4a410a5af4bd27954ae6a736dce8f45f2fd1475f0fdfa407e4`; an identical copy ships in every zip.
  - §7.1: "All core data of HydroSHEDS version 1 ... are free for non-commercial and commercial use."
  - Exhibit A Table 1 lists "Drainage directions (DIR)" at 3 sec, 15 sec and 30 sec.
- Restrictions:
  - §2.1.2: no distribution "as a stand-alone product".
  - §2.1.3: the licensee must protect against unauthorized copying.
  - §2.2 and Exhibit B: a required WWF attribution statement.
  - §7.2: requested citation, Lehner, Verdin & Jarvis (2008).
- These are the same terms and the same handling as the accepted ACC recipe. The repository stores only the recipe, and decoded samples must not be published as a stand-alone dataset.

## Shape and conversion

**Natural record.** One continental GeoTIFF `hyd_<region>_dir_30s.tif`. The source has no finer record for this product and resolution, and the rasters are not tiled (collect, don't prepare).

**Decode.**
- Format: classic little-endian TIFF with BitsPerSample 8, SampleFormat 1, 128x128 tiles, LZW, predictor 1, GDAL_NODATA "255" and a 1/120° scale.
- Origin, size and tile count are pinned.
- Every tile decodes to exactly 16,384 bytes.
- Edge-tile padding is cropped by raster geometry, not by value. The padding is 0, which is also a legal code.

**Missing values.**
- Cells equal to 255 are dropped: 327,627,673 of 488,764,800 raster cells (67.0%), identical to the ACC nodata total.
- All other cells are kept unchanged in row-major order.
- Any byte outside the D8 alphabet is fatal in both build and verify.

**Scope.**
- The 30 s DIR population is 9 regional rasters: 6 SRTM-based core regions and 3 HYDRO1k-only regions (ar, gr, si), all entirely above 60°N.
- Only the 6 core regions are used, matching the ACC scope.
- The 15 s and 3 s DIR products (different upscaling levels) are not used.
- The eu raster (to 84°N) and the na raster (to 63°N) contain the producer's HYDRO1k-blended cells above 60°N inside their own natural records.

**Doc nits (no effect on the data).** The README says the as raster also reaches above 60°N, but its top edge is 57°N. It also names only ar and gr as excluded, when si exists too.

## Accepted output

- Series: `dir_30s_valid_cells_u8`, `role = "primary"`, `native_numeric`, uint8.
- Primary samples: 6
- Primary values / bytes: 161,137,127
- Median sample: 27,969,985 values

| region | valid cells | nodata | dominant code (share) | code 0 | sample sha256 |
|---|---:|---:|---|---:|---|
| af | 36,805,018 | 40,983,782 | 16 (0.1720) | 83,232 | `859ba356dfd046091df22969ab0eaa85332b07f85b01ad2344dd0fafd6e532d3` |
| as | 30,269,829 | 47,706,171 | 4 (0.1791) | 166,442 | `76c718198034616c42e7af42352f7c71298b454d005f97f07feb3d7c5cd63a68` |
| au | 14,066,119 | 86,244,281 | 16 (0.1723) | 286,277 | `3e9e7d3cab91b8c88bf51a3997a347a6665b020fd932e6b470366f38dd777207` |
| eu | 31,985,951 | 66,510,049 | 64 (0.1917) | 371,425 | `14c8dca8e131f050e0b15d65ff4914fe07652be15d2240c669233b82eeeb4638` |
| na | 25,670,141 | 46,157,059 | 4 (0.1837) | 282,803 | `b49f415fc1641b713b412d84321be132321e63c21c59c9990e3b423a76255cd1` |
| sa | 22,340,069 | 40,026,331 | 64 (0.1717) | 163,114 | `11ac52e2a531d07e25b272c87d5c920d4641f3ca9e783d7a78ae4199bd9886c9` |

Code shares over all regions:

| code | 0 | 1 | 2 | 4 | 8 | 16 | 32 | 64 | 128 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| share | 0.0084 | 0.1491 | 0.0841 | 0.1759 | 0.0820 | 0.1598 | 0.0806 | 0.1753 | 0.0847 |

Cardinal directions are about twice as frequent as diagonals, which is typical of D8.

## Judge checks

1. **Gate.** `gate.py` PASS with no warnings.
2. **Reproducibility.** I ran `verify.sh` myself: PASS in 9.2 s.
   - It self-tests the independent decoder, re-derives all six streams and matches them byte for byte.
   - It re-checks CRC32, valid+nodata = W×H, counts equal to ACC, the histograms, SHA-256 and the manifest totals.
   - `build.sh` reads only local zips. The scripts have no credentials and no network code outside `download.sh` and the documentation-only `discover.sh`.
3. **Routing consistency with ACC.**
   - Method: rebuild 384-row raster windows from the TIFF in af, au, eu (Arctic, HYDRO1k part) and sa. Map the DIR sample stream and the ACC sibling's uint32 stream onto the valid positions. Test ACC(c) = 1 + Σ ACC(n) over the neighbours n whose D8 code points to c.
   - Result: the equation held for **3,037,500 of 3,037,500** interior cells.
   - There were 0 two-cycles and 0 mismatches between stream and raster.
   - This confirms the decode, crop, nodata removal, row-major order and code semantics together.
4. **Duplication.** The overlaps of the regional bounding boxes (eu-as, eu-af, as-au, na-sa; 62.9 M cells) contain 0 cells that are valid in two regions, so there is no duplicated content across samples.
5. **Distribution.**
   - Order-0 entropy is 2.94-3.01 bits per sample; the maximum for 9 symbols is 3.17.
   - The xz-6 ratio is about 3.3, and the longest runs are 29-184 in 4 M-cell windows.
   - The eu bands above 60°N have longer runs (same-as-next 0.63-0.82) and more sinks (4-9.5%), but they are not degenerate (top code at most 32%).
6. **Rights.** I extracted the TechDoc text myself (the hash matches the pin) and confirmed §7.1, the Table 1 DIR row, §2.1.1, §2.1.2, §2.2 and Exhibit B.
7. **Novelty.**
   - `novelty.py` (URL and terms, then type, instrument and archive): same host only (ACC), and no drainage-direction family anywhere.
   - A HEAD probe confirmed that `si` exists (11.3 MB) besides ar and gr; it is HYDRO1k-only and correctly out of scope.
8. **Strict v2.** STRONG, and the redundant, sibling-clone, fill and interleave lists are all empty.
