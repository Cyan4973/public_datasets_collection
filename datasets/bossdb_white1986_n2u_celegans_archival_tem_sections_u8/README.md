# White et al. 1986 C. elegans N2U serial-section TEM, whole sections, uint8

This recipe collects whole digitized serial sections of the adult *C. elegans*
hermaphrodite specimen **N2U**. N2U is one of the archival MRC LMB transmission
electron micrograph series behind White, Southgate, Thomson & Brenner (1986),
"The structure of the nervous system of the nematode *Caenorhabditis
elegans*", known as the "Mind of a Worm" connectome. BossDB hosts the
digitized and aligned series as the Neuroglancer precomputed layer
`white1986/n2u/em`. Each sample is the full micrograph area of one section:
native uint8 grey levels, x fastest then y, cut out of BossDB's zero-filled
alignment canvas.

Wording: these are *digitized archival TEM micrographs of ~50 nm sections*.
Neither the DataCite record nor the layer metadata documents the digitization
path (print or negative, scanner). The layer's x/y resolution of 1 nm is a
placeholder, not a physical pixel size, so the recipe claims neither.

## Source and version

- Layer: `precomputed://https://bossdb-open-data.s3.amazonaws.com/white1986/n2u/em`
  (project https://bossdb.org/project/white1986, DOI 10.60533/boss-1986-745j).
- `info` is 1,135 B and SHA-256 pinned. It declares uint8, one channel, type
  image. Scale 0 `1_1_50` has encoding raw, size [12830, 8346, 303],
  2048x2048x1 chunks and voxel_offset 0. `2_2_50` and `4_4_50` are BossDB
  `downsample_with_averaging` derivatives (layer `provenance`, 2023-05-10) and
  are not used.
- Listing (`discover.sh`, ListObjectsV2, 2026-12-25): the `1_1_50` prefix has
  10,570 single-part keys over z 1..302. Every z has the complete 7x5 chunk
  grid (x0 = 0..12288 with the last chunk 542 px wide; y0 = 0..8192 with the
  last chunk 154 px tall). Nothing is stored for z = 0. Stored totals are
  33-49 MB per section for z 1..181. For z 182..302 they are about 6.5 MB:
  only a small fragment near the canvas centre is present there. That tail is
  excluded.
- Selection: 14 sections evenly spaced over the populated range,
  z = 1 + round(i*180/13), which gives z = 1, 15, 29, 43, 56, 70, 84, 98, 112,
  126, 139, 153, 167, 181. That is 490 chunk objects and 627,669,068 stored
  bytes, each pinned by stored size and MD5 (= ETag) in `scripts/chunks.tsv`.
- Why 14: each cropped section is about 59-65 Mpx (estimated from 4_4_50
  bounding boxes of 16 probe sections). 16 sections would come to about
  0.99 GB, too close to the 1 GB primary cap. 14 gives about 0.86 GB
  (realized: 881,156,544 bytes, 58.8-66.0 Mpx per section).

### Transfer encoding

The chunk objects are stored gzip-compressed, with no `Content-Encoding`
header. An intercepting proxy decodes them transparently unless gzip is
advertised, and range GETs return 0 bytes through it.
`scripts/fetch_chunk.sh` (the bossdb_kuan2020 pattern) works as follows:

- It sends `Accept-Encoding: gzip` and runs curl without `--compressed`.
- It makes full-object GETs, resumes with `-C -` and aborts only on stalls
  (`--speed-limit 1024 --speed-time 120`, no `--max-time`).
- The stored size and MD5 must match the pins.
- If a decoded payload still arrives (exactly w*h bytes for the key range, no
  gzip magic), it is kept as `<key>.raw` with a warning.

`download.sh` runs 4 fetches in parallel (`JOBS`). Then it decodes every chunk
once (`n2u_sections.py validate`) and checks that it is exactly w*h bytes. The
decoded SHA-256 of each chunk goes to `downloads/<id>/chunk_decoded_sha256.tsv`.
In the author-phase probe, all 35 chunks of section z = 91 and two edge chunks
of z = 1 matched their ETags.

## License

The DataCite record for DOI 10.60533/boss-1986-745j
(https://api.datacite.org/dois/10.60533/boss-1986-745j) has:

- title "Electron microscopy data sets of adult C. elegans hermaphrodite
  'specimen N2U' used for Mind of the Worm connectome (White et al., 1986)"
- publisher The Royal Society
- creators White, Southgate, Thomson, Brenner
- url https://bossdb.org/project/white1986
- rightsList "Creative Commons Attribution 4.0 International",
  `rightsIdentifier` cc-by-4.0

`download.sh` re-fetches the record and fails if the DOI, the project URL or
the cc-by-4.0 identifier change. The bucket mixes licences by project. Only
this project's DOI record is relied on.

Cite White et al., Phil. Trans. R. Soc. Lond. B 314, 1-340 (1986),
doi:10.1098/rstb.1986.0056, and BossDB.

## Decode

`scripts/n2u_sections.py` uses only the standard library.

1. Neuroglancer `raw` encoding is Fortran-order (x, y, z=1, c=1). A chunk with
   key `x0-x1_y0-y1_z-(z+1)` holds w*h bytes, with w = x1-x0 and h = y1-y0.
   The byte index is `x + w*y`. Key geometry is validated: aligned to 2048,
   clipped at 12830/8346, depth 1.
2. Every chunk row y is copied to canvas offset `(y0+y)*12830 + x0` in a
   zero-initialized 12830x8346 canvas.
3. Crop to the micrograph. BossDB's alignment canvas is exact 0. In the probed
   section z = 91, 45.3% of the canvas is 0, and grey levels 1..20 never occur
   (the micrograph's minimum is 21). Every image row inside the micrograph is
   one contiguous non-zero run. Each section is therefore cut to the tight
   half-open bounding box of its non-zero pixels, recorded in the index as
   `canvas_bbox_xxyy` and `shape` [h, w]. For z = 91 the box is
   x 3433..11873, y 1126..8093 (8440 x 6967). Inside the box, 0.43% of pixels
   remain 0. These are the rotated-edge corners of the aligned micrograph and
   are kept as stored. Shapes differ slightly between sections because the
   alignment shifts the micrograph within the canvas.

   Realized over the 14 built sections, the zero fraction inside the box is
   0.0% to 11.4% (median about 2.4%; z 56 11.4%, z 84 8.6%, z 153 7.4%).
   Sections whose micrograph is more rotated or notched within the canvas
   leave larger zero wedges inside their bounding box. Grey levels 1..20 stay
   at or below 0.002% of pixels in every section, so the zeros are alignment
   fill, not dark tissue. They are kept rather than masked: the crop is a
   rectangle, and the stored values are not modified.
4. `selftest`, run by `build.sh`, uses a synthetic 13x9 canvas with 4x4
   chunks, so it includes 1-px edge chunks, and a slanted non-zero region. It
   checks assembly, the bounding box, the crop and kept corner zeros. It
   checks that a C-order reading would differ, that bad keys and incomplete
   grids are rejected, that `.gz`/`.raw` size and magic are checked, and that
   build and verify compute the same bounding box. During authoring, a harness
   also ran `validate`/`build`/`verify` end to end on the real 35 chunks of
   z = 91, with the selection patched to [91]. A one-byte tamper of the
   sample, and of a `.raw` fallback chunk, were both detected.

## Degeneracy rule (build and verify)

A section is fatal if:

- any one value fills at least 80% of it
- it has fewer than 64 distinct values
- its central 1024x1024 region is flat (one value at 50% or more, or fewer
  than 64 distinct values)
- total output exceeds 1,000,000,000 bytes

There is no silent dropping. `filtered/<id>/build_stats.json` records per
section: bbox, canvas zero fraction, zero fraction in the box, min/max,
distinct values, top value and fraction, H0, mean, and the fraction of grey
level 125 relative to its neighbours.

Probe statistics for z = 91 after the crop:

- min 0 (corners), max 250, 231 distinct values
- top value 236 at 3.8% (bright resin/background)
- H0 7.36 bits
- zlib-6 ratio 1.22

## Grey level 125

Grey level 125 is over-represented. In z = 91 it is 0.85% of pixels, which is
1.99x the mean of levels 123/124/126/127. This is a small quantization or
alignment-interpolation artefact of the upstream digitization, not a fill: it
is far below the 80% fill rule. The build logs it per section and keeps it as
stored.

## Verify

`verify.sh` re-checks:

- the info SHA-256, all chunk MD5s and the decoded-chunk SHA-256 table (which
  also covers any `.raw` fallback)
- every section, re-derived independently: `zlib` with gzip wbits, a
  memoryview copy, and a regex-based bounding box, compared byte for byte
- that no non-zero pixel lies outside the box
- 65 pixels per chunk against the Fortran-order formula
- index fields, shape, SHA-256, min/max, that sections are distinct, and the
  degeneracy rule
- the manifest's `sample_count` and `total_size_bytes`

## Scope and caveats

- 14 sections out of the 181 populated ones, about 13 sections (~0.65 um)
  apart. Neighbouring sections are strongly correlated, so wide spacing is
  used.
- The download is 0.63 GB stored (627,723,871 bytes incl. info and DataCite
  JSON; no `.raw` fallbacks) for 881,156,544 bytes kept in 14 samples.
- Novelty: the card's `novelty.py` run found no match for white1986 / N2U /
  *elegans* / transmission EM in local recipes, registry, ledger or
  downstream. The same host is used by `bossdb_kuan2020` (XNH tomography u8)
  and the two MICrONS label recipes. The nearest 8-bit EM-like families are
  `empiar_13192_sbfsem_vessel_slices_u8` (SBF-SEM backscatter) and
  `nist_mds2_4282_memory_chip_sem_etd_se_images_u8` (SEM secondary electrons).
- Strict v2 (`tools/autocollect/zlsim.py gate`, build phase): verdict OK, not
  redundant. Nearest family by features is
  `bia_sbiad4278_remoscope_whole_blood_brightfield_u8` (fdist 0.162,
  d_bf 0.19, c_top3 0.33). The nearest by compression,
  `noaa_rstn_sagamore_hill_srs_spectra_u8` (d_bf 0.010) and
  `met_open_access_paintings_u8` (d_bf 0.004), are feature-distant (fdist 0.22
  and 0.23). best_bf 1.71 (top op `zl.sparse_num`), production gap -5.6%. No
  EM recipe (empiar_13192, nist_mds2_4282, kuan2020) is among the 10 nearest
  families.
