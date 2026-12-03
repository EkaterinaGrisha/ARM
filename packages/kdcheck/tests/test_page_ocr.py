"""Lines of a page image found by the PP-OCRv5 detector and read by the recognizer (ADR-0036): the cores of the map,
the map read in squares, the line placed on the page, text turned a quarter, and the real models on the demo kit."""

import json
from pathlib import Path

import numpy as np
import pytest
from kdcheck.config import load_settings
from kdcheck.ingest.document import load_document
from kdcheck.ocr import page, ppocr
from PIL import Image, ImageDraw

SETTINGS = load_settings(use_ocr=True)
RULES = SETTINGS.models.ocr.detector
KIT = Path(__file__).resolve().parents[3] / "samples" / "demo_kit"
TRUTH = json.loads((KIT.parent / "demo_kit_truth.json").read_text(encoding="utf-8"))["documents"]
SCANS = sorted(p for p, t in TRUTH.items() if t.get("origin") == "scan" and t.get("requirements"))


def test_pixels_joined_by_their_sides_are_one_core():
    mask = np.zeros((10, 12), dtype=bool)
    mask[1:3, 1:4] = True  # a block
    mask[1:6, 8] = True  # the left arm of a U
    mask[1:6, 10] = True  # its right arm, joined to the left only by the bottom row
    mask[5, 8:11] = True
    mask[8, 0] = True  # a pixel apart from the rest
    values = mask.astype(np.float32) / 2
    found = sorted(page.components(mask, values))
    assert found == [((0, 8, 1, 9), 1, 0.5), ((1, 1, 4, 3), 6, 3.0), ((8, 1, 11, 6), 11, 5.5)]


def test_a_core_less_probable_than_box_threshold_is_no_line():
    prob = np.zeros((20, 40), dtype=np.float32)
    prob[2:6, 2:30] = 0.9
    prob[10:14, 2:30] = RULES.threshold + 0.05  # above the threshold, but no line
    assert page.text_cores(prob, RULES) == [(2, 2, 30, 6)]


class Darkness:
    """A detector that sees text wherever the image is dark, and notes the size of each image it is given."""

    def __init__(self) -> None:
        self.sizes: list[tuple[int, int]] = []

    def run(self, output_names, input_feed):
        x = input_feed["x"]
        self.sizes.append(x.shape[2:])
        return [(x[:, :1] < 0).astype(np.float32)]


def test_a_page_larger_than_a_square_is_read_in_squares_and_joined_without_seams():
    rng = np.random.default_rng(1)
    grey = (rng.random((300, 500)) > 0.5).astype(np.uint8) * 255
    session = Darkness()
    detector = ppocr.Detector(session, "fake", "1")
    small = RULES.model_copy(update={"tile": 128, "overlap": 32})
    whole = RULES.model_copy(update={"tile": 1024})
    assert np.array_equal(page.probabilities(detector, grey, small), page.probabilities(detector, grey, whole))
    assert all(h % page.SIDE == 0 and w % page.SIDE == 0 and h <= 128 and w <= 128 for h, w in session.sizes[:-1])


class Spelling:
    """A recognizer that reads «7» along a line wider than tall, and is unsure of anything narrower."""

    def run(self, output_names, input_feed):
        width = input_feed["x"].shape[3]
        n = max(2, width // 8)
        sure = 0.98 if width > input_feed["x"].shape[2] else 0.4
        probs = np.full((n, 3), (1 - sure) / 2, dtype=np.float32)
        probs[:, 0] = sure
        probs[n // 2] = ((1 - sure) / 2, sure, (1 - sure) / 2)
        return [probs[None]]


def _read(image: Image.Image, scale: float, origin: tuple[float, float]):
    detector = ppocr.Detector(Darkness(), "fake-det", "1")
    recognizer = ppocr.Recognizer(Spelling(), ("", "7", "."), "fake-rec", "1")
    return page.read(image, scale, origin, RULES.pixels_per_mm, SETTINGS, detector, recognizer)


def test_a_line_is_placed_on_the_page_by_its_ink():
    image = Image.new("L", (400, 200), 255)
    ImageDraw.Draw(image).rectangle((100, 50, 299, 69), fill=0)
    (line,) = _read(image, 0.5, (10.0, 20.0))
    assert line.text == "7" and not line.vertical and line.engine == ("fake-rec", "1")
    assert line.bbox == pytest.approx((60.0, 45.0, 160.0, 55.0), abs=1)


def test_a_line_turned_a_quarter_is_read_turned():
    image = Image.new("L", (200, 400), 255)
    ImageDraw.Draw(image).rectangle((50, 100, 69, 299), fill=0)
    (line,) = _read(image, 1.0, (0.0, 0.0))
    assert line.vertical and line.text == "7"
    assert line.bbox == pytest.approx((50.0, 100.0, 70.0, 300.0), abs=1)


def test_only_a_core_taller_than_wide_is_read_turned():
    """The reader here is surer of a line wider than tall: a tall core is read turned, a square one as it is."""
    image = Image.new("L", (200, 200), 255)
    ImageDraw.Draw(image).rectangle((90, 80, 99, 109), fill=0)
    assert [ln.vertical for ln in _read(image, 1.0, (0.0, 0.0))] == [True]
    square = Image.new("L", (200, 200), 255)
    ImageDraw.Draw(square).rectangle((90, 80, 109, 99), fill=0)
    assert [ln.vertical for ln in _read(square, 1.0, (0.0, 0.0))] == [False]


@pytest.mark.parametrize("path", SCANS)
def test_the_models_read_the_technical_requirements_of_a_scan(ppocr_models, path):
    """Without Tesseract: the longest word of each item of the truth is found on the page."""
    doc = load_document(KIT / path, KIT, SETTINGS)
    text = " ".join(ln.text for ln in doc.pages[0].lines)
    for item in TRUTH[path]["requirements"]:
        assert max(item.split(), key=len)[:5] in text, item
