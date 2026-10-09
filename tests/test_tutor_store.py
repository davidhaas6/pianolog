from __future__ import annotations

import json
import sqlite3

import pytest

from src.tutor.store import (
    close_drill,
    create_drill,
    export_store,
    init_store,
    open_drills,
    record_brief,
    record_observation,
    record_run,
    resolve_db_path,
    validate_coaching_store,
)


def make_store(tmp_path):
    db_path = tmp_path / "coaching" / "coaching.sqlite3"
    init_store(db_path)
    return db_path


def test_init_store_is_idempotent(tmp_path):
    db_path = make_store(tmp_path)
    first = export_store(db_path, tmp_path / "first.json").copy()
    first_bytes = (tmp_path / "first.json").read_bytes()

    init_store(db_path)
    second_bytes = export_store(db_path, tmp_path / "second.json").copy()
    second_actual = (tmp_path / "second.json").read_bytes()

    assert first == second_bytes
    assert first_bytes == second_actual


def test_round_trip_run_brief_drill_observation(tmp_path):
    db_path = make_store(tmp_path)
    run_id = record_run(
        db_path,
        mode="daily-brief",
        model="test-model",
        source_rebuild_id="rebuild-1",
        source_analysis_run="analysis-1",
        input_json={"scope": "trailing"},
        output_path="/tmp/brief.md",
    )
    brief_id = record_brief(
        db_path,
        tutor_run_id=run_id,
        practice_date="2026-10-09",
        body_md="# Focus\n\nSlow scales.",
        source_rebuild_id="rebuild-1",
    )
    drill_id = create_drill(
        db_path,
        label="Slow C major scale",
        success_condition="steadiness >= 0.7 for 3 attempts",
        target_metric="steadiness_score",
        target_value=0.7,
        attempt_fingerprint="fp-A",
        source_rebuild_id="rebuild-1",
    )
    observation_id = record_observation(
        db_path,
        drill_id=drill_id,
        session_id="session-1",
        phrase_attempt_id="attempt-1",
        attempt_fingerprint="fp-A",
        estimated_bpm=90.0,
        steadiness=0.65,
        hesitation_count=1,
        confidence=0.8,
        met_success=0,
        source_rebuild_id="rebuild-2",
    )

    assert run_id and brief_id and drill_id and observation_id

    conn = sqlite3.connect(db_path)
    try:
        validate_coaching_store(conn)
        assert conn.execute("SELECT COUNT(*) FROM tutor_runs").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM briefs").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM drills").fetchone()[0] == 1
        assert (
            conn.execute("SELECT COUNT(*) FROM drill_observations").fetchone()[0] == 1
        )
    finally:
        conn.close()


def test_brief_rerun_supersedes_without_duplicate(tmp_path):
    db_path = make_store(tmp_path)
    first_run = record_run(db_path, mode="daily-brief")
    record_brief(
        db_path,
        tutor_run_id=first_run,
        practice_date="2026-10-09",
        body_md="first body",
    )

    second_run = record_run(db_path, mode="daily-brief")
    second_brief = record_brief(
        db_path,
        tutor_run_id=second_run,
        practice_date="2026-10-09",
        body_md="second body",
    )

    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute(
            "SELECT id, tutor_run_id, body_md FROM briefs WHERE practice_date = ?",
            ("2026-10-09",),
        ).fetchall()
    finally:
        conn.close()
    assert len(rows) == 1
    assert rows[0][0] == second_brief
    assert rows[0][1] == second_run
    assert rows[0][2] == "second body"


def test_validate_fails_on_missing_table(tmp_path):
    db_path = make_store(tmp_path)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("DROP TABLE drills")
        conn.commit()
        with pytest.raises(ValueError, match="missing required tables"):
            validate_coaching_store(conn)
    finally:
        conn.close()


def test_validate_fails_on_missing_meta(tmp_path):
    db_path = make_store(tmp_path)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("DELETE FROM coaching_meta")
        conn.commit()
        with pytest.raises(ValueError, match="coaching_meta"):
            validate_coaching_store(conn)
    finally:
        conn.close()


