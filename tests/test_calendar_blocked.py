"""Blocked words: calendar events whose title contains one never reach calendar.json."""

from hub.jobs.calendar_service import CalendarService, blocked_words


def _event(i, title, hour=9):
    return {"id": str(i), "summary": title,
            "start": {"dateTime": f"2026-12-0{i}T{hour:02d}:00:00-08:00"},
            "end": {"dateTime": f"2026-12-0{i}T{hour + 1:02d}:00:00-08:00"}}


def _service(words):
    svc = CalendarService.__new__(CalendarService)          # no Google auth
    svc.config = {"modules": {"calendar": {"event_processing": {"exclude_events_containing": words}}}}
    svc.color_map = {}
    svc.blocked = {}
    return svc


def test_blocked_word_matches_anywhere_in_any_case():
    assert blocked_words("Company HACKATHON kickoff", ["hackathon"]) == ["hackathon"]
    assert blocked_words("Hackathon", ["Yoga", "hack", " Hackathon "]) == ["hack", " Hackathon "]
    assert blocked_words("Dentist", ["hackathon"]) == []
    assert blocked_words(None, ["hackathon"]) == []


def test_blank_words_block_nothing():
    assert blocked_words("Dentist", ["", "   ", None, 7]) == []
    assert blocked_words("Dentist", None) == []


def test_blocked_events_are_dropped_and_counted():
    svc = _service(["hackathon", "Yoga"])
    out = svc._process_events([_event(1, "Dentist"), _event(2, "Spring Hackathon"), _event(3, "hackathon retro"),
                               _event(4, "Morning yoga"), _event(5, "Lunch")])
    assert [e["summary"] for e in out] == ["Dentist", "Lunch"]
    assert svc.blocked == {"hackathon": 2, "Yoga": 1}
    assert svc.hidden == 3


def test_overlapping_words_each_get_the_count_and_unused_words_show_zero():
    svc = _service(["hack", "hackathon", "standup", ""])
    out = svc._process_events([_event(1, "Hackathon"), _event(2, "Hackathon demo"), _event(3, "Lunch")])
    assert len(out) == 1
    assert svc.blocked == {"hack": 2, "hackathon": 2, "standup": 0}
    assert svc.hidden == 2


def test_counts_start_again_on_every_fetch():
    svc = _service(["hackathon"])
    svc._process_events([_event(1, "Hackathon")])
    svc._process_events([_event(1, "Dentist")])
    assert svc.blocked == {"hackathon": 0} and svc.hidden == 0


def test_untitled_events_survive_an_empty_entry():
    svc = _service([""])
    out = svc._process_events([{"id": "1", "start": {"date": "2026-12-01"}, "end": {"date": "2026-12-02"}}])
    assert len(out) == 1
