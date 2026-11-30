# ESO VLT GRAVITY/CIAO adaptive-optics WFS gradients (float32)

Shack-Hartmann wavefront-sensor slope telemetry from the CIAO infrared
adaptive-optics systems of GRAVITY on the four VLT Unit Telescopes, recorded
in closed loop at about 500 Hz. One sample is one complete 30 s ESO AOT
telemetry record: its `GRADIENTS` image, 15000 frames x 2 slope axes x 68
subapertures, stored as raw little-endian IEEE float32 (8,160,000 bytes).

**ESO provenance (required credit).** Based on observations collected at the
European Southern Observatory under ESO programme 60.A-9278(C). Data from the
ESO Science Archive Facility. ESO retains copyright. The data are distributed
under CC BY 4.0 (ESO Data Access Policy,
https://archive.eso.org/cms/eso-data-access-policy.html). The policy lets third
parties redistribute ESO files under CC BY 4.0 provided that "Credit to the ESO
provenance of the data must be acknowledged, and the file headers preserved."
This recipe emits decoded values only. The unmodified upstream files, with
their headers, are referenced per sample (`source_member`).

## Source

- Hugging Face dataset `Emulated-Inc/sci-vlt-turbulence-from-ao-telemetry`,
  pinned revision `bae8db0a4f1989458f23bc8a8108925da846ea14` (license tag
  `cc-by-4.0`, not gated). It holds 4,500 ESO archive records
  (`CIAO.<timestamp>.fits.gz`, the ESO file with only the `PIXELS` extension
  removed) from 59 nights between 2017-03 and 2018-11, split across 12
  uncompressed tar shards (57.35 GB). `labels.csv` is the first member of
  `train-000.tar`. It lists file, night, telescope, seeing and tau0 in tar order.
- Format: ESO Adaptive Optics Telemetry (AOT 1.0.0) FITS, with 17 BINTABLE
  metadata HDUs followed by IMAGE HDUs. `GRADIENTS` has BITPIX=-32,
  NAXIS1=68 (subaperture, fastest), NAXIS2=2 (x/y) and NAXIS3=15000 (frame).

## Selection (64 records, pinned in `members.tsv`)

`discover.sh` walked the 512-byte tar headers of all 12 shards (4,501
members) with range GETs. The tar order equals the `labels.csv` order.
`scripts/probe_member_headers.py` read only the first 160 KiB of the middle
record of each (night, telescope) group (228 records). In every probed record
both loops were `Closed`, the HO frame rate was 499.86-500.34 Hz, and
`GRADIENTS` was [68, 2, 15000]. `scripts/select_members.py` then picks one
record per night (all 59 nights), cycling UT1->UT2->UT3->UT4. It adds a second
telescope for the 5 nights with the most records. The result is 64 records,
16 per UT, drawn from all 12 shards. For each record it pins the tar offsets,
the member size and the gzip trailer (CRC32, ISIZE).

## Scripts

- `download.sh` first checks the revision sha, the license tag and the HF
  README provenance text. It checks the revision tree's shard LFS ids against
  `shards.sha256` (which hashes whole shards, so it **cannot** check partial
  fetches). Then, for each member, it re-validates the tar header at the
  pinned offset (name, size, header checksum) and fetches the exact byte range
  with manual resume (`-r` from the current `.part` size, stall abort via
  `--speed-limit 1024 --speed-time 120`, no `--max-time`). It rejects any
  non-206 reply. Finally it runs `scripts/validate_member.py`: pinned gzip
  trailer, full stdlib inflate with CRC32/ISIZE check, FITS walk, ARCFILE,
  TELESCOP (UTn <-> ESO-VLTI-An) and GRADIENTS shape. Total download is
  815,988,133 bytes of members plus 279 KB of labels and metadata.
- `build.sh` (`scripts/build_gradients.py`, `scripts/ciao_fits.py`) works
  from local files only. It inflates each file with zlib, walks the HDUs in
  2880-byte blocks (data size = |BITPIX|/8 * GCOUNT * (PCOUNT + prod NAXISn),
  padded to 2880), applies the record policy, byte-swaps the GRADIENTS data
  unit from big- to little-endian, and writes one `.bin` file per record. It
  also writes `index/<id>/samples.jsonl` and
  `filtered/<id>/ingest_stats.json` (per-record and global min/max, zero
  fraction, distinct-value count, exclusions).
- `verify.sh` (`scripts/verify_gradients.py`) does not import the build
  code. It re-inflates each record with the `gzip` module, walks the HDUs
  with its own card scanner, re-applies the policy, and decodes with
  `struct '>f'` / `'<f'`. It byte-compares every sample, checks the index
  fields, sha256, stored-float32 min/max and zero fraction, checks the
  manifest `sample_count`/`total_size_bytes`, and rejects duplicates and
  degenerate records.

## Record policy (build and verify)

A record is kept only if all of the following hold:

- HO and TT loop `STATUS` are `Closed`.
- The HO `FRAMERATE` is within 1 Hz of 500 Hz.
- `GRADIENTS` is exactly 68x2x15000 with BITPIX=-32 and identity BSCALE/BZERO.
- Every value is finite.
- The record is not constant.
- At most 50% of its values are exactly zero.

Failing records are excluded whole and listed. Nothing is imputed.

## Notes and caveats

- The values are centroid ratios (weighted centre-of-gravity). Realized over
  the 64 records (`filtered/<id>/ingest_stats.json`): 1,109,163-1,570,825
  distinct values per record out of 2,040,000, and 4,734,829 distinct values
  globally. Exact zeros make up 0-0.0002% of each record (8.0e-7 globally).
  Per-record ranges lie within [-1.61, 1.77] px.
- The density of the lattice depends on the guide-star flux. The upstream
  pool also holds low-flux records. One example is
  `CIAO.2017-03-28T23:17:48.440`, the first record of `train-000`, which was
  used to test the parser and is not selected. It averages about 109
  INTENSITIES counts per subaperture per frame, against about 3,600-5,200 in
  the selected records. That gives a coarse lattice: 21,781 distinct values,
  0.53% exact zeros and a range of [-1.98, 1.94]. The card's 200k-value probe
  (14,767 distinct, ~0.5% zeros) came from that regime. All 64 selected
  records, each the middle record of its night and telescope, turned out to
  be high-flux. The selection does not filter on flux, so this is a property
  of the pinned set, not a guarantee of the record policy.
- `INTENSITIES` (integer-valued photon sums stored as float32), HODM/ITTM
  mirror positions, control matrices and reference slopes are deliberately not
  emitted, because they are different quantities.
- The index carries seeing and tau0 from `labels.csv` as metadata only.
- The HF copy is a third-party repackaging. Its licence chain is the ESO
  policy above, and the files keep their ESO `ARCFILE` names and headers.