def test_validate_fails_on_bad_met_success(tmp_path):
    db_path = make_store(tmp_path)
    drill_id = create_drill(
        db_path,
        label="drill",
        success_condition="condition",
        target_metric="steadiness_score",
    )
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            """
            INSERT INTO drill_observations (
                id, drill_id, observed_at_utc, data_tier, source, met_success
            ) VALUES ('obs-bad', ?, '2026-10-09T00:00:00+00:00',
                      'experimental', 'analyzer', 2)
            """,
            (drill_id,),
        )
        conn.commit()
        with pytest.raises(ValueError, match="met_success"):
            validate_coaching_store(conn)
    finally:
        conn.close()


def test_validate_fails_on_orphaned_observation(tmp_path):
    db_path = make_store(tmp_path)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute(
            """
            INSERT INTO drill_observations (
                id, drill_id, observed_at_utc, data_tier, source, met_success
            ) VALUES ('obs-orphan', 'missing-drill', '2026-10-09T00:00:00+00:00',
                      'experimental', 'analyzer', 0)
            """
        )
        conn.commit()
        with pytest.raises(ValueError):
            validate_coaching_store(conn)
    finally:
        conn.close()


def test_failed_write_leaves_store_unchanged(tmp_path):
    db_path = make_store(tmp_path)
    run_id = record_run(db_path, mode="interactive", run_id="fixed-run")
    record_brief(
        db_path,
        tutor_run_id=run_id,
        practice_date="2026-10-09",
        body_md="body",
    )
    before = export_store(db_path)

    # A duplicate primary key fails inside the write transaction.
    with pytest.raises(sqlite3.IntegrityError):
        record_run(db_path, mode="interactive", run_id="fixed-run")

    # An analyzer metric cannot be stored as a fact; validation rejects pre-insert.
    with pytest.raises(ValueError):
        create_drill(
            db_path,
            label="bad",
            success_condition="condition",
            target_metric="steadiness_score",
            target_tier="fact",
        )

    after = export_store(db_path)
    assert before == after


def test_trust_tier_rules(tmp_path):
    db_path = make_store(tmp_path)
    drill_id = create_drill(
        db_path,
        label="drill",
        success_condition="condition",
        target_metric="steadiness_score",
    )

    with pytest.raises(ValueError):
        record_observation(db_path, drill_id=drill_id, source="analyzer", data_tier="fact")
    with pytest.raises(ValueError):
        record_observation(db_path, drill_id=drill_id, steadiness=0.5)
    with pytest.raises(ValueError):
        record_observation(db_path, drill_id=drill_id, met_success=5)

    # A user-reported fact is allowed without analyzer confidence.
    observation_id = record_observation(
        db_path,
        drill_id=drill_id,
        source="user",
        data_tier="fact",
        met_success=1,
        notes="played it cleanly",
    )
    assert observation_id


def test_close_drill_and_open_drills(tmp_path):
    db_path = make_store(tmp_path)
    keep_id = create_drill(
        db_path,
        label="keep",
        success_condition="condition",
        target_metric="steadiness_score",
    )
    done_id = create_drill(
        db_path,
        label="done",
        success_condition="condition",
        target_metric="steadiness_score",
    )

    assert {row["id"] for row in open_drills(db_path)} == {keep_id, done_id}
    updated = close_drill(db_path, drill_id=done_id, status="met", notes="achieved")
    assert updated is not None
    assert updated["status"] == "met"
    assert {row["id"] for row in open_drills(db_path)} == {keep_id}
    assert close_drill(db_path, drill_id="missing", status="abandoned") is None


def test_export_is_deterministic(tmp_path):
    db_path = make_store(tmp_path)
    run_id = record_run(
        db_path, mode="daily-brief", input_json={"b": 2, "a": 1}
    )
    record_brief(
        db_path,
        tutor_run_id=run_id,
        practice_date="2026-10-09",
        body_md="body",
    )
    first = tmp_path / "one.json"
    second = tmp_path / "two.json"
    export_store(db_path, first)
    export_store(db_path, second)
    assert first.read_bytes() == second.read_bytes()
    payload = json.loads(first.read_text())
    assert list(payload["tables"]) == sorted(payload["tables"])
    assert set(payload["tables"]) == {
        "coaching_meta",
        "tutor_runs",
        "briefs",
        "drills",
        "drill_observations",
    }


def test_resolve_db_path_prefers_argument_then_env(tmp_path, monkeypatch):
    explicit = tmp_path / "explicit.sqlite3"
    assert resolve_db_path(explicit) == explicit

    env_path = tmp_path / "env.sqlite3"
    monkeypatch.setenv("MIDI_SINK_COACHING_DB", str(env_path))
    assert resolve_db_path(None) == env_path
