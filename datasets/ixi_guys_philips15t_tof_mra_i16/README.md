# IXI Guy's Hospital Philips 1.5T TOF-MRA Volumes (Int16)

Eighteen complete 3D time-of-flight MR angiography (TOF-MRA) volumes of
eighteen distinct healthy adults. All come from one scanner and protocol
(Guy's Hospital, Philips 1.5T) in the IXI dataset. Each sample is one subject's
full NIfTI voxel array, 512 × 512 × 100 signed int16 at 0.46875 × 0.46875 ×
0.8 mm, with the stored codes copied unchanged.

## Source and license

- Dataset page: <https://brain-development.org/ixi-dataset/>
- Archive: `https://biomedic.doc.ic.ac.uk/brain-development/downloads/IXI/IXI-MRA.tar`
  (12,377,712,640 bytes, ETag `"2e1c4e800-504d8ae7e6cfa"`, Last-Modified
  2014-10-07; use https, http 301-redirects).
- License: **Creative Commons CC BY-SA 3.0** (share-alike), per the dataset
  page: "This data is made available under the Creative Commons CC BY-SA 3.0
  license. If you use the IXI data please acknowledge the source of the IXI
  data, e.g. this website." The page links
  <https://creativecommons.org/licenses/by-sa/3.0/legalcode>.
- **Attribution:** IXI Dataset, Information eXtraction from Images project
  (EPSRC GR/S21533/02), Biomedical Image Analysis Group, Imperial College
  London, <https://brain-development.org/ixi-dataset/>. Derived material must
  stay under CC BY-SA 3.0 (share-alike).

## Selection (how `selection.tsv` was resolved)

`discover.sh` (metadata only, run 2026-12-22) does the following:

1. Walks all 570 POSIX tar headers with 512-byte HTTP range requests. The next
   header is at `offset + 512 + ceil(size/512)*512`, and every header checksum
   is validated. There are 316 Guys, 181 HH (Hammersmith, Philips 3T) and 73
   IOP (GE 1.5T) members.
2. Range-fetches the first 8 KiB of each of the 316 Guys gzip members and
   inflates the NIfTI-1 header (`scripts/probe_headers.py`). All 316 have
   datatype 4, bitpix 16, dims 512×512×100 and vox_offset 352. **85 are
   excluded:**
   - 83 have a non-unit `scl_slope` (4.3 to 9.1). These are Philips-rescaled
     exports, exactly the earliest sessions 0696 to 0788, whose stored codes
     are on a different scale.
   - 6 have 0.48828 mm in-plane spacing (4 of them are also in the slope
     group, so this adds 2).

   That leaves 231 eligible volumes with exactly the same representation and
   geometry: slope 1, intercept 0, pixdim 0.46875/0.46875/0.8 mm, where dz
   differs only by float rounding (≤2e-6).
3. Takes 18 eligible members, evenly spaced by name (`round(i*230/17)`), from
   IXI002 to IXI662 (`scripts/select_members.py`).

The selected members total 266,483,107 compressed bytes. The decoded primary
output is 18 × 52,428,800 = 943,718,400 bytes (26,214,400 values per sample),
which is under the 1 GB cap. The sha256 column of `selection.tsv` was pinned
from the first acquisition (2026-12-22, recomputed from the local member files
and matching `acquisition.jsonl`). download, build and verify all reject a
member whose sha256 differs. This is on top of the tar ETag/length pin, the
tar-header name/size match, the gzip CRC32 + ISIZE check, and the exact NIfTI
payload length.

## Probe facts

One complete member (IXI002-Guys-0828) was decoded. Its values span 0 to 537
with no negative codes and 485 distinct values. Code 0 makes up 27.2% of
voxels and codes 0–7 make up 62.4%. H0 is 4.64 bits and the zlib-9 ratio is 3.64.
Every axial slice carries signal. The missing-value policy follows from this:
there is no sentinel, 0 is genuine background and is kept, and negative codes
are treated as fatal.

## Scripts

- `download.sh` does the following:
  - re-checks the license statement on the dataset page;
  - pins the tar Content-Length, ETag and `Accept-Ranges: bytes`;
  - for each member, range-fetches and validates the 512-byte tar header
    (checksum, name, size), then range-fetches the gzip member with manual
    resume (206 chunks appended to `.part`, `--speed-limit 1024
    --speed-time 120`, and `--max-filesize` so a server that ignores the
    range can never stream the 12 GB tar);
  - validates gzip magic, CRC32/ISIZE, single-member gzip, NIfTI-1 header,
    payload length and a non-negative, non-constant range;
  - writes `acquisition.jsonl` with each member's sha256.
- `build.sh` (`scripts/ixi_mra.py build`) gunzips each member, re-asserts the
  header, and writes `samples/<id>/ixi_guys_tof_mra_i16/<IXInnn>_guys_<session>_tof_mra.bin`
  and `index/<id>/samples.jsonl`.
- `verify.sh` (`scripts/ixi_mra.py verify`) uses a separate path: a streaming
  zlib inflate of each source. It then checks:
  - that the payload SHA-256 equals the sample's SHA-256;
  - geometry, min/max/zero count against the index, no negatives, and no
    constant volume or axial slice;
  - zero fraction ≤ 0.8 and no duplicate volumes;
  - manifest `sample_count` / `total_size_bytes`.

Logs go to `$DATA_DIR/logs/ixi_guys_philips15t_tof_mra_i16/`.

## Homogeneity and novelty

There is one series covering one quantity: TOF-MRA magnitude codes from one
scanner model and site, at identity scaling and one voxel lattice. Other sites
and rescaled exports are excluded rather than mixed in. The local corpus has
static T1w MRI (`openneuro_ds000030_t1w_mri_f32`), 4D BOLD fMRI
(`openneuro_ds000030_fmri_bold_i16`) and low-field k-space, but no
angiography. TOF-MRA has a different signal regime: a near-zero suppressed
background with sparse, very bright vessels.
