# nmrXiv P62 Bruker 800 MHz 1-D FIDs (1H zg30, 13C zgzrse) int32 development

## Outcome

Accepted `nmrxiv_p62_bruker_800mhz_fid_i32`: raw 1-D NMR free-induction decays (receiver time-domain samples, interleaved real/imaginary). They come from nmrXiv project P62 and are stored as TopSpin 3.2's native little-endian int32 (`DTYPA=0`, `BYTORDA=0`).

How it differs from the two nearest accepted families:
- `nmrxiv_p90_bruker_1h_fid_f64` holds the same quantity (Bruker FIDs), but as TopSpin 4.0.5 float64 (`DTYPA=2`) from a different project archive, a 600 MHz instrument and DMSO-d6.
- `nmrxiv_p156_bruker_2d_processed_2rr_i32` is int32, but it holds processed 2-D frequency-domain spectra, not time-domain data.

This recipe is new content in a known modality: the first time-domain NMR family at 32 bits, with a 13C series that no family covers. It is not a new modality.

## Source and rights

- Source: nmrXiv project NMRXIV:P62, *Prenylated flavonoids from the roots of Tephrosia rhodesica* (owner N. Rayya), released 2024-03-05, DOI 10.57992/nmrxiv.p62
- Archive: `https://s3.uni-jena.de/nmrxiv/production/archive/89403374-ac3d-4977-83a2-7f8224d52635/prenylated-flavonoids-from-the-roots-of-tephroisa-rhodesica.zip`
- Archive bytes: 1,379,385,309; ETag `df165460d2904bd747f827ddb82382f5`; Last-Modified 2025-09-11T04:08:48Z
- Central directory: 5,207 entries, 656,375 B at offset 1,378,728,912, SHA-256 `24a88f0cf445ab50ffdac0b8c9272eeef2f01067bc0cb9e0fae0043788dac947`
- Pinned list SHA-256s: acqus plan `be050c7d…fbb674`; selected-fid list `3f38ea84…b830e`
- License: CC BY 4.0. The nmrXiv public API project record declares `license.spdx_id = CC-BY-4.0` (legalcode URL), `is_public = true` and `is_published = true`, and gives the pinned archive as `download_url`. `download.sh` re-checks all of these on every run.

The archive is never fetched whole. The recipe range-reads the EOCD and the central directory, then the `acqus` of all 57 1-D experiments, then the 36 selected `fid` members, each by its exact local-record range. Every range response must carry the pinned ETag. About 8.6 MB are transferred and 14.8 MB are stored locally.

## Shape and conversion

One natural record is one Bruker 1-D experiment's `fid` file, and one record is one sample.

Each member is inflated with raw DEFLATE and checked against:
- the central-directory CRC32 and size;
- its data descriptor.

The first TD int32 values are then copied unchanged. The file is exactly 4·TD bytes. The digital-filter group-delay head (`GRPDLY=76`) is kept. There is no phasing, apodization, FFT or receiver-gain scaling. Decoded min/max must equal the acqus `YMIN_a`/`YMAX_a`.

Selection is read from the parsed `acqus` files:
- `SOLVENT=<CDCl3>` and (NUC1, PULPROG) ∈ {(1H, zg30), (13C, zgzrse)};
- fatal invariants: `DTYPA=0`, `BYTORDA=0`, `PARMODE=0`, `INSTRUM=spect`, `DSPFVS=21`, `DIGMOD=3`, `AQ_mod=3`, `GRPDLY=76`, TopSpin 3.2.b.71, plus per-series TD, DECIM, SW_h and BF1 (1H also NS=32).

Excluded by the rule:
- 15 `pulsecal.2` calibration FIDs (TD 4096);
- the 1H and 13C pair of the 3 compounds measured in CD3CN (same settings, different solvent);
- all 2-D `ser` experiments, which are never considered.

## Accepted output

| series | nucleus / pulse program | TD (values) | NS | samples | bytes |
|---|---|---|---|---|---|
| `bruker800_1h_zg30_fid_i32` | 1H 800.07 MHz, zg30 | 65,536 | 32 | 18 | 4,718,592 |
| `bruker800_13c_zgzrse_fid_i32` | 13C 201.18 MHz, zgzrse | 102,400 | 2048 (15), 16384 (3) | 18 | 7,372,800 |

