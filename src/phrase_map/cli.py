from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

from .evaluation import balanced_gate_scores, run_synthetic_benchmark
from .importer import import_reference_directory, write_reference_artifacts
from .matching import MATCHERS, match_corpus
from .passages import propose_passages
from .practice import load_practice_streams
from .review import write_review_page

log = logging.getLogger(__name__)


def _write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False))


def _references(args: argparse.Namespace):
    works, report = import_reference_directory(args.references)
    if not works:
        raise SystemExit(f"No readable reference MIDI files in {args.references}")
    write_reference_artifacts(works, report, args.output)
    return works, report


def command_import(args: argparse.Namespace) -> None:
    works, report = _references(args)
    print(f"Imported {len(works)} of {report['discovered']} references; {len(report['errors'])} errors")


def command_match(args: argparse.Namespace) -> None:
    works, report = _references(args)
    streams = load_practice_streams(
        args.database, session_ids=set(args.session) if args.session else None,
        min_onsets=args.min_onsets, max_onsets=args.max_onsets,
    )
    if args.limit_streams is not None:
        streams = streams[: args.limit_streams]
    approaches = tuple(args.approach or MATCHERS)
    results = match_corpus(
        streams, works, candidate_limit=args.candidates, approaches=approaches,
        min_confidence=args.min_confidence,
    )
    proposals = propose_passages(results, works)
    _write_json(args.output / "practice-streams.json", [stream.as_dict() for stream in streams])
    _write_json(args.output / "matches.json", [result.as_dict() for result in results])
    _write_json(args.output / "passage-proposals.json", [proposal.as_dict() for proposal in proposals])
    write_review_page(args.output / "review.html", results, streams, works, args.review_examples)
    print(
        f"Matched {len(streams)} streams against {len(works)} readable references: "
        f"{len(results)} results, {len(proposals)} repeated-passage proposals"
    )
    if report["errors"]:
        print(f"See {args.output / 'import-report.json'} for {len(report['errors'])} import errors")


def command_benchmark(args: argparse.Namespace) -> None:
    works, _ = _references(args)
    benchmark = run_synthetic_benchmark(works, examples_per_level=args.examples_per_level, seed=args.seed)
    _write_json(args.output / "synthetic-benchmark.json", benchmark)
    print(f"Wrote {len(benchmark['cases'])} synthetic approach evaluations")


def command_gate(args: argparse.Namespace) -> None:
    benchmark = json.loads(args.benchmark.read_text())
    labels = json.loads(args.labels.read_text())
    scores = balanced_gate_scores(benchmark, labels)
    _write_json(args.output, scores)
    print(f"Recorded gate scores for {len(scores)} approaches in {args.output}")


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description="Prototype score-guided practice matching")
    result.add_argument("--verbose", action="store_true")
    subparsers = result.add_subparsers(dest="command", required=True)

    def reference_options(subparser):
        subparser.add_argument("--references", type=Path, required=True, help="Local directory containing reference MIDI")
        subparser.add_argument("--output", type=Path, default=Path("data/phrase-map-prototype"))

    import_parser = subparsers.add_parser("import", help="Normalize reference MIDI and write an import report")
    reference_options(import_parser)
    import_parser.set_defaults(handler=command_import)

    match_parser = subparsers.add_parser("match", help="Run all matchers and build review artifacts")
    reference_options(match_parser)
    match_parser.add_argument("--database", type=Path, required=True)
    match_parser.add_argument("--session", action="append", help="Restrict to a session ID; repeatable")
    match_parser.add_argument("--approach", action="append", choices=sorted(MATCHERS))
    match_parser.add_argument("--candidates", type=int, default=8)
    match_parser.add_argument("--min-confidence", type=float, default=0.15)
    match_parser.add_argument("--min-onsets", type=int, default=6)
    match_parser.add_argument("--max-onsets", type=int, default=160)
    match_parser.add_argument("--limit-streams", type=int)
    match_parser.add_argument("--review-examples", type=int, default=50)
    match_parser.set_defaults(handler=command_match)

    benchmark_parser = subparsers.add_parser("benchmark", help="Run deterministic synthetic corruption cases")
    reference_options(benchmark_parser)
    benchmark_parser.add_argument("--examples-per-level", type=int, default=8)
    benchmark_parser.add_argument("--seed", type=int, default=20260712)
    benchmark_parser.set_defaults(handler=command_benchmark)

    gate_parser = subparsers.add_parser("gate", help="Combine benchmark results with exported human labels")
    gate_parser.add_argument("--benchmark", type=Path, required=True)
    gate_parser.add_argument("--labels", type=Path, required=True)
    gate_parser.add_argument("--output", type=Path, default=Path("data/phrase-map-prototype/gate-scores.json"))
    gate_parser.set_defaults(handler=command_gate)
    return result


def main() -> None:
    args = parser().parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO)
    args.handler(args)


if __name__ == "__main__":
    main()
