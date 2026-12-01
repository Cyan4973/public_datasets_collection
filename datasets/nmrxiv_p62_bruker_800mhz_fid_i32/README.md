# nmrXiv P62 Bruker 800 MHz 1-D FIDs (1H zg30 and 13C zgzrse, int32)

Raw 1-D NMR free-induction decays from the nmrXiv project
[P62](https://nmrxiv.org/project/P62) (DOI 10.57992/nmrxiv.p62, CC BY 4.0).
The project is *Prenylated flavonoids from the roots of Tephrosia rhodesica*:
21 purified compounds (YAC_xx) measured in August and September 2015 on one
Bruker 800 MHz spectrometer (5 mm CPTXO cryoprobe, TopSpin 3.2.b.71).

Each sample is one experiment's `fid` file. TopSpin 3.2 writes these as native
signed 32-bit integers (`DTYPA=0`, `BYTORDA=0`, little-endian), with
interleaved real and imaginary parts. The recipe copies the first `TD` values
unchanged; the file holds exactly `4*TD` bytes. This keeps the digital-filter
group-delay head (`GRPDLY=76`). No phasing, apodization, Fourier transform or
receiver-gain scaling is applied.

## Series

| series | nucleus / pulse program | TD (values) | NS | samples | bytes |
|---|---|---|---|---|---|
| `bruker800_1h_zg30_fid_i32` | 1H at 800.07 MHz, zg30 | 65,536 | 32 | 18 | 4,718,592 |
| `bruker800_13c_zgzrse_fid_i32` | 13C at 201.18 MHz, zgzrse (1H waltz65 decoupling) | 102,400 | 2048 (15), 16384 (3) | 18 | 7,372,800 |

Totals: 36 samples, 3,022,848 int32 values, 12,091,392 bytes.

The two nuclei are never pooled. They differ in spectral width (16.0 kHz vs
50 kHz), decimation (1248 vs 400), FID length, and signal structure: a few
strong proton resonances, versus 1H-decoupled carbon lines with a much weaker
signal-to-noise ratio.

## Selection

The archive has 57 1-D experiments, each with a `fid`, its `acqus`, and no
`ser`/`acqu2s`. The rule reads every `acqus` and keeps:

- `SOLVENT=<CDCl3>` and (`NUC1`, `PULPROG`) equal to (`<1H>`, `<zg30>`) or
  (`<13C>`, `<zgzrse>`);
- the following acquisition invariants. A selected experiment that violates
  any of them fails the run: `DTYPA=0`, `BYTORDA=0`, `PARMODE=0`,
  `INSTRUM=<spect>`, `DSPFVS=21`, `DIGMOD=3`, `AQ_mod=3`, `GRPDLY=76`,
  TopSpin 3.2.b.71, plus per-series TD, DECIM, SW_h and BF1 (1H also NS=32).

The rule excludes:

- 15 `pulsecal.2` 1H pulse-calibration FIDs (TD 4096, NS 1);
- the 1H and 13C FIDs of the 3 compounds measured in CD3CN (YAC_2M, YAC_3N,
  YAC_3P). They come from the same spectrometer and settings, but the solvent
  and its resonances differ. We take the homogeneous CDCl3 subset; including
  them would add 3+3 samples;
- all 2-D experiments (`ser` files). They are not considered at all; probed
  2-D values stay around ±5,000 and would be hollow at 32 bits.

The 36 selected `fid` members have distinct CRC32s and distinct payload
SHA-256s, and each compound contributes exactly one FID per series. Compounds 1
and 5 exist only inside `*_NMReDATA_MNova_OrigFIDs` folders. No experiment is
duplicated between those folders and the plain folders, and build and verify
both enforce this. The folder for compound 2 is named `Compound_2_YAC_1F`,
but its acqus history path says `YAC_4F`. Samples are named after the archive
folder: `C02_YAC_1F__11`.

## How it works

- `download.sh` checks the P62 record in the public nmrXiv API listing:
  license `CC-BY-4.0`, public/published, DOI, and archive `download_url`. It
  never fetches the 1.38 GB ZIP. It range-reads the EOCD and the
  656,375-byte central directory (SHA-256 pinned), then the 57 1-D `acqus`
  members (plan SHA-256 pinned). It selects from the parsed parameters, pins
  the selected list's SHA-256, and range-fetches the 36 selected `fid`
  members. Every member is inflated with raw DEFLATE and checked against the
  central-directory CRC32 and size and its data descriptor. Every range
  response must carry the pinned ETag. About 8.6 MB are transferred and about
  14 MB are stored.
- `build.sh` runs the parser self-test: synthetic stdlib ZIPs (seekable and
  streamed, stored and deflated), corruption detection, the acqus rule, and
  sample naming. It then re-derives the selection from the local `acqus` files
  and requires it to equal the download-time list. It decodes each fid as
  `<i4` and requires its min/max to equal the `acqus` `YMIN_a`/`YMAX_a`. It
  writes `samples/<id>/<series>/<name>.i32` and `index/<id>/samples.jsonl`.
  Each index row records value statistics, SHA-256, the source member and
  CRC32, and acquisition metadata (NS, DS, RG, SW_h, BF1, DECIM, GRPDLY, DE,
  acquisition date).
- `verify.sh` enumerates the 1-D candidate experiments (a `fid` plus `acqus`,
  no `ser`/`acqu2s`; 57) from the downloaded central directory with its own
  minimal record walker, checks every local `acqus` and selected `fid` against
  the central-directory CRC32 and size, and applies its own JCAMP reader,
  selection rule, and naming. It does not import the build code or the ZIP
  helper. It
  re-decodes every source fid with `struct` and byte-compares it with the
  sample. It also checks the CRC32, SHA-256, min/max against the index and
  `YMIN_a`/`YMAX_a`, distinct count, and the fraction of values beyond int16
  (must be at least 5%). It requires the exact acqus tally (18/18/6 CD3CN/15
  pulsecal) and the per-series manifest totals.

## Notes

- Native width: these are TopSpin's stored int32 receiver words, and the upper
  bytes are used. Per-sample peaks from `acqus` YMAX_a/YMIN_a are 6.6e6 to
  1.1e7 (1H) and 4.7e5 to 4.6e6 (13C). In the three probed FIDs, 30% (1H) and
  36% and 79% (13C) of values lie beyond the int16 range; verify reports the
  realized fractions.
- Receiver gain varies per 1H sample (RG 14.25 to 137.22), while 13C uses
  RG 121.54 throughout. The 13C scan count is 2048 for 15 samples and 16384 for
  compounds 1, 6 and 18, which were re-acquired as experiment 30 or 20. These
  are normal per-experiment acquisition choices within one regime. They are
  recorded in the index as metadata, not applied.
- Nearest local families: `nmrxiv_p90_bruker_1h_fid_f64` holds the same
  quantity (Bruker FIDs) at 64 bits, from TopSpin 4.0.5 DTYPA=2 float64 on a
  600 MHz instrument in DMSO-d6. `nmrxiv_p156_bruker_2d_processed_2rr_i32` is
  int32 but holds processed frequency-domain 2-D spectra, not time-domain
  data. This recipe is different project content in a known modality, at the
  native int32 encoding of older TopSpin.
- Scope is the whole qualifying population of the project; it is small
  (about 12 MB).
