"""OCR of page images: the PP-OCRv5 detector and recognizer (ADR-0024, ADR-0036), Tesseract without their files."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from kdcheck.config import Settings

if TYPE_CHECKING:
    from kdcheck.ocr.ppocr import Detector, Recognizer


def page_reader(settings: Settings) -> Literal["ppocr", "tesseract"] | None:
    """What reads the page images of a run: PP-OCRv5 when the settings name it and its files are made, else Tesseract
    when it is installed with its languages; None when OCR is off or neither is there."""
    ocr = settings.models.ocr
    if not ocr.enabled:
        return None
    if ocr.engine == "ppocr" and ppocr_readers(settings) is not None:
        return "ppocr"
    from kdcheck.ocr import tesseract

    return "tesseract" if tesseract.available(ocr.languages) else None


def ppocr_readers(settings: Settings) -> tuple[Detector, Recognizer] | None:
    """The PP-OCRv5 detector and recognizer of the settings; None without numpy, onnxruntime or their files."""
    try:
        from kdcheck.ocr import ppocr
    except ImportError:  # numpy is missing: kdcheck without the ppocr extra
        return None
    ocr = settings.models.ocr
    detector, recognizer = ppocr.detector(ocr.detector), ppocr.recognizer(ocr.ppocr)
    return None if detector is None or recognizer is None else (detector, recognizer)
