"""Incremental nightly repertoire matcher. Run with python -m src.repertoire.nightly."""
import argparse
import fcntl
import hashlib
import json
import logging
import re
import sqlite3
import time
import tomllib
from contextlib import closing
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

from src.phrase_map import importer, matching, models, practice
from .scoring import Settings, spans

HERE = Path(__file__).parent
# Bump for changes to attribution semantics or the monthly ranking view.
SCORING_VERSION = 1
CHUNKS = dict(onset_window_sec=.06, min_onsets=6, max_onsets=160, overlap=24)
RETRIEVAL = dict(candidate_limit=8, min_confidence=0)
# Session IDs queued for publication include withdrawals and scoring-only changes.
PUBLICATION_KEYS = {
    "matched_sessions": ("session_id", "SELECT session_id FROM prepared.changed"),
    "practice_streams": ("session_id", "SELECT session_id FROM prepared.changed"),
    "song_match_candidates": ("stream_id", """SELECT stream_id FROM prepared.practice_streams
                              JOIN prepared.changed USING(session_id)"""),
    "recognized_song_spans": ("session_id", "SELECT session_id FROM prepared.changed"),
    "span_candidates": ("span_id", """SELECT span_id FROM prepared.recognized_song_spans
                       JOIN prepared.changed USING(session_id)"""),
}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def snapshot(stage, source):
    stage.execute("ATTACH ? AS practice", (source.resolve().as_uri() + "?mode=ro",))
    with stage:
        stage.execute("BEGIN")
        rebuild, gap = stage.execute("SELECT rebuild_id,session_gap_sec FROM practice.rebuild_status").fetchone()
        cutoff = time.time() - gap
        stage.execute("""CREATE TEMP TABLE manifest AS SELECT id,started_at,ended_at
                         FROM practice.sessions WHERE ended_at<=?""", (cutoff,))
        stage.execute("""CREATE TEMP TABLE inputs AS SELECT n.session_id,n.note,n.started_at
                         FROM practice.notes n JOIN manifest m ON m.id=n.session_id
                         ORDER BY n.session_id,n.started_at,n.note,n.id""")
    stage.execute("DETACH practice")
    stage.execute("CREATE INDEX temp.inputs_session ON inputs(session_id)")
    return rebuild


def import_works(stage, directory, private_dir, info):
    # Import and fingerprint the same private bytes even if a reference is replaced mid-run.
    private_dir.mkdir()
    fingerprints = {}
    unreadable = []
    for path in sorted([*directory.glob("*.mid"), *directory.glob("*.midi")]):
        try:
            data = path.read_bytes()
        except OSError as exc:
            unreadable.append({"file": path.name, "error": str(exc)})
            continue
        (private_dir / path.name).write_bytes(data)
        fingerprints[path.name] = hashlib.sha256(data).hexdigest()
    works, report = importer.import_reference_directory(private_dir)
    report["reference_directory"] = str(directory)
    report["discovered"] += len(unreadable)
    report["errors"].extend(unreadable)
    info["import_report"] = json.dumps(report)
    lost = {r[0] for r in stage.execute("SELECT source_file FROM works")} - {w.source_file for w in works}
    if not works or lost:
        raise ValueError(f"empty corpus or missing previously imported files: {sorted(lost)}")
    for w in works:
        marker = re.match(r"^p0*(\d+)\b[\s.:_-]*", w.title, re.I)
        display = w.title[marker.end():] if marker and int(marker[1]) == w.page else w.title
        stage.execute("""INSERT INTO works VALUES(?,?,?,?,?,?) ON CONFLICT(work_id) DO UPDATE SET
                      title=excluded.title, display_title=excluded.display_title, page=excluded.page,
                      fingerprint=excluded.fingerprint""",
                      (w.id, w.source_file, w.title, display or w.title, w.page, fingerprints[w.source_file]))
    info["corpus_version"] = digest([(w.id, fingerprints[w.source_file]) for w in works])
    return works


