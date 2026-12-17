# N-MNIST ATIS saccade TD-event X-address uint8 development

## Outcome

Accepted `hf_nmnist_atis_saccade_event_x_address_u8`. Each sample is the
column (X) address of every change-detection (TD) event in one N-MNIST
recording, kept in time order. N-MNIST was recorded by an ATIS asynchronous
vision sensor on a pan-tilt unit, making three micro-saccades in front of
MNIST test digits shown on an LCD monitor.

This is the corpus's first ATIS/N-MNIST source. Event-camera pixel addresses
already exist at 16 bits (`tumvie_prophesee_gen4_events_xy_u16`, Prophesee
Gen4 HD), so the novelty is a new source in a known modality, not a new
modality. At 8 bits the closest families by bytes are other per-event
attribute streams. The nearest is FUSE TTAG PHA, which this recipe does not
clone (Strict v2 fdist 0.247).

## Source and rights

- Source: Hugging Face mirror `Blackrose900/N-MNIST`, pinned revision
  `e3258ce36600068ff896b6df5a177d20d38d5163`. It mirrors the authors' Mendeley
  Data record doi:10.17632/468j46mzdv.1, whose downloads sit behind a
  Cloudflare challenge.
- Inventory: 10,000 `Test/<digit>/<NNNNN>.bin` files, 210,180,335 bytes. Each
  file's size and LFS sha256 are pinned in `files.tsv`
  (sha256 `060d84c0…6070`), which `discover.sh` re-derives from the HF tree
  API.
- License: CC BY-SA 4.0.
  - The authors' `LICENSE.txt` ships with the data (238 B, sha256
    `18ff0ec6…453b4c`): "This dataset is shared under the Creative Commons
    Attribution-ShareAlike 4.0 license".
  - The authors' page garrickorchard.com/datasets/n-mnist says the same.
  - The HF card front matter says `cc-by-4.0`; the recipe follows the stricter
    shipped BY-SA text, and `download.sh` re-checks that wording on every run.
- Citation: Orchard, Jayawant, Cohen, Thakor, Front. Neurosci. 9:437 (2015).

## Shape and conversion

Each source file is a flat array of 5-byte big-endian 40-bit events:
X[39:32], Y[31:24], polarity[23], timestamp_us[22:0]. The recipe emits
`x = data[0::5]` unchanged as raw uint8, one sample per recording (the natural
record), in file order. File order is emission order: timestamps are
non-decreasing in all 10,000 files.

Y is the symmetric sibling address axis of the same saccade motion and is not
emitted, keeping one representative per sibling group. Polarity (1 bit) and
timestamps (23-bit) are different quantities and are excluded.

A file is fatal in download, build and verify if:
- its length is not a positive multiple of 5,
- an address is above 34, or
- its size or sha256 differs from the pin.

## Accepted output

- Primary samples: 10,000 (the complete Test split; per-digit
  980/1135/1032/1010/982/892/958/1028/974/1009)
- Primary values = bytes: 42,036,067
- Minimum / median / maximum sample: 742 / 4,251 / 7,869 values (5 natural
  recordings under 1,000)
- Value range: 0..33, all 34 symbols used; per-sample distinct 28-34
- Timestamp decreases: 0
- Aggregate sample SHA-256 (index order):
  `2148403162848cc832a692b0426ee685d2af8725c2c81b20c2cdb33593d17d34`
- Strict v2: OK
  - best_bf 1.795, top op `zl.fse`, gap -0.02%
  - nearest `tr_ood:fuse_1a_ttag_raw_pha_u8`: fdist 0.247, d_bf 0.045,
    c_top3 0.059
  - no redundant, sibling-clone, fill or interleave flags

## Judge checks

- `gate.py staging/hf_nmnist_atis_saccade_event_x_address_u8`: PASS, no
  warnings.
- `verify.sh` re-run by the judge:
  - selftest: 200 synthetic round-trips and 6 rejections.
  - Independent 40-bit-word decoder, byte-compared all 10,000 samples.
  - Result: `verify_ok … x=[0,33] ts_decreases=0`.
- `build.sh` reads only pinned local files. No network calls or credentials in
  build, verify or the Python helpers.
- Raw events decoded with stdlib from files of digits 0, 3, 6 and 9:
  - x and y in 0..33, polarity about 49% ON, about 300 ms per recording.
  - Event rate over 100 files shows three saccade bursts.
  - Mean x drifts 14.4→16→19.3 and back to about 15.3, matching the published
    two-diagonal plus one-horizontal saccade triangle. The mirror bytes are
    authentic sensor output.
- Global X histogram: bell-shaped around columns 16-18 (peak about 7.5%,
  edges about 0.1%). No duplicate sample hashes.
- Entropy:
  - H0 is 4.354 bits; H(x_t|x_t-1) is 4.325 bits.
  - The stream is near-memoryless, as expected for asynchronous events from
    many edge pixels interleaving in time.
  - This is consistent with the FSE-dominated optimum and with the accepted
    near-i.i.d. per-event attribute families (`nasa_heasarc_nicer_detector_u8`,
    `mast_fuse_fuv_ttag_raw_pha_u8`).
- License: read the shipped LICENSE.txt and ReadMe.txt, and fetched the
  authors' web page; all state CC BY-SA 4.0. 21 accepted manifests already use
  CC-BY-SA-4.0.
- Novelty:
  - `novelty.py --terms` found no prior N-MNIST/ATIS/Blackrose900/468j46mzdv
    source locally or downstream.
  - `novelty.py --url` crashed on an unrelated corpus URL that fails IPv6
    parsing (a tooling bug), so the hosts were grepped by hand in datasets/,
    staging/ and the registry: no match.
  - `--type event_camera_addresses` lists only the 16-bit TUM-VIE family.
- Scope: Test split only (42 MB primary). Train would need about 60k per-file
  GETs, about 9 h at the observed 5,623 s per 10k files, beyond the driver's
  time limit. It would add only more homogeneous material of the same kind.
