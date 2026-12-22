# Biograph mMR FDG fPET listmode coincidence event words uint32 development

## Outcome

Accepted `openneuro_mmr_fdg_fpet_listmode_event_word_u32`. The source is the raw PET listmode of OpenNeuro ds003397, "Monash DaCRA fPET-fMRI".

This is the first PET listmode or coincidence-event family in the corpus, locally or downstream. The closest material already accepted:

- Other detector event-address streams at uint32: `isis_sans2d_neutron_event_pixel_id_u32` and `empiar_13527_falcon4i_eer_electron_event_index_u32`.
- Reconstructed PET volumes: `tcia_lung_pet_ct_dx_u16`.

Each value is one detected annihilation coincidence, stored exactly as the scanner wrote it.

## Source and rights

- Source: OpenNeuro public S3 bucket, `ds003397/sourcedata/sub-XX/pet/sub-XX_run-001_listmode.{bf,dcm,json}`. Access is anonymous HTTPS.
- Dataset: Jamadar et al. 2021, doi:10.18112/openneuro.ds003397.v1.2.3.
- Licence: CC0. `dataset_description.json` declares `"License": "CC0"`. Its MD5 `0517e5f5eb3eddb562b1d99d70704645` is pinned and checked by both download and build.
- Pinning: the 15 `.bf` objects (11.8-25.3 GB each, 257.8 GB in total) are pinned by size and multipart ETag in `scripts/pins.tsv`. Headers are pinned by size and MD5.

## Shape and conversion

Each natural record is one 91-minute listmode acquisition. The scope covers all 15 participants, in 3 radiotracer administration groups of 5: bolus (B), infusion (I) and bolus plus infusion (BI).

Whole files are far over the cap, so each sample is the same fixed, word-aligned window, bytes [4,294,967,296, 4,311,744,512), of one acquisition. It is fetched with a Range GET carrying `If-Match` on the pinned ETag. The window lies 15-50 min into the scan and spans 3.2-6.2 s.

Validation of the embedded PETLINK Interfile header in each `listmode.dcm`:

- Biograph_mMR, PET_LISTMODE, FDG or Fluorodeoxyglucose, F-18.
- CoincidenceList, 32-bit words, 1 ms tags.
- Span 1, 344 x 252, segment table summing to 4084, no TOF.
- `%total listmode word counts` x 4 equals the pinned size.

Conversion: event words (bit 31 = 0) are kept byte-identical and in arrival order. Tag words are dropped: about 0.1% of the window (ms, deadtime/singles, gantry), counted per class in the index. Inside each kept word:

- bit 30 is the prompt (1) or delayed (0) flag;
- bits 0-29 are the bin address `plane*86688 + view*344 + radial`, below 354,033,792.

Exclusions: ds003382 (same lab) was left out. Its files are 1.4-4.2 GB, too short for the common window, and it runs at a 2-10x lower count rate with prompt fractions of 0.84-0.89.

## Accepted output

- Primary samples: 15, one per acquisition (sub-01 to sub-15)
- Primary values: 62,834,709 uint32
- Primary bytes: 251,338,836
- Minimum sample: 4,187,312 values
- Median sample: 4,188,877 values
- Maximum sample: 4,190,575 values
- Prompt fraction: 0.7036-0.7564
- Bin address range: [177, 354,033,701]
- Download kept: 253,126,569 bytes (15 x 16 MiB windows plus headers)
- Aggregate SHA-256 over the samples in index order: `12f9d34af22100f90aabed5f1db84854524e18e773a1dd5104103a079b90a41e`
- Strict v2: OK. Nearest fdist 0.1866 (`nd:cms__collection17._0.Photon_pfRelIso03_all`), best_bf 1.0923 (`zl.field_lz`), Transformer gap -4.03%. No redundant series, sibling clones, fill warnings or interleave warnings.

Known limits:

- The stream is close to random draws. The low three bytes carry 8.00 bits of entropy each and the top byte about 5.25 bits; xz gives 0.985 of the original size. The structure lies in the prompt and delayed top-byte bands and in the sinogram geometry marginals.
- 15 samples from one site, which is the whole homogeneous population.

## Judge checks

- `gate.py`: passed with no warnings.
- `verify.sh`: I ran it myself and it passed for 15/15 samples. Its independent re-derivation matched the bytes, and it confirmed coverage of 344/344 radial bins, 252 views and 4084/4084 planes. Degeneracy checks: about 99% distinct values, most frequent value 4-5 times, non-decreasing step fraction 0.500.
- `build.sh`: reads only the local `downloads/<id>/{meta,windows}`. The build log shows the selftest passed.
- Provenance: 4 KB live range probes of the S3 `.bf` for sub-03 and sub-11 (at 4 GiB + 8 MiB + 12340) were byte-identical to the stored windows.
- Interfile headers: I read the sub-01 and sub-12 headers. sub-12 uses the older 'key :=value' syntax and spells the tracer 'Fluorodeoxyglucose'. For sub-01, 4,894,734,190 words x 4 equals the pinned 19,578,936,760 bytes.
- Licence: re-fetched live. The MD5 matched the pin and the file says CC0.
- Sample bytes, checked with `array`/`struct` on 6 samples:
  - bit 31 is never set;
  - the top byte splits into two bands (0x00-0x15 and 0x40-0x55);
  - the radial profile peaks at the centre (about 6x the edges);
  - the view marginal is flat to within ±15%;
  - consecutive words behave as iid draws (a genuine Poisson event stream; nothing is sorted, concatenated or widened).
- Novelty: novelty.py found no URL or term match for listmode, PETLINK, ds003397 or DaCRA. --type and --instrument returned no matches.
