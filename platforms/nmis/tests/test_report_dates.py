"""Dates in the Word report stay left-to-right inside Arabic text."""

import io

from docx import Document
from noor_registry.report import _ltr_dates


def test_iso_dates_are_isolated_once():
    text = _ltr_dates("شهادة الزكاة بتنتهي 2027-02-10 قبل الإغلاق")
    assert "\u20662027-02-10\u2069" in text
    assert _ltr_dates(text) == text  # no double wrapping
    assert _ltr_dates("رقم 12345-67") == "رقم 12345-67"


def test_isolate_survives_in_docx():
    doc = Document()
    doc.add_paragraph(_ltr_dates("تاريخ المراجعة: 2027-01-01"))
    buf = io.BytesIO()
    doc.save(buf)
    assert "\u20662027-01-01\u2069" in Document(io.BytesIO(buf.getvalue())).paragraphs[0].text
