# LBNL API LaBr3 gamma event energy float64 development

## Outcome

Accepted `zenodoml_lbnl_api_labr3_gamma_event_energy_f64` after one docs-only repair cycle.

The family holds the per-event calibrated gamma-ray energy recorded by the LaBr3 detectors of LBNL's associated-particle-imaging (API) 3-D elemental imager. The imager pairs a DT neutron generator, with alpha tagging, and LaBr3 gamma detectors.

It is a new quantity for the corpus. The closest existing per-event detector-energy families are raw u8/u16 pulse-height or energy-step codes. Strict v2 rates the family OK: the nearest family is `empiar_relion_refine3d_particle_euler_angles_f64:angle_tilt_f64` at fdist 0.171, d_bf 1.6%, c_top3 25.7%, not a clone.

## Source and rights

- **Deposit:** M. Ayllon Unzueta & A. Persaud, *An in-situ 3D elemental imager for planetary missions based on active neutron interrogation*, Zenodo, 2025, doi:10.5281/zenodo.16755967.
- **License:** CC BY 4.0. DataCite rightsList: 'Creative Commons Attribution 4.0 International', rightsIdentifier `cc-by-4.0` (SPDX).
- **Access:** zenodo.org returns 403 to the collection network. The files are read from the Hugging Face mirror `Zenodo-ML/In-Situ-3D-Elemental-Imager-Planetary-Missions-Active-Neutron-Interrogation` at pinned revision `5e6c9adef4e3fa791275ff2e13053480b1dc9212`.
- **Mirror check:** the tree must list exactly the 13 run files, with the sizes and LFS sha256 oids pinned in `files.tsv` (2,183,242,618 bytes).
- **Re-encoding:** the mirror import re-encoded 12 files with parquet-cpp-arrow 26.0.1 (ZSTD). RUN-00020 keeps the authors' parquet-cpp-arrow 16.1.0 encoding (SNAPPY).
- **Preserved metadata:** all 13 footers keep the authors' pandas metadata: pyarrow 16.1.0, pandas 2.2.2, RangeIndex(0, num_rows, 1), energy float64.
  - Arrow re-encoding of DOUBLE is lossless, so the values and row order are expected to be the authors'.
  - `lbnl.check_provenance` pins all of the above.

## Shape and conversion

- **Natural record:** one acquisition run file.
- **Segmentation:**
  - Ten runs have a single channel→energy map.
  - Runs 00012, 00013 and 00018 each switch once, mid-run, to the same curve shifted by a constant integer channel offset (163, 38, 83). They are split exactly at the first conflicting row: 3,801,019, 3,501,265 and 1,389,580, pinned and re-derived on every build and verify.
  - At the run 00012 split the spectral lines drop about 1%, within the run-to-run gain spread.
- **Download:** only the sha256-pinned footers and the `energy`, `energy_orig` and `LaBr[y/n]` column chunks are range-fetched: 204 chunks, 233,525,711 bytes, of which 125,024,966 are `energy`.
- **Decoder:** a pure-stdlib Parquet reader covering the Thrift compact footer, ZSTD via `compression.zstd` or the zstd CLI, pure-Python SNAPPY, and PLAIN dictionary pages with RLE_DICTIONARY pages.
- **Output:** each segment's `energy` DOUBLEs are written bit-for-bit as little-endian IEEE 754 float64.
- **Checks:**
  - `LaBr[y/n]` must be True on every row.
  - Nulls, NaN/inf and energies outside (0, 20) are fatal.
  - Decoded min/max must equal the footer statistics.
- **Not emitted:** `energy_orig` (an integer stored as DOUBLE, fetched only for the segmentation check), A–D, dt and X/Y/Z.

## Accepted output

- Runs: 13 (the full published population, all of 2024-08-21)
- Primary samples: 16
- Primary values: 50,161,752
- Primary bytes: 401,294,016
- Minimum sample: 1,389,580 values (run 00018 cal1)
- Median sample: 3,355,076.5 values
- Maximum sample: 4,932,405 values (run 00015)
- Distinct values per sample: 61,145–64,715; union over all samples exactly 65,536 doubles, 0.033482 to 12.878203 MeV
- Aggregate SHA-256 of the sample bytes in index order: `6a30acf2490be2485e075eeac7ef2ec74f49bae8f78cbf05533a8694900dba34`

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I re-ran it myself; exit 0 in 1m54s. The self-test passed, and all 16 samples were re-derived bit-exact with every index field matching.
- **Repair items:**
  - The recipe now reads 68 row groups and 204 chunks; `chunks.tsv` holds 204 rows, 68 per column, with byte totals 125,024,966 / 108,333,095 / 167,650.
  - The "byte mirror" claim is replaced by the measured re-encoding fact.
  - The energy-scale wording now states the ~1% gain step.
  - The build.sh header now says one sample per calibration segment.
  - Python < 3.14 support is documented, and the self-test falls back to the zstd CLI.
- **Footers:** I extracted created_by and the pandas JSON from all 13 footers with my own script, and they match the docs and pins.
- **Bytes** (my own struct/array scripts):
  - All values are finite.
  - 0 of 5,000 random values per sample are f32-exact, so this is full-mantissa f64.
  - Mode share is about 0.025%, and lag-1 repeats run 8–23 per 200k.
  - Every sample's sha256 matches the index.
- **Independent decode:** I parsed the dictionary pages of r00010_rg00 and r00026_rg02 with my own compact-Thrift reader and the zstd CLI. Every dictionary double appears in the corresponding sample.
- **Unit:** my background-subtracted centroids are H 2.218 and O 6.133 MeV in run 00010, and in run 00012 2.209 / 6.121 (cal1) against 2.178 / 6.074 (cal2). This confirms MeV and the documented gain step.
- **Rights:** the DataCite JSON confirms CC BY 4.0 for the exact deposit and creators. There are no credentials in any script and no personal data.
- **Novelty:**
  - `novelty.py` term, type, instrument and archive queries find nothing outside this candidate.
  - `--url` crashes on a malformed URL in another recipe, so I grepped by hand: the other Zenodo-ML mirror recipes are different records.
- **Strict v2:** OK. No redundant, sibling, fill or interleave flags.
- **Minor caveats:**
  - The README's illustrative run-to-run line range is not an exact extreme (my RUN-00020 O-line estimate is 6.045 MeV), but `usage_notes` correctly states gain differs by up to ~1–2%.
  - 16 samples is below the soft ~20, but it is the whole population.
