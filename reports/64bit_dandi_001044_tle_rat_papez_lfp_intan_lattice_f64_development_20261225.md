# DANDI:001044 TLE rat Papez-circuit LFP, right CA1, float64 development

## Outcome

Accepted `dandi_001044_tle_rat_papez_lfp_intan_lattice_f64` after one repair cycle.

The series is the raw local field potential (µV, 1 kHz) of the right CA1 depth electrode in chronically implanted pilocarpine temporal-lobe-epilepsy rats. It is new content in a known modality:
- it is the first local field potential family at 64 bits;
- lattice-quantised neural and biopotential voltages already exist at 64 bits (Muse EEG, loose-seal voltage, EMG, intracellular recordings);
- raw extracellular streams exist at 16 bits.

The repair cycle fixed a time-shifted near-duplicate. The first 540,000 values of `sub-RatE2_ses-20190707-ictal2` equal values 60,000..599,999 of `sub-RatE2_ses-20190703-ictal1` bit for bit, because the upstream stored the same content in two differently dated files. Build now drops shifted copies with a content-defined anchor rule. Verify re-implements that rule with an independent scheme and confirms each drop with a bit-exact run.

## Source and rights

- Source: DANDI Archive dandiset 001044, published immutable version `0.240905.0159`, "Dataset of long-term multi-site LFP activity with spontaneous chronic seizures recorded in temporal lobe epilepsy rats" (Zhejiang University).
- Population: 162 NWB files (17,935,587,444 bytes), 15 rats.
- License: CC-BY-4.0. The version metadata reads `"license": ["spdx:CC-BY-4.0"]` with access `dandi:OpenAccess`, confirmed live and in the cached `dandiset_version.json`. Every pinned asset is re-checked as OpenAccess on each download.
- Access: anonymous byte ranges through `https://api.dandiarchive.org/api/assets/<id>/download/`. curl `-L` follows the redirect to S3. Every 206 response must carry the pinned Content-Range total and ETag. No signed URLs or credentials are stored.

## Shape and conversion

- **Selection**: 5 evenly spaced session files per rat, taken in sorted path order, which gives 75 files. `sub-RatC13_ses-20231219-ictal1` has only a `small1` segment and is excluded, so 74 files are pinned in `sessions.tsv` with asset, blob, etag, sha256, B-tree and chunk address/size, and chunk SHA-256.
- **Natural record**: the file's own `<kind>1` ElectricalSeries segment, 600 s × 12 electrodes, H5T_IEEE_F64LE (600000, 12), chunked (600000, 1) with deflate level 4. The sample is column 2, the electrode whose group_name is `R_CA1`. This is checked per file against the electrodes table, the label and the ElectrodeGroup location.
- **Conversion**: a pure-stdlib HDF5 walk over cached 64 KiB metadata blocks, then the single stored chunk is inflated to exactly 4,800,000 bytes and written unchanged as little-endian float64. There is no rescaling, filtering or re-rounding.
- **Value policy**:
  - fatal: any non-finite value;
  - dropped and recorded:
    - any value off the k·0.195 lattice;
    - fewer than 1,000 distinct values;
    - more than 5% float32-exact values;
    - one value covering more than 80% of the sample;
    - byte-identical or shifted overlap with an earlier kept sample.
- **Drops**:
  - `sub-RatI7_ses-20200904-non`: 881 distinct values;
  - `sub-RatE2_ses-20190707-ictal2`: shifted duplicate, 4,179 of 4,621 anchors shared at offset −60,000, with a bit-exact run of 540,000 values.

## Accepted output

- Series: `r_ca1_lfp_microvolts`, float64 IEEE-754, little-endian.
- Samples: 72, covering all 15 rats (RatC13, E2 and I7 have 4 each, the others 5); 39 ictal and 33 interictal.
- Values: 43,200,000, 600,000 per sample.
- Bytes: 345,600,000.
- Value range: −6,376.5 to 6,389.565 µV. ADC codes run from −32,700 to 32,767, with saturation in a few ictal fragments.
- Distinct values per sample: 1,507 to 17,680. Float32-exact fraction: 0.0393 to 0.0407.
- Download: about 144 MB (124 MB of chunks, about 19.3 MB of HDF5 metadata, 0.5 MB of JSON).
- Aggregate SHA-256 of the samples concatenated in sample_path order: `1cb51d2db9e8248b429d32b39ac55557a8595d291de15dbdadfb6000acf62cbf`.
- Strict v2 verdict OK:
  - best_bf 6.62, top op `zl.tokenize_numeric_sorted`, gap −2.41%;
  - nearest family: beijing air_dewp (fdist 0.171, d_bf 0.54);
  - nearest neural family: dandi_002010 EMG (fdist 0.31).

### Signal quality (measured by the judge)

These are authentic raw recordings, and some samples are not clean hippocampal LFP:
- **Mains**: 12 samples are dominated by 50 Hz mains interference, with lag-10 autocorrelation between −0.58 and −0.995: all of RatC13 and RatC16, plus RatE5 20190405-non, 20190530-ictal1 and 20190603-non. Several others, such as B6 20230723-non, C3 and D17, carry noticeable but not dominant mains.
- **White noise**: RatR3 20220118-non is white amplifier noise (lag-1 autocorrelation 0.006). RatI7 20200907-ictal7 is near-white for about 70% of its length, with correlated content between about 180 and 420 s. The README does not list it.
- **Mean bias**: every sample has a mean of about −0.0975 µV, i.e. a consistent half-code bias in the published values.
- **Manifest wording**: the manifest's `semantic_meaning` quotes the authoring probes (codes ±7,500, 2,700–4,300 distinct). The realized output is wider, as listed above.

## Judge checks

- `gate.py staging/<id>`: PASS with no warnings.
- `bash verify.sh`: run by me, passed in 21 s. It re-walks the layout and re-decodes with zlib.decompress and struct. It re-derives lattice codes with Fraction, re-applies every rule including the independent overlap scheme, byte-compares the samples, and checks the manifest counts.
- Bytes: all 72 samples are byte-identical to `zlib.decompress` of the SHA-pinned cached chunks.
- Lattice and format: every value is exactly k·0.195, with IEEE double exponents consistent with µV magnitudes and about 4% float32-exact, so the width is honest.
- Overlap: my own third scheme (16-code windows chosen by an xor selector, range ≥ 10, about 9,800 anchors per sample, plus a sign-inverted comparison) found zero shared windows across the 72 kept samples.
- Layout: the third-party neurosift LINDI index for two pinned assets (B6 20230516-non, R3 20220118-non) matches the pinned chunk 0.2 offset and size exactly. It also confirms dtype `<f8`, zlib level 4, unit microvolts, conversion 1.0 and electrodes group_name[2] = R_CA1.
- Rights: license and access confirmed by a live API GET and in the cache.
- Novelty: novelty.py, run through a wrapper because one malformed recipe URL crashes the tool, found no 001044 recipe, registry, ledger (other than self) or downstream match. `--type/--instrument/--archive` returned 0 matches. The vocabulary has no LFP type at 64 bits.
- Strict v2: the driver's latest run (`zlsim_gate.20261225_095928`, on the 72-sample build) reports OK with no redundant series, sibling clones, fill warnings or interleave warnings.
- Homogeneity: one unit, lattice, electrode site, rate, segment length and acquisition protocol.
- Scripts: build.sh and verify.sh work on local files only. Network access exists only in download.sh/range_lib.sh, through curl, with stall-bounded resumable ranges. No credentials.
