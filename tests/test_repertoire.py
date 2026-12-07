import asyncio
import sqlite3
from datetime import datetime
from dataclasses import replace

import mido
import pytest
from datasette.app import Datasette

from src.repertoire import nightly
from src.repertoire.scoring import NY, Settings, spans


def test_overlapping_excerpts_pause_conflict_and_month_boundary():
    midnight = datetime(2026, 7, 1, tzinfo=NY).timestamp()
    def excerpt(stream, work, bounds):
        onsets = [midnight + t for t in (-5, 0, 5, 11, 13)]
        candidates = [(stream + str(i), str(i), work, midnight+a, midnight+b, score)
                      for i, (a, b, score) in enumerate(bounds)]
        return stream, onsets, candidates

    a = excerpt("a", "song", [(-5, 13, .5), (-4, 13, .5), (0, 3, .5)])
    b = excerpt("b", "song", [(-5, 4, .5), (-5, 4, .5), (-5, 13, .49)])
    c = excerpt("c", "other", [(2, 4, .8), (2, 4, .8)])
    rows = list(spans([a, b, c], Settings()))
    assert {r[0] for r in rows} == {"song"}
    assert sum(end-start for _, start, end, *_ in rows) == 10
    assert sum(r[2]-r[1] for r in rows if r[4] == 3) == 2
    assert sum(r[2]-r[1] for r in rows if r[3] == "2026-06-30") == 5


def test_publication_and_invalidation(tmp_path, monkeypatch):
    src = tmp_path / "practice.sqlite3"
    out = tmp_path / "repertoire.sqlite3"
    refs = tmp_path / "references"
    refs.mkdir()
    with sqlite3.connect(src) as source:
        source.executescript("""
            CREATE TABLE sessions(id TEXT, started_at REAL, ended_at REAL);
            CREATE TABLE notes(id INTEGER PRIMARY KEY,session_id TEXT,note INTEGER,started_at REAL);
            CREATE TABLE rebuild_status(rebuild_id TEXT,session_gap_sec REAL);
            CREATE TABLE daily_practice(day TEXT);
            INSERT INTO rebuild_status VALUES('first',30);
            INSERT INTO sessions VALUES('playing',100,110),('empty',20,20);
        """)
        pitches = [60, 63, 67, 65, 62, 60, 64, 68, 63, 60]
        source.executemany("INSERT INTO notes(session_id,note,started_at) VALUES('playing',?,?)",
                           [(p, 100+i) for i, p in enumerate(pitches)])
        midi = mido.MidiFile(type=0)
        track = midi.add_track("p001 Fixture")
        for pitch in pitches:
            track.append(mido.Message("note_on", note=pitch, channel=2))
            track.append(mido.Message("note_off", note=pitch, channel=2, time=480))
        reference = refs / "P001FIX.mid"
        midi.save(reference)

    def publish(rules=Settings()):
        nightly.run(src, refs, out, rules)

    publish()
    with sqlite3.connect(out) as reader, sqlite3.connect(src) as source:
        def counts():
            return reader.execute("""SELECT changed_sessions, skipped_sessions FROM repertoire_runs
                                     WHERE outcome='published' ORDER BY id DESC LIMIT 1""").fetchone()

        assert counts() == (2, 0)
        assert reader.execute("SELECT display_title,recognized_seconds FROM monthly_top_song").fetchone() == ("Fixture", 9)
        ds = Datasette([str(src), str(out)])

        async def endpoints():
            top = await ds.client.get("/repertoire/monthly_top_song.json")
            daily = await ds.client.get("/practice/daily_practice.json")
            assert top.status_code == daily.status_code == 200
            assert top.json()["rows"][0][top.json()["columns"].index("recognized_seconds")] == 9

        source.execute("UPDATE rebuild_status SET rebuild_id='next'")
        source.commit()
        publish()
        assert counts() == (0, 2)
        with monkeypatch.context() as patch:
            def interrupt(*args, **kwargs):
                asyncio.run(endpoints())
                with pytest.raises(BlockingIOError):
                    publish()
                raise KeyboardInterrupt
            patch.setattr(nightly.matching, "match_corpus", interrupt)
            source.execute("UPDATE notes SET note=61 WHERE id=1")
            source.commit()
            with pytest.raises(KeyboardInterrupt):
                publish()
        asyncio.run(endpoints())
        original_publish = nightly.publish
        def reject_publish(db, *args):
            db.execute("""CREATE TEMP TRIGGER reject_insert BEFORE INSERT ON main.matched_sessions
                          BEGIN SELECT RAISE(ABORT, 'injected publication failure'); END""")
            original_publish(db, *args)
        with monkeypatch.context() as patch:
            patch.setattr(nightly, "publish", reject_publish)
            with pytest.raises(sqlite3.IntegrityError, match="injected publication failure"):
                publish()
        asyncio.run(endpoints())
        publish()
        assert counts() == (1, 1)
        publish(replace(Settings(), exclude_onset_gaps_longer_than_seconds=.25))
        assert counts() == (0, 2)
        assert not reader.execute("SELECT * FROM monthly_top_song").fetchall()
        track.append(mido.MetaMessage("marker", text="changed"))
        midi.save(reference)
        publish()
        assert counts() == (2, 0)
        reference.write_bytes(b"bad")
        with pytest.raises(ValueError, match="missing"):
            publish()
        assert reader.execute("SELECT count(*) FROM monthly_top_song").fetchone()[0] == 1
        midi.save(reference)
        source.execute("UPDATE sessions SET ended_at=1e12 WHERE id='playing'")
        source.commit()
        publish()
        assert counts() == (0, 1)
        assert not reader.execute("SELECT * FROM monthly_top_song").fetchall()
        source.execute("UPDATE sessions SET started_at=started_at+2678400,ended_at=2678520 WHERE id='playing'")
        source.execute("UPDATE notes SET started_at=started_at+2678400")
        source.commit()
        publish()
        assert counts() == (1, 1)
        assert reader.execute("SELECT month_key FROM monthly_top_song").fetchone() == ("1970-01",)
        source.execute("DELETE FROM sessions WHERE id='playing'")
        source.commit()
        publish()
        assert not reader.execute("SELECT * FROM monthly_top_song").fetchall()


