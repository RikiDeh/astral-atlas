from __future__ import annotations

import numpy as np
import pytest

from tracker.cv.masking import MaskError, donut_mask


def test_donut_mask_keeps_only_annulus() -> None:
    mask = donut_mask((200, 200), 26, 86)
    assert mask.shape == (200, 200)
    assert mask.dtype == np.uint8
    assert set(np.unique(mask)) == {0, 255}
    assert mask[100, 100] == 0  # centre (character arrow) excluded
    assert mask[100, 100 + 50] == 255  # inside the annulus
    assert mask[100, 100 + 95] == 0  # outside the ring excluded
    assert mask[2, 2] == 0


def test_donut_mask_custom_center() -> None:
    mask = donut_mask((100, 100), 5, 20, center=(20, 30))
    assert mask[30, 20] == 0
    assert mask[30, 32] == 255
    assert mask[30, 52] == 0


def test_donut_mask_validation() -> None:
    with pytest.raises(MaskError):
        donut_mask((0, 10), 1, 5)
    with pytest.raises(MaskError):
        donut_mask((10, 10), 5, 5)
    with pytest.raises(MaskError):
        donut_mask((10, 10), -1, 5)
    with pytest.raises(MaskError):
        donut_mask((10,), 1, 5)
