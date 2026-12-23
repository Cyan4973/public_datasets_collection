# DEA WOfS multi-year clear-observation-count int16 development

## Outcome

Accepted `dea_ls_wo_fq_myear_clear_observation_count_i16` from Geoscience Australia's Digital Earth Australia product `ga_ls_wo_fq_myear_3`, dataset version 2.1.0, period `1987--P39Y` (1987-01-01..2025-12-31, Landsat 5 TM / 7 ETM+ / 8-9 OLI).

The recipe is distinct from the accepted `dea_ls_wo_fq_myear_water_observation_frequency_f32`:

- **Release.** That recipe uses v1.6.0, period 1986--P35Y.
- **File.** It uses `*_frequency.tif` and never downloads count_clear.
- **Quantity.** It stores a float32 wet/clear ratio in [0, 1]. This recipe stores the native int16 count of clear Landsat observations per 30 m pixel.

The count field is driven by cloud climatology and orbital path overlap: it doubles where neighbouring paths overlap. Its byte statistics are distant from every wired family (Strict v2 nearest fdist 0.39).

## Source and rights

- **Source.** Anonymous AWS Open Data bucket `dea-public-data`, `derivative/ga_ls_wo_fq_myear_3/2-1-0/x<XX>/y<YY>/1987--P39Y/*_final_count_clear.tif`.
- **Population.** 1,037 tiles.
- **Downloaded.** 40 COGs, 338,636,271 bytes in total. Each is pinned by size, SHA-1 and ETag in `sources.tsv`, and cross-checked against the producer's `.sha1` sidecar and STAC item: product, version 2.1.0, maturity final, region, period, EPSG:3577 and shape 3200x3200.
- **License.** CC BY 4.0. The DEA Knowledge Hub product page states "© Commonwealth of Australia (Geoscience Australia)." and "Released under Creative Commons Attribution 4.0 International Licence". It lists `ga_ls_wo_fq_myear_3` at 2.1.0 and count_clear as int16 with nodata -999.
- **DOIs.** Product 10.26186/150573; data citation 10.26186/146091.

## Shape and conversion

**Natural record.** One natural record is one complete 96 km DEA Collection 3 summary tile: the IFD0 full-resolution 3200x3200 grid.

**Decoder.** A pure-stdlib reader:

1. Parses the classic little-endian TIFF: SampleFormat 2, Deflate, Predictor 2, 800x800 tiles, LONG tile tables.
2. Inflates each tile.
3. Undoes horizontal differencing per row modulo 2^16.
4. Reinterprets the result as int16.
5. Writes the grid row-major (y, x), little-endian.

There is no rescaling, remapping or cropping. The overview IFDs and the count_wet and frequency bands are not used.

**Selection.** Selection is a documented mechanical screen, recorded for all 1,037 keys in `screen.tsv`:

- The 200x200 overview has no -999.
- All 8 neighbouring tiles are also nodata-free.
- The overview median is at least 400.

819 tiles pass, and 40 are taken at positions floor(i*819/40).

**Value policy.** Build and verify apply the same rules, and each is fatal on failure:

- no -999 and no negative values
- max ≤ 5000
- at least 100 distinct values
- dominant value ≤ 50% of the grid and ≤ 80% of each 800-row band
- at least 50% of counts above 255
- no duplicate grids

## Accepted output

- Primary series: 1 (`dea_wo_fq_myear_clear_observation_count_i16`)
- Samples: 40, each 3200x3200, 20,480,000 bytes
- Primary values: 409,600,000
- Primary bytes: 819,200,000
- Value range: 0..1889. Per-tile medians 513..1281; per-tile max 1027..1889.
- Share above 255: minimum 0.711 (x65y35); most tiles above 0.99.
- Zero share per tile: median 0.08%. Five tiles exceed 8%: x65y35 28.7%, x63y42 10.9%, x52y36 10.8%, x46y45 10.0%, x59y27 8.7%.
- Largest dominant-value share: 0.287 over a grid, 0.368 over an 800-row band.

## Zero class (judge note)

Zero is a producer value distinct from the -999 nodata. It marks pixels that were never clearly observed. The DEA WO product page documents a per-scene High Slope flag (bit 16) derived from a DEM. count_clear excludes every flagged observation, so permanently steep pixels hold 0.

The README calls these zeros "scattered at pixel scale ... not in contiguous blocks", which understates them for x65y35. In the eastern half of that tile (the New England escarpment and gorges), 400x400 blocks are 65–83% zero. The zeros sit in fragmented ridge- and gorge-shaped runs: median 6 px, p90 42 px, longest sampled run 270 px. x52y36, x59y27 and x63y42 show the same pattern at about 10%. Counts between 1 and 400 stay under 0.5%, so this is a static mask class native to the band rather than noise. It is kept, as the recipe states.

## Judge checks

- **Gate.** `gate.py` PASS with no warnings.
- **verify.sh.** I re-ran it myself: exit 0, 40 of 40 samples byte-equal to the independent second decoder, manifest counts matched.
- **Build inputs.** `build.sh` and its scripts read only `.data/downloads`. Network access exists only in `download.sh` and the authoring-time `discover.sh`.
- **Selection.** I re-derived the stride from `screen.tsv`, and it gives exactly the 40 tiles in `sources.tsv`.
- **Independent decode check.** For x40y48 and x65y35, I decoded the producer's GDAL IFD1 overview. It equals the rounded or truncated 2x2 mean of the stored full-resolution grid at 100% of 28,396 sampled pixels per tile.
- **Byte inspection.** Done with stdlib `array` on several tiles:
  - Rows are smooth: 18–34% zero deltas and about 0.01% steps above 50 on flat tiles, the steps being path overlaps.
  - x37y49 is a single-path tile at 832..1047.
  - There are no negatives, no -999 and no duplicates.
  - int16 is the native signed type, and the upper byte is genuinely used.
- **Rights.** I opened the DEA Knowledge Hub page myself. It gives CC BY 4.0 for the exact product and version, and the bucket needs no credentials.
- **Novelty.** `novelty.py` (run through a /tmp wrapper, because the tool crashes on a bracketed URL in another recipe) found only the accepted frequency f32 recipe, with a different file, release and quantity. There were no downstream hits, and the type, instrument and archive all have 0 members.
- **Breadth.** Strict v2 measured OK: best_bf 4.27, gap -6.07%, nearest family r2r gyro heading u16 at fdist 0.39. No clone, sibling, fill or interleave flags.