def match_session(db, session, rows, works, fingerprint, version):
    sid, start, end = session
    streams = practice.session_streams(sid, rows, **CHUNKS)
    winners = matching.match_corpus(streams, works, **RETRIEVAL)
    outcome = "matched" if winners else ("no_candidates" if streams else "too_short")
    db.execute("INSERT INTO matched_sessions VALUES(?,?,?,?,?,?)", (sid, fingerprint, start, end, version, outcome))
    for stream in streams:
        db.execute("INSERT INTO practice_streams VALUES(?,?,?)",
                   (stream.id, sid, json.dumps([token.position for token in stream.tokens])))
    for m in winners:
        db.execute("INSERT INTO song_match_candidates VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (m.id, m.stream_id, m.approach, m.work_id, m.captured_start_time, m.captured_end_time,
                    m.score_start_beat, m.score_end_beat, m.confidence, m.evidence["runner_up_confidence"],
                    m.evidence["confidence_margin"], m.aligned_note_count, m.missed_note_count,
                    m.extra_note_count, m.estimated_tempo_ratio, json.dumps(m.evidence)))


def score_session(db, sid, rules, version):
    excerpts = []
    for stream, onsets in db.execute("SELECT stream_id,onsets FROM practice_streams WHERE session_id=?", (sid,)):
        candidates = db.execute("""SELECT candidate_id,method,work_id,captured_start,captured_end,confidence
                                   FROM song_match_candidates WHERE stream_id=?""", (stream,)).fetchall()
        excerpts.append((stream, json.loads(onsets), candidates))
    merged = []
    for work, start, end, day, votes, ids in spans(excerpts, rules):
        support = (work, day, votes, ids)
        if merged and merged[-1][0] == support and merged[-1][2] == start:
            merged[-1] = support, merged[-1][1], end
        else:
            merged.append((support, start, end))
    db.execute("DELETE FROM recognized_song_spans WHERE session_id=?", (sid,))
    for (work, day, votes, ids), start, end in merged:
        span = db.execute("INSERT INTO recognized_song_spans VALUES(NULL,?,?,?,?,?,?,?,?,?)",
                          (sid, work, start, end, end-start, day, votes, votes >= rules.strict_agreeing_methods,
                           version)).lastrowid
        db.executemany("INSERT INTO span_candidates VALUES(?,?)", ((span, cid) for cid in ids))


def prepare(stage, source, references, private_dir, rules, info):
    info["source_rebuild_id"] = snapshot(stage, source)
    works = import_works(stage, references, private_dir, info)
    last = stage.execute("""SELECT corpus_version,matcher_version,rule_version FROM repertoire_runs
                            WHERE outcome='published' ORDER BY id DESC LIMIT 1""").fetchone()
    rematch = not last or tuple(last[:2]) != (info["corpus_version"], info["matcher_version"])
    rescore = not last or last[2] != info["rule_version"]
    stage.execute("CREATE TABLE changed(session_id TEXT PRIMARY KEY)")
    stage.execute("""INSERT INTO changed SELECT session_id FROM matched_sessions
                     WHERE session_id NOT IN (SELECT id FROM manifest)""")
    stage.execute("DELETE FROM matched_sessions WHERE session_id IN (SELECT session_id FROM changed)")
    for session in stage.execute("SELECT * FROM manifest ORDER BY started_at,id"):
        sid = session[0]
        rows = stage.execute("SELECT note,started_at FROM inputs WHERE session_id=? ORDER BY started_at,note",
                             (sid,)).fetchall()
        fingerprint = digest([tuple(session), [tuple(row) for row in rows]])
        old = stage.execute("SELECT fingerprint FROM matched_sessions WHERE session_id=?", (sid,)).fetchone()
        changed = rematch or not old or fingerprint != old[0]
        if changed:
            stage.execute("DELETE FROM matched_sessions WHERE session_id=?", (sid,))
            match_session(stage, session, rows, works, fingerprint, info["matcher_version"])
            info["changed_sessions"] += 1
            if info["changed_sessions"] % 25 == 0:
                logging.info("Matched %d sessions in staging", info["changed_sessions"])
        else:
            info["skipped_sessions"] += 1
        if changed or rescore:
            stage.execute("INSERT INTO changed VALUES(?)", (sid,))
            score_session(stage, sid, rules, info["rule_version"])
    validate_generation(stage, info["rule_version"])
    stage.commit()


def validate_generation(stage, rule_version):
    missing = stage.execute("""SELECT id FROM manifest EXCEPT SELECT session_id FROM matched_sessions""").fetchone()
    stale = stage.execute("""SELECT span_id FROM recognized_song_spans WHERE rule_version<>? LIMIT 1""",
                          (rule_version,)).fetchone()
    if missing or stale:
        raise ValueError("incomplete session coverage or mixed attribution rules")
    if stage.execute("PRAGMA foreign_key_check").fetchone() or stage.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise ValueError("invalid repertoire generation")
    overlap = stage.execute("""
        WITH ordered AS (
            SELECT started_at, lag(ended_at) OVER (
                PARTITION BY session_id ORDER BY started_at, ended_at
            ) AS previous_end FROM recognized_song_spans
        ) SELECT 1 FROM ordered WHERE started_at < previous_end LIMIT 1
    """).fetchone()
    if overlap:
        raise ValueError("overlapping recognized song spans")


