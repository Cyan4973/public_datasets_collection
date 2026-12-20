"""Pinned encoder regime of the iNaturalist original.jpg pipeline kept by this recipe."""
import hashlib

# DQT table 0 (luma) and 1 (chroma), 8-bit precision, zigzag order as stored.
# These are the libjpeg Annex K standard tables scaled to quality 95.
PINNED_LUMA_DQT = bytes.fromhex(
    "0201010101010201010102020202020403020202020504040304060506060605"
    "060606070908060709070606080b08090a0a0a0a0a06080b0c0b0a0c090a0a0a"
)
PINNED_CHROMA_DQT = bytes.fromhex(
    "020202020202050303050a0706070a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a"
    "0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a0a"
)
assert hashlib.sha256(PINNED_LUMA_DQT).hexdigest() == "870a4652eb15c586524d1f9d7a579391addac31cb8757406d82297760f884285"
assert hashlib.sha256(PINNED_CHROMA_DQT).hexdigest() == "303c94c7848063296e0351679e8ed0de45eeab5da39d2f4535af555534da577f"

SAMPLING = [(2, 2), (1, 1), (1, 1)]
QUANT_SELECTORS = [0, 1, 1]
DIMS = {(1536, 2048), (2048, 1536)}
Y_VALUES_PER_PHOTO = (1536 // 8) * (2048 // 8) * 64  # 3,145,728


def check_regime(info, jpegcoef):
    """Raise jpegcoef.JpegError unless headers match the pinned regime."""
    jpegcoef.check_baseline(info)
    sof = info["sof"]
    if (sof["width"], sof["height"]) not in DIMS:
        raise jpegcoef.JpegError(f"dimensions {sof['width']}x{sof['height']}")
    if [(c["h"], c["v"]) for c in sof["components"]] != SAMPLING:
        raise jpegcoef.JpegError("sampling is not Y 2x2, Cb 1x1, Cr 1x1")
    if [c["tq"] for c in sof["components"]] != QUANT_SELECTORS:
        raise jpegcoef.JpegError("unexpected quantization table selectors")
    if info["dqt"].get(0) != (0, PINNED_LUMA_DQT):
        raise jpegcoef.JpegError("luma DQT differs from pinned q95 table")
    if info["dqt"].get(1) != (0, PINNED_CHROMA_DQT):
        raise jpegcoef.JpegError("chroma DQT differs from pinned q95 table")
