import datetime
import importlib
from collections import namedtuple
from pathlib import Path

import polyline
import pytest


@pytest.fixture
def modules(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parent / "run_page"))
    return {
        "generator": importlib.import_module("generator"),
        "db": importlib.import_module("generator.db"),
        "polyline_processor": importlib.import_module("polyline_processor"),
        "location_privacy": importlib.import_module("location_privacy"),
    }


def _route(points=20, step=0.002):
    return polyline.encode([(37.5 + i * step, 127.0) for i in range(points)])


def _run_activity(summary_polyline, location_country=None, with_location_attr=True):
    fields = [
        "id",
        "name",
        "distance",
        "moving_time",
        "elapsed_time",
        "type",
        "subtype",
        "start_date",
        "start_date_local",
        "average_heartrate",
        "average_speed",
        "elevation_gain",
        "map",
    ]
    values = [
        1,
        "Morning Run",
        5000.0,
        datetime.timedelta(minutes=30),
        datetime.timedelta(minutes=31),
        "Run",
        "Run",
        "2026-01-01 00:00:00",
        "2026-01-01 09:00:00",
        150.0,
        3.0,
        10.0,
        namedtuple("map", "summary_polyline")(summary_polyline),
    ]
    if with_location_attr:
        fields.append("location_country")
        values.append(location_country)
    return namedtuple("run_activity", fields)(*values)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, ""),
        ("", ""),
        ("None", ""),
        (
            "Sample-ro 70-gil, Sample-eup, Sample-gun, Sample City, 12345, South Korea",
            "Sample City, South Korea",
        ),
        (
            (
                "Sample Park, 170, Sample-ro, Sample-eup, Sample-gun, Sample City, "
                "12345, Korea / Republic of Korea"
            ),
            "Korea, Republic of Korea",
        ),
        ("123 Main Street", ""),
        (
            "예시로 70길, 예시읍, 예시군, 예시광역시, 12345, 대한민국",
            "예시광역시, 대한민국",
        ),
        ("서울특별시", "서울특별시"),
        ("Outdoor location", "Outdoor location"),
        ("{'country': '中国', 'province': '河南省', 'city': '郑州市'}", "河南省, 中国"),
    ],
)
def test_sanitize_location_country(modules, raw, expected):
    assert modules["location_privacy"].sanitize_location_country(raw) == expected


def test_sanitize_never_keeps_street_or_postal_code(modules):
    sanitize = modules["location_privacy"].sanitize_location_country
    raw = "Sample-ro 70-gil, Sample-eup, Sample-gun, Sample City, 12345, South Korea"
    result = sanitize(raw)
    for leaky in ("Sample-ro", "70-gil", "Sample-eup", "Sample-gun", "12345"):
        assert leaky not in result


def test_filter_out_hides_short_track_entirely(modules, monkeypatch):
    pp = modules["polyline_processor"]
    monkeypatch.setattr(pp, "IGNORE_START_END_RANGE", 0.5)
    short = polyline.encode([(37.5 + i * 0.001, 127.0) for i in range(5)])
    assert pp.filter_out(short) is None


def test_save_trims_polyline_and_drops_detailed_address(modules, monkeypatch, tmp_path):
    db = modules["db"]
    monkeypatch.setattr(db, "IGNORE_START_END_RANGE", 0.5)
    monkeypatch.setattr(modules["polyline_processor"], "IGNORE_START_END_RANGE", 0.5)

    raw_polyline = _route()
    session = db.init_db(tmp_path / "activities.db")
    try:
        db.update_or_create_activity(
            session,
            _run_activity(
                raw_polyline,
                "Sample-ro 70-gil, Sample-eup, Sample-gun, Sample City, 12345, South Korea",
            ),
        )
        session.commit()
        saved = session.get(db.Activity, 1)
        assert saved.summary_polyline != raw_polyline
        assert saved.summary_polyline == modules["polyline_processor"].filter_out(
            raw_polyline
        )
        assert saved.polyline_trimmed is True
        assert saved.location_country == "Sample City, South Korea"
    finally:
        session.close()
        session.bind.dispose()


def test_save_does_not_geocode_start_point(modules, monkeypatch, tmp_path):
    db = modules["db"]
    monkeypatch.setattr(db, "IGNORE_START_END_RANGE", 0.0)
    session = db.init_db(tmp_path / "activities.db")
    try:
        db.update_or_create_activity(
            session, _run_activity(_route(), with_location_attr=False)
        )
        session.commit()
        saved = session.get(db.Activity, 1)
        assert saved.location_country == ""
    finally:
        session.close()
        session.bind.dispose()


def test_load_always_trims_even_when_ignore_before_saving(
    modules, monkeypatch, tmp_path
):
    generator = modules["generator"]
    monkeypatch.setattr(generator, "IGNORE_BEFORE_SAVING", True)
    monkeypatch.setattr(generator, "IGNORE_START_END_RANGE", 0.5)
    monkeypatch.setattr(modules["polyline_processor"], "IGNORE_START_END_RANGE", 0.5)

    raw_polyline = _route()
    trimmed_polyline = modules["polyline_processor"].filter_out(raw_polyline)

    app = generator.Generator(tmp_path / "activities.db")
    try:
        for run_id, storage, flagged in (
            (1, raw_polyline, None),  # legacy row stored before the fix
            (2, trimmed_polyline, True),  # already trimmed at save time
            (3, raw_polyline, None),
        ):
            date = f"2026-01-0{run_id} 09:00:00"
            app.session.add(
                generator.Activity(
                    run_id=run_id,
                    distance=5000.0,
                    type="Run",
                    subtype="Run",
                    start_date=date,
                    start_date_local=date,
                    location_country="Sample-ro 70-gil, Sample-eup, Sample City, 12345, South Korea",
                    summary_polyline=storage,
                    polyline_trimmed=flagged,
                )
            )
        app.session.commit()

        result = app.load()
        by_id = {item["run_id"]: item for item in result}
        # Untrimmed rows are always trimmed on export, whatever IGNORE_BEFORE_SAVING says.
        assert by_id[1]["summary_polyline"] == trimmed_polyline
        # A row trimmed at save time is not trimmed a second time.
        assert by_id[2]["summary_polyline"] == trimmed_polyline
        # Detailed addresses never reach the exported JSON either.
        assert by_id[1]["location_country"] == "Sample City, South Korea"
    finally:
        app.session.close()
        app.session.bind.dispose()
