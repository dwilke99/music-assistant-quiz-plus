"""Lyrics tasks, their points, the audio effects and the cover and one-hit prompts."""

from __future__ import annotations

import json
import random

from music_quiz_plus.ai_questions import (
    SongFacts,
    choice_question,
    parse_cover,
    parse_one_hit,
)
from music_quiz_plus.effects import EFFECTS, clip_filters
from music_quiz_plus.lyrics import lyric_points, parse_lrc, pick_task

LRC = """[ti:Test]
[00:05.00]
[00:10.50]Erste Zeile hier
[00:40.00]Zweite Zeile kommt jetzt
[01:00.25][02:30.00]Und dann singen alle mit
[01:20.00]Noch eine Zeile zum Schluss
"""


def test_parse_lrc_keeps_timed_text_lines_in_order() -> None:
    lines = parse_lrc(LRC)
    assert [(line.time, line.text) for line in lines][:2] == [
        (10.5, "Erste Zeile hier"),
        (40.0, "Zweite Zeile kommt jetzt"),
    ]
    assert lines[-1].time == 150.0  # a line with two time stamps comes twice


def test_pick_task_stops_before_a_line_in_the_middle() -> None:
    task = pick_task(parse_lrc(LRC), 200, random.Random(3))
    assert task is not None
    assert 30 <= task.cut_at <= 170
    assert task.cut_at - task.clip_start >= 6
    assert len(task.answer.split()) >= 3
    assert pick_task(parse_lrc("[00:10.00]zu kurz"), 200) is None


def test_lyric_points_forgive_case_accents_and_typos() -> None:
    assert lyric_points("und dann SINGEN alle mit!", "Und dann singen alle mit") == 10
    assert lyric_points("und dann sinegn alle mit", "Und dann singen alle mit") == 10
    assert lyric_points("über", "Uber") == 10
    assert lyric_points("und dann", "Und dann singen alle mit") == 3
    assert lyric_points("", "Und dann") == 0


def test_clip_filters_cut_then_apply_the_effect() -> None:
    assert clip_filters(12.5, EFFECTS["reverse"]) == ["atrim=duration=12.50", "areverse"]
    assert clip_filters(None) == []


def test_parse_cover_takes_only_sure_covers_of_other_artists() -> None:
    songs = [SongFacts("Hallelujah", "Jeff Buckley"), SongFacts("Song", "Band")]
    response = json.dumps(
        {
            "covers": [
                {
                    "n": 0,
                    "original_artist": "Leonard Cohen",
                    "original_year": 1984,
                    "confidence": 0.95,
                },
                {"n": 1, "original_artist": "Band", "confidence": 0.99},
                {"n": 7, "original_artist": "X", "confidence": 0.99},
            ]
        }
    )
    covers = parse_cover(response, songs)
    assert list(covers) == [0]
    assert covers[0].original_artist == "Leonard Cohen" and covers[0].original_year == 1984


def test_parse_one_hit_and_choice_question() -> None:
    assert parse_one_hit('```json\n{"one_hit_wonders": [2, 0, 9, "x"]}\n```', 3) == [0, 2]
    question = choice_question("Wer?", "A", ["A", "B", "b", "C", "D", "E"], rng=random.Random(1))
    assert question is not None
    assert len(question.options) == 4 and question.options[question.correct_index] == "A"
    assert len({o.casefold() for o in question.options}) == 4
    assert choice_question("Wer?", "A", ["a"]) is None
