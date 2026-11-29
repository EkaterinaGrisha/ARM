"""Pages of one file split into documents by the title block of each page (ADR-0035).

A CAD system may export an assembly drawing with its specification as one PDF: the drawing on the first page under
form 1, the specification on the next pages under form 2 and 2a. GOST 2.104 gives the first sheet of every document a
title block of form 1 or 2 and its later sheets form 2a, so a page of form 1 or 2 starts a document and a page of
form 2a or without a title block goes on the one before. A page of form 1 or 2 under the designation of the document
before goes on it too: a later sheet drawn on the form of a first one.
"""

from __future__ import annotations

from dataclasses import replace

from kdcheck.config import Forms
from kdcheck.extract import title_block
from kdcheck.ingest.document import LoadedDocument, Page, document_id
from kdcheck.normalize.designations import Designations


def documents_in_file(doc: LoadedDocument, forms: Forms, eskd: Designations) -> list[LoadedDocument]:
    """The documents of the file of ``doc``, the first one being ``doc`` itself with its first pages."""
    if len(doc.pages) < 2:
        return [doc]
    starts, current = [0], _designation(doc, doc.pages[0], forms, eskd)
    for i, page in enumerate(doc.pages[1:], start=1):
        geom = title_block.locate(page, forms) if page.lines else None
        if geom is None:
            continue
        designation = _designation(doc, page, forms, eskd, geom)
        if designation is not None and designation == current:
            continue
        starts.append(i)
        current = designation
    if len(starts) == 1:
        return [doc]
    found = []
    for start, end in zip(starts, [*starts[1:], len(doc.pages)], strict=True):
        pages = doc.pages[start:end]
        numbers = {p.number for p in pages}
        update: dict[str, object] = {"pages": [p for p in doc.info.pages if p.number in numbers]}
        if start:
            first = pages[0].number
            update |= {"id": document_id(f"{doc.info.path}#page={first}"), "first_page": first, "notes": []}
        found.append(replace(doc, info=doc.info.model_copy(update=update, deep=True), pages=pages))
    return found


def _designation(
    doc: LoadedDocument, page: Page, forms: Forms, eskd: Designations, geom: title_block.Geometry | None = None
) -> str | None:
    geom = geom or (title_block.locate(page, forms) if page.lines else None)
    if geom is None:
        return None
    read = title_block.parse(doc, page, geom, forms, eskd).designation
    return str(read.value) if read is not None and read.value else None
