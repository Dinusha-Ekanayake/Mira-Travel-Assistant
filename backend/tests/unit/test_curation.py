"""Curation helpers that prepare shipped content for staff and answers."""

from __future__ import annotations

from app.content.curation import strip_front_matter_fields


def test_strip_front_matter_fields_drops_only_hidden_fields() -> None:
    raw = (
        '---\nid: "T01"\nteaser_price: "From USD 40"\ntitle: "Day tour"\n---\n'
        "teaser_price: in body\n"
    )
    expected = '---\nid: "T01"\ntitle: "Day tour"\n---\nteaser_price: in body\n'
    assert strip_front_matter_fields(raw) == expected


def test_pages_without_closed_front_matter_are_left_alone() -> None:
    assert strip_front_matter_fields("no front matter\n") == "no front matter\n"
    unterminated = '---\nteaser_price: "x"\n'
    assert strip_front_matter_fields(unterminated) == unterminated
