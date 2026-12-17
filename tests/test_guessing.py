"""Tests of checking typed titles and artist names."""

from __future__ import annotations

from music_quiz_plus.guessing import artist_variants, matches, title_variants


def test_titles_forgive_case_extras_and_typos() -> None:
    """A title counts without its extras, in any case and with a small typo."""
    accepted = title_variants("Take On Me (Remastered 2015)")
    assert matches("take on me", accepted)
    assert matches("Tak On Me", accepted)
    assert not matches("Take Me On Home", accepted)
    assert matches("bohemian rapsody", title_variants("Bohemian Rhapsody - Remastered 2011"))
    assert matches("uber den wolken", title_variants("Über den Wolken"))


def test_artists_count_alone_or_together() -> None:
    """Any one artist of a song counts, and filler words do not matter."""
    accepted = artist_variants("David Guetta feat. Sia")
    assert matches("Sia", accepted)
    assert matches("david guetta", accepted)
    assert matches("Cranberries", artist_variants("The Cranberries"))
    assert not matches("Sting", artist_variants("The Police"))
    assert not matches("", accepted)
