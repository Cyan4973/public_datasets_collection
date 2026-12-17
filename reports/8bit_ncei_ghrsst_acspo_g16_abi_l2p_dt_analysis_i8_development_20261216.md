# GHRSST ACSPO GOES-16 ABI L2P dt_analysis int8: development report

## Outcome

Accepted `ncei_ghrsst_acspo_g16_abi_l2p_dt_analysis_i8`. It collects the native int8 `dt_analysis` variable of NOAA/STAR ACSPO v2.70 GHRSST GDS2 L2P full-disk granules for GOES-16 ABI, archived at NOAA NCEI.

`dt_analysis` is the per-pixel deviation of the ACSPO split-window sub-skin SST retrieval from the CMC 0.1° L4 reference analysis. It is stored as signed 8-bit counts of 0.1 K.

This is the corpus's first SST-deviation family and its first GHRSST/ACSPO material. The only local SST family is `noaa_cdr_oisst_v21_sst_i16`, which is absolute L4 SST at 16 bits: a different quantity, processing level and width.

## Source and rights

- **Source:** NCEI GHRSST L2P archive, `https://www.ncei.noaa.gov/data/oceans/ghrsst/L2P/GOES16/STAR/2024/<DOY>/<YYYYMMDD>210000-STAR-L2P_GHRSST-SSTsubskin-ABI_G16-ACSPO_V2.70-v02.0-fv01.0.nc`
- **Granules:** 23 whole NetCDF4 files, pinned in `sources.tsv` by Content-Length, ETag, Last-Modified and SHA-256.
  - Total: 1,006,497,365 bytes, plus the 1.5 MB NCEI ISO record.
  - Size: 37.6–53.5 MB each.
- **Producer:** NOAA/NESDIS/STAR (creator Alex Ignatov), a U.S. Government work.
- **License evidence:**
  - Every granule carries `license = "GHRSST protocol describes data use as free and open"`. Build and verify require this exact string.
  - The NCEI ISO 19115-2 record `gov.noaa.nodc:GHRSST-ABI_G16-STAR-L2P` states `accessLevel: public`.
  - Its constraints hold only the citation request (DOI 10.25921/ayf6-c438) and the standard NOAA/NCEI liability disclaimers.
  - `download.sh` re-fetches the record and fails on restrictive wording.
- **Citation:** Ignatov et al. (2019), GHRSST NOAA/STAR GOES-16 ABI L2P America Region SST v2.70 (GDS2), NOAA NCEI, https://doi.org/10.25921/ayf6-c438.

## Shape and conversion

**Natural record and selection**
- Each natural record is one hourly L2P granule covering the full GOES-16 disk on the 2 km ABI fixed grid (nj = ni = 5424).
- One sample is the complete `dt_analysis[0, :, :]`: 29,419,776 int8 values in stored row-major (nj, ni) order.
- Selection rule (`discover.sh`): the 21:00 UTC granule on, or the first available day within 6 days after, the 1st and 15th of every month of 2024.
  - 01-01, 09-01 and 11-15 shift to 01-02, 09-04 and 11-16.
  - 12-01 is dropped because DOY 329–349 are absent upstream.
  - One fixed hour keeps the diurnal regime constant; 21 UTC had the lowest fill among the hours probed.

**Decode path**
- Pure-stdlib HDF5: `h5lite.py` from the accepted `noaa_cdr_seaice_conc_nh_daily_u8`, code unchanged, plus `acspo_dt.py`.
- v1 B-tree chunk index, 4 chunks of 2712×2712, deflate followed by a 1-byte shuffle (an identity).
- Per-chunk filter masks are honoured, and each chunk must inflate to exactly 7,354,944 bytes.
- The stored int8 counts are written unchanged. There is no scaling, cropping, masking or remapping.

