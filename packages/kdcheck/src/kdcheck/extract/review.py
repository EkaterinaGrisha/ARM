"""Status of the extracted values (contract 1.2) and of the parameters (1.12): which ones the technologist should check
against the document.

``review`` in ``configs/ingest.yaml`` sets the rule: a value read by one of its methods, or with a lower confidence,
gets ``low_confidence``; in a run the model did not read, the methods of ``without_model`` too. A value without a
value is ``missing``. ``conflict`` comes only from an extractor that compared two sources; this module keeps a status
set before it.

A parameter is ``ok`` or ``low_confidence`` by the source and confidence of the item or line it was parsed from, as
in a run without the model whatever the run: the model reads no line of the drawing field, and an item it read has no
second reading. Measured on arm-1 with the model, the threshold alone left 40 parameters unmarked and 7 of them wrong.
"""

from __future__ import annotations

from collections.abc import Iterator

from pydantic import BaseModel

from kdcheck.config import Review
from kdcheck.schemas import Extracted, ExtractedStatus, PartRecord, SourceRef


def _doubtful(source: SourceRef | None, confidence: float | None, review: Review, model: bool) -> bool:
    methods = review.methods if model else (*review.methods, *review.without_model)
    method = source.method if source else None
    return method in methods or (confidence is not None and confidence < review.min_confidence)


def status(ex: Extracted, review: Review, *, model: bool = False) -> ExtractedStatus:
    if ex.value in (None, ""):
        return "missing"
    confidence = ex.confidence if ex.confidence is not None else (ex.source.confidence if ex.source else None)
    return "low_confidence" if _doubtful(ex.source, confidence, review, model) else "ok"


def values(model: BaseModel) -> Iterator[Extracted]:
    """Every extracted value inside ``model``, at any depth."""
    for name in type(model).model_fields:
        field = getattr(model, name)
        for item in field if isinstance(field, list) else [field]:
            if isinstance(item, Extracted):
                yield item
            elif isinstance(item, BaseModel):
                yield from values(item)


def mark(model: BaseModel, review: Review, *, read_by_model: bool = False) -> None:
    """Give every value inside ``model`` that has no status yet its status by ``review``, and so every parameter."""
    for ex in values(model):
        if ex.status is None:
            ex.status = status(ex, review, model=read_by_model)
    if isinstance(model, PartRecord):
        for p in model.parameters:
            p.status = "low_confidence" if _doubtful(p.source, p.confidence, review, False) else "ok"
