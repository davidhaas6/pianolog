# Score-guided phrase map prototype

This prototype compares three ways to locate imperfect practice inside known
reference scores. It is deliberately separate from the production analyzer and
never writes to the practice database.

Reference MIDI is normalized from one-indexed channels 3 (left hand) and 4
(right hand). Channel 5 is retained as separate melody evidence. Other channels
are excluded from primary matching. Absolute pitch is preserved; octave errors
receive a smaller penalty but transposition is not normalized away.

Run the reference import:

```bash
uv run python -m src.phrase_map.cli import \
  --references data/faber-adult-2-midi \
  --output data/phrase-map-prototype
```

Run matching against normalized practice notes and make the review page:

```bash
uv run python -m src.phrase_map.cli match \
  --references data/faber-adult-2-midi \
  --database data/practice.sqlite3 \
  --output data/phrase-map-prototype
```

Use `--session ID` or `--limit-streams N` for a quick review-sized trial. The
command reads session-length chunks directly from `notes`; it never treats
`phrase_attempts` as ground truth. Detailed dynamic programming is bounded by a
corpus-wide absolute-pitch retrieval pass. Every work participates in retrieval.

Outputs are rebuildable local artifacts:

- `references.json` and `import-report.json`: normalized corpus and explicit failures
- `practice-streams.json`: the captured chunks evaluated
- `matches.json`: score spans, capture spans, confidence, counts, tempo ratio, and evidence
- `passage-proposals.json`: repeated score ranges snapped to beats/measures
- `review.html`: self-contained A/B playback, piano rolls, blinded labels, and export

Run the deterministic corruption benchmark:

```bash
uv run python -m src.phrase_map.cli benchmark \
  --references data/faber-adult-2-midi \
  --output data/phrase-map-prototype
```

Open `review.html` locally, review roughly 40–60 examples, and export the labels.
Record the equal-weight identification/useful-coverage gate with:

```bash
uv run python -m src.phrase_map.cli gate \
  --benchmark data/phrase-map-prototype/synthetic-benchmark.json \
  --labels review-labels.json \
  --output data/phrase-map-prototype/gate-scores.json
```

Only after that human gate should a winning approach be promoted into the
versioned analyzer and production rebuild schema. The normalized `ScoreWork`
model is the importer boundary for future MusicXML or transcription sources.