**Checks on every granule**
- Global attributes: id, platform, sensor, version, GDS, institution and license; SSP longitude -75.2 ± 0.05; start_time and the time variable inside the 21 UTC hour.
- Variable: datatype, chunking, filter pipeline, scale 0.1, offset 0, fill -128, valid range ±127, units, source and comment.

**Fill policy**
- The fill value -128 marks space, land, cloud, ice and limb pixels without a retrieval. It is kept in place.
- Its count and fraction are recorded per sample.

## Accepted output

- Primary series: `dt_analysis_i8` (int8, native_numeric)
- Samples: 23
- Values / bytes: 676,654,848
- Values per sample: 29,419,776 (median and every sample)
- Valid (non-fill) values: 106,706,291 in total, 3,755,114–6,053,361 per sample
- Fill fraction: 0.794242–0.872361 per sample, mean 0.8423
- Valid range: -22..81 counts (-2.2..+8.1 K)
- Distinct values per sample: 74–100
- Download: 1,008,054,711 bytes on disk
- Aggregate SHA-256 over the sample digests in index order: `6bc904769530d25e1409b84d601a392a4ccd92fce65239c126144aadde61fe3e`
- Strict v2: OK.
  - Best ratio 10.11 (`zl.delta_int`), gap_pct -2.32.
  - Nearest family `local:noaa_goes_abi_flood_dcom_water_detection_u8` at fdist 0.306, d_bf 0.59, c_top3 0.59: not a clone.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **Verify:** I ran `verify.sh` myself: exit 0 in 31 s.
  - Selftest OK, 59 rejection cases.
  - All 23 samples byte-identical to the independent creation-order / row-wise re-decode.
  - Source SHA-256 values match the pins.
  - `build.sh` uses only local files.
- **Bytes:** I decoded all samples with stdlib Python.
  - The aggregate valid histogram peaks at +1 count (10.3%), with a short cold tail and a long warm diurnal tail. Per-sample mean is +1.07..+3.97 counts.
  - This matches ACSPO clear-sky screening (large negative deviations are screened out as cloud) and afternoon warming at 21 UTC.
  - Horizontal neighbour differences of valid pixels: 69.4% are 0 and 29% are ±1.
  - An ASCII map shows land blank and ocean retrievals.
  - Consecutive samples match on 8.7–10% of the pixels valid in both, so there are no near-duplicates.
- **Attributes:** decoded myself from the 2024-07-15 granule: the license string, institution, SSP -75.2, id, scale, fill, units, source and comment all match the manifest.
- **Fill warning (mode_share 0.876):** justified from the source.
  - -128 is the documented `_FillValue` for non-retrieved pixels; ACSPO L2P reports SST only for clear-sky ocean.
  - About 21.5% of the native square frame is off-disk space, and about 53% of the frame is fill in all 23 samples (space, land, limb).
  - No in-recipe repair helps. Cropping or tiling would be preparation; the hour was already chosen as the lowest-fill one; dropping fill would destroy the grid geometry.
  - The valid content is still substantial: 3.8–6.1 M values per sample.
- **Rights:** I parsed the downloaded ISO XML. Its constraints are the citation request and liability disclaimers only. No credentials appear in any script.
- **Novelty:** grep over datasets/, attempts/ and the ledger, plus `novelty.py --terms`, `--vocabulary` and `--type/--instrument/--archive` (0/0/0), found no GHRSST, ACSPO or SST-deviation family at any width.
  - The `--url` mode crashes on a bracketed URL in another recipe (a tool bug), so I grepped instead; the only NCEI /data/oceans hit is the unrelated Jason-3 waveform recipe.
  - Labelled `new_quantity`, not `new_modality`, because satellite SST rasters exist at 16 bits.
- **Minor notes (not blocking):**
  - The builder summary's "3.76–5.05 M valid pixels" understates the true maximum of 6.05 M; the README's 3.7–6.1 M is correct.
  - The README's "roughly -25..+82" is close to the measured -22..81.