def test_month_rank_and_strict_tie_breaker():
    with sqlite3.connect(":memory:") as db:
        db.executescript((nightly.HERE / "schema.sql").read_text())
        for work in ("b", "a", "c"):
            db.execute("INSERT INTO works(work_id,display_title) VALUES(?,?)", (work, work))
            db.execute("""INSERT INTO recognized_song_spans(work_id,session_id,seconds,strict,local_date)
                          VALUES(?,'s',3,?,'2026-06-01')""", (work, int(work != "c")))
        assert list(db.execute("SELECT work_id FROM monthly_song_practice ORDER BY month_rank")) == [
            ("a",), ("b",), ("c",)]


def test_methods_from_different_excerpts_cannot_combine():
    excerpts = [
        ("a", [1, 3], [("a1", "local", "song", 1, 3, .9)]),
        ("b", [1, 3], [("b1", "dtw", "song", 1, 3, .9)]),
    ]
    assert list(spans(excerpts, Settings())) == []


def test_days_heard_ranking_uses_publication_setting():
    with sqlite3.connect(":memory:") as db:
        db.executescript((nightly.HERE / "schema.sql").read_text())
        for work in ("long", "often"):
            db.execute("INSERT INTO works(work_id,display_title) VALUES(?,?)", (work, work))
        db.executemany("""INSERT INTO recognized_song_spans(work_id,session_id,seconds,strict,local_date)
                          VALUES(?,'s',?,1,?)""", [
            ("long", 10, "2026-06-01"), ("often", 2, "2026-06-01"), ("often", 1, "2026-06-02")])
        assert db.execute("SELECT work_id FROM monthly_top_song").fetchone() == ("long",)
        db.execute("""INSERT INTO repertoire_runs(started_at,outcome,scoring_settings)
                      VALUES(0,'published','{"rank_by":"days_heard"}')""")
        assert db.execute("SELECT work_id,days_heard FROM monthly_top_song").fetchone() == ("often", 2)


def test_zero_candidates_cached_and_low_confidence_winners_retained(tmp_path, monkeypatch):
    src = tmp_path / "practice.sqlite3"
    refs = tmp_path / "refs"
    refs.mkdir()
    midi = mido.MidiFile(type=0)
    track = midi.add_track("Fixture")
    for pitch in range(60, 68):
        track.append(mido.Message("note_on", note=pitch, channel=2))
        track.append(mido.Message("note_off", note=pitch, channel=2, time=480))
    midi.save(refs / "P001FIX.mid")
    with sqlite3.connect(src) as source:
        source.executescript("""
            CREATE TABLE sessions(id TEXT, started_at REAL, ended_at REAL);
            CREATE TABLE notes(id INTEGER PRIMARY KEY,session_id TEXT,note INTEGER,started_at REAL);
            CREATE TABLE rebuild_status(rebuild_id TEXT,session_gap_sec REAL);
            INSERT INTO rebuild_status VALUES('run',30);
            INSERT INTO sessions VALUES('zero',100,107),('quiet',200,207);
        """)
        for sid, base in (("zero", 100), ("quiet", 200)):
            source.executemany("INSERT INTO notes(session_id,note,started_at) VALUES(?,?,?)",
                               [(sid, 60+i, base+i) for i in range(8)])

    original_match = nightly.matching.match_corpus
    called = []
    def quiet_winners(streams, works, **settings):
        sid = streams[0].session_id
        called.append(sid)
        if sid == "zero":
            return []
        return [replace(m, confidence=.25) for m in original_match(streams, works, **settings)]

    monkeypatch.setattr(nightly.matching, "match_corpus", quiet_winners)
    out = tmp_path / "out.sqlite3"
    nightly.run(src, refs, out)
    with sqlite3.connect(out) as reader:
        assert reader.execute("SELECT count(*) FROM monthly_top_song").fetchone() == (0,)
        assert reader.execute("SELECT min(confidence) FROM song_match_candidates").fetchone() == (.25,)
        nightly.run(src, refs, out, replace(Settings(), min_method_score=.25))
        assert called == ["zero", "quiet"]
        assert reader.execute("SELECT recognized_seconds FROM monthly_top_song").fetchone() == (7,)
