# IBL Brain-Wide Map Neuropixels 1.0 AP-band raw voltage int16 development

## Outcome

Accepted `ibl_bwm_npx1_ap_raw_chunk_i16`. This is the first local family of raw Neuropixels voltage at any width. The IBL and Neuropixels families already in the corpus are spike-sorting outputs: `dandi_ibl_bwm_spike_amplitudes_f64`, `zenodo_npx_opto_templates_f32` and `dandi_000021_allen_npx_unit_spike_times_f64`.

The only 16-bit extracellular relative is `zenodo_open_ephys_continuous_i16`, a legacy Open Ephys / Intan wideband recording that spans the full int16 range. This family differs on instrument line, ADC lattice (10-bit) and filtering (hardware AP high-pass). Strict v2 measures it as novel (verdict OK).

It also meets the retry condition of the blocked `zenodo_spikeglx_neuropixels_i16`: an exact, permissively licensed SpikeGLX bin/meta pair with a simple decoder.

## Source and rights

- **Source:** the IBL public S3 bucket `ibl-brain-wide-map-public` (AWS Open Data, us-east-1), accessed with anonymous HTTPS range GETs.
- **License:** CC BY 4.0. The AWS Open Data Registry YAML (`awslabs/open-data-registry/datasets/ibl-brain-wide-map.yaml`) states `License: CC-BY 4.0` for "Project data in public bucket, ARN arn:aws:s3:::ibl-brain-wide-map-public".
- **Citation:** International Brain Laboratory et al., *A brain-wide map of neural activity during complex behaviour*, Nature 2025, doi:10.1038/s41586-025-09235-0.
- **Material:** mouse electrophysiology only. There is no personal data.
- **Pinning:** `sources.tsv` pins, for each insertion:
  - the object keys, which embed revision UUIDs
  - the `.ch` and `.meta` size and SHA-256
  - the whole-file `sha1_compressed`, where present
  - the chunk index and byte/sample ranges
  - the probe part and serial number

## Shape and conversion

The natural record is one insertion's AP recording. The 22 selected cbins are 30.7–57.4 GB each, 928 GB in total, so protocol rule 7 applies. The bounded unit is the format's own independently decodable mtscomp chunk: one 1-s chunk per insertion, at index `k = n_chunks // 2`, never the last chunk and never two chunks from one recording.

Conversion steps:
1. zlib-inflate the range-fetched stream. It must come out to exactly 385 × 30,000 × 2 bytes.
2. Take a running sum over each channel block to undo mtscomp's time differencing (`chunk_order F`).
3. Drop channel 384, the SpikeGLX sync word.
4. Write a channel-major [384, 30000] little-endian int16 matrix.

The output is the native ADC codes in [-512, 511], at 2.34 µV per code (gain 500, ±0.6 V range).

Selection is deterministic (`scripts/discover.py`, `discover_20261216.log`):
- labs are taken in sorted order, subjects in sorted order, and sessions newest first;
- only probe00 is used, the first qualifying session per subject, two subjects per lab;
- strict NP1.0 gates apply to the meta and `.ch` files.

churchlandlab is excluded because its metas lack `imDatPrb_type`: 33 rejects. 154 sessions were skipped because they publish no cbin.

## Accepted output

- Insertions / samples: 22 (11 labs × 2 subjects, 18 physical probes, 2019-12-07 to 2023-08-29)
- Values per sample: 11,520,000 (384 × 30,000)
- Primary values: 253,440,000
- Primary bytes: 506,880,000
- Download: 197,011,239 bytes, of which 193,317,239 are chunk ranges
- Global value range: [-512, 511]. Per-sample ranges run from [-116, 112] to [-512, 444].
- Constant sites: 0 in every sample
- Aggregate decoded SHA-256 (samples concatenated in index order): `3e94ef284128ad2cba6464afd612f9e83aa936362a123dfffaf32505697396d8`
- Strict v2: OK. best_bf 3.512 (`zl.delta_int`), production gap -0.05%.
  - Nearest neighbour: `tr_train:loghub_openstack_templates_i16_var`, fdist 0.38
  - Next: geneactiv wrist accel at fdist 0.41 (not a clone: fdist ≥ 0.15, gap -18.3%), oscgrid at 0.47, TRACE 171 at 0.48

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **verify.sh:** I ran it myself. Exit 0, 22 samples, 506,880,000 bytes, a full diff-stream inverse check on every value.
- **Independent decode:** a stdlib script in `/tmp/autocollect/` decoded all 22 downloaded chunks (zlib + `itertools.accumulate`). Spot-checked channels (0, 1, 100, 191, 250, 383) match the stored samples exactly.
- **Sync channel:** channel 384 is a 2-value (0/64) 1 Hz square wave, so dropping it is correct.
- **Byte statistics:**
  - entropy 6.0–7.7 bits; first-difference entropy 4.2–5.6 bits
  - mode share 1.4–3.7%
  - lag-1 autocorrelation 0.70–0.99, which confirms the channel-major layout
  - adjacent-site correlation exceeds distant-site correlation, as expected from probe geometry
- **Saturation:** natural ADC saturation shows as 79 codes at -512 in DY_009 and 35 at 511 in PL015.
- **Artifact:** PL016 carries a strong common-mode artifact (inter-site correlation 0.94–0.99). It is natural recording content and is kept.
- **Homogeneity:** I re-parsed all 22 imroTbls. Bank 0, external reference, AP gain 500, LF gain 250 and the AP filter on hold for every row of every insertion.
- **Standby channels:** the two cortexlab insertions set `imStdby` on 6 sites (18, 22, 25, 38, 44, 48). These sites are near-flat (3–5 distinct codes) but not constant, and they are kept as native. The README does not mention them. This is a documentation nit, not a defect.
- **Rights:** I fetched the AWS registry YAML myself and confirmed CC-BY 4.0 on the exact bucket ARN. A grep found no credentials.
- **Task claim:** small S3 listings confirmed `_ibl_trials` objects in the wittenlab dop_47, churchlandlab_ucla MFD_05 and hausserlab PL016 sessions. dop_* is the IBL task with laser stimulation.
- **Novelty:**
  - `novelty.py --terms` and `--type/--instrument/--archive` found no raw Neuropixels voltage and no other user of this bucket's raw ephys.
  - `novelty.py --url` crashed (`ValueError: Invalid IPv6 URL` while normalizing a URL), so I fell back to grepping manifests, the registry and the ledger for the bucket host.
  - Labelled `new_source`, not `new_modality`, because raw extracellular i16 already exists locally (Open Ephys).
- **Minor:** chunk SHA-256s are recorded in `chunk_sha256.tsv` at download time but not pinned in `sources.tsv`. Integrity still rests on the SHA-256-pinned `.ch` chunk table, the exact length and the zlib Adler-32 trailer.