- Primary samples: 36 (compounds 1–16, 18 and 21 in each series)
- Primary values: 3,022,848
- Primary bytes: 12,091,392
- Minimum / median / maximum sample: 65,536 / 83,968 / 102,400 values
- 1H: min −11,072,920, max 10,521,965; 17–40% of values beyond int16 per sample; RG 14.25–137.22
- 13C: min −4,550,659, max 4,492,824; 17–81% of values beyond int16 per sample; RG 121.54 throughout
- Distinct values per sample: 33,324–94,351
- Every sample SHA-256 and every source CRC32 is distinct.

Known characteristics:
- The family is small. It is the whole qualifying population of the project.
- Three 13C samples have NS=16384, which raises their amplitude about 4–8×.
- The 13C FIDs share a CDCl3 solvent component.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/nmrxiv_p62_bruker_800mhz_fid_i32` passed with no warnings (values 3,022,848; bytes 12,091,392; 36 samples; median 83,968).
- **Verify:** I ran `bash staging/.../verify.sh` myself: exit 0 and `verify ok`.
  - The central-directory walk finds 5,207 members and 57 1-D candidates.
  - Tally: 18 13C zgzrse / 18 1H zg30 / 15 pulsecal.2 / 6 CD3CN.
  - Per-series totals match the manifest.
- **Independence:** `verify_fid.py` imports neither the build module nor the ZIP helper. It has its own CD walker, JCAMP reader, selection rule and naming, and byte-compares every sample with the struct-decoded source. `build.sh` reads only `.data/downloads`; grep found no network calls in build or verify.
- **Rights:**
  - My own probe of nmrXiv API page 2 confirmed that P62 is public and published under CC-BY-4.0, with the matching DOI and download_url.
  - A HEAD request on the archive confirmed the pinned size and ETag.
  - No credentials appear in any script, and there is no personal data in the output.
- **Spot decode:** for YAC_1B/20 (13C, NS 16384) and Compound_2_YAC_1F/11 (1H), I decoded the local source `fid` independently. Both are byte-identical to their samples, and their min/max equal YMAX_a/YMIN_a.
- **Byte inspection of all 36 samples (stdlib struct):**
  - The peak complex point is 76–77 in every 1H sample and the 13C samples sampled, which matches GRPDLY.
  - The block-max envelope decays monotonically into a noise tail.
  - GCD is 1, the even fraction is 0.50, all 256 low-byte values occur, there are at most 29 zeros, and no fill.
  - Byte-lane entropies are 1H 8.0/7.5/2.5/1.0 and 13C 8.0/7.9/2.4/1.0 bits. This is sign-extended ~25-bit data in native int32: not hollow and not widened.
- **Near-duplicates:**
  - The highest 1H pairwise correlation (complex points 200–10,200) is 0.62.
  - Some 13C pairs correlate at up to 0.995 because of the shared CDCl3 solvent component. A normalized-mean projection shows that component carries 1–84% of 13C sample energy (median ~0.55), with per-sample residuals well above the tail-noise estimate. These are genuine distinct acquisitions, not duplicates.
- **Novelty:**
  - `novelty.py --url` matches only the nmrxiv prefix (P90 at f64, P156 2rr).
  - The terms P62, tephrosia, rhodesica and zgzrse have no hits.
  - `--type nmr_free_induction_decay` finds only P90 at 64 bits, and downstream holds only the P90 mirror.
  - Label: `new_content_same_modality`.
- **Breadth:** zlsim OK. The 1H series is nearest to P156 NOESY 2rr (0.057) and the 13C series to P156 COSY 2rr (0.070).
- **Volume:**
  - 12.1 MB and 36 natural records is the full qualifying 1-D population of P62. The remaining 1-D fids are calibration and CD3CN runs, and the 2-D ser files would be hollow at ±5e3.
  - The extraction is lean: 8.6 MB transferred from a 1.38 GB archive.
  - The size is within accepted precedent: several accepted recipes are 7–20 MB.