def finish(db, run_id, info, outcome, detail=None):
    fields = dict(info, outcome=outcome, ended_at=time.time(), failure_detail=detail)
    assignments = ",".join(f"{key}=?" for key in fields)
    db.execute(f"UPDATE repertoire_runs SET {assignments} WHERE id=?", (*fields.values(), run_id))


def publish(db, path, run_id, info):
    db.execute("ATTACH ? AS prepared", (str(path),))
    with db:
        db.execute("""INSERT INTO main.works SELECT * FROM prepared.works WHERE true
                      ON CONFLICT(work_id) DO UPDATE SET source_file=excluded.source_file,
                      title=excluded.title, display_title=excluded.display_title,
                      page=excluded.page, fingerprint=excluded.fingerprint
                      WHERE main.works.fingerprint<>excluded.fingerprint
                      OR main.works.title<>excluded.title OR main.works.page IS NOT excluded.page
                      OR main.works.display_title<>excluded.display_title""")
        db.execute("""DELETE FROM main.matched_sessions
                      WHERE session_id IN (SELECT session_id FROM prepared.changed)""")
        for table, (key, ids) in PUBLICATION_KEYS.items():
            db.execute(f"INSERT INTO main.{table} SELECT * FROM prepared.{table} WHERE {key} IN ({ids})")
        finish(db, run_id, info, "published")


def run(source, references, output, rules=Settings()):
    output = output.resolve()
    if output == source.resolve():
        raise ValueError("practice and repertoire databases must be separate")
    with Path(str(output) + ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            with closing(sqlite3.connect(output)) as ledger, ledger:
                ledger.executescript((HERE / "schema.sql").read_text())
                ledger.execute("""INSERT INTO repertoire_runs(started_at,ended_at,outcome,failure_detail)
                                  VALUES(?,?,'busy','another invocation holds the lock')""",
                               (time.time(), time.time()))
            raise
        with closing(sqlite3.connect(output)) as db, TemporaryDirectory() as tmp:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA foreign_keys=ON")
            db.executescript((HERE / "schema.sql").read_text())
            with db:
                db.execute("""UPDATE repertoire_runs SET outcome='failed',ended_at=?,failure_detail='interrupted'
                              WHERE outcome='running'""", (time.time(),))
                run_id = db.execute("INSERT INTO repertoire_runs(started_at,outcome) VALUES(?,'running')",
                                    (time.time(),)).lastrowid
            settings = dict(**CHUNKS, **RETRIEVAL, methods=list(matching.MATCHERS))
            version = digest([settings, *[Path(m.__file__).read_text() for m in (practice, importer, matching, models)]])
            info = dict(matcher_version=version, matcher_settings=json.dumps(settings),
                        rule_version=digest([SCORING_VERSION, asdict(rules)]), scoring_settings=json.dumps(asdict(rules)),
                        changed_sessions=0, skipped_sessions=0)
            path = Path(tmp) / "generation.sqlite3"
            try:
                with closing(sqlite3.connect(path.as_uri(), uri=True)) as stage:
                    db.backup(stage)
                    stage.row_factory = sqlite3.Row
                    stage.execute("PRAGMA foreign_keys=ON")
                    prepare(stage, source, references, Path(tmp) / "corpus", rules, info)
                publish(db, path, run_id, info)
            except BaseException as exc:
                with db:
                    finish(db, run_id, info, "failed", repr(exc))
                raise
            logging.info("Published run %d, matched %d sessions, reused %d", run_id,
                         info["changed_sessions"], info["skipped_sessions"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path("data/practice.sqlite3"))
    parser.add_argument("--references", type=Path, default=Path("data/faber-adult-2-midi"))
    parser.add_argument("--output", type=Path, default=Path("data/repertoire.sqlite3"))
    parser.add_argument("--config", type=Path)
    args = parser.parse_args()
    config = tomllib.loads(args.config.read_text()) if args.config else {}
    rules = Settings(**config.get("recognition", {}), **config.get("monthly_feature", {}))
    logging.basicConfig(level=logging.INFO)
    run(args.source, args.references, args.output, rules)


if __name__ == "__main__":
    main()
