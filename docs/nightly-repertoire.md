# Nightly repertoire matching

**MVP specification**

For each New York calendar month, answer “Which piece from my book had the most recognized playing time?” Keep the evidence behind the answer queryable in SQLite. Recognized seconds measure the time the matcher can attribute under a stated rule. A month can include substantial additional playing, including music outside the reference book.

## Operation on DAVLAB

Run a single low-priority Python job in `midi-sink` under a scheduled LaunchAgent. The installed schedule is 03:15 local time, once per night. Manual runs use the same entry point. A first run processes the available history. Later runs catch up from the latest published practice data, including after a missed night. Opening the calendar only reads previously computed results.

Read normalized notes and session boundaries from `data/practice.sqlite3` and the reference MIDI files from `data/faber-adult-2-midi/`. Reuse the importer, stream construction and three matchers in `src/phrase_map/`. Publish to a separate, durable `data/repertoire.sqlite3`. The recorder and sessionizer run on their existing schedules. In particular, the sessionizer currently rebuilds, validates and publishes its database **before** sleeping for 30 seconds. It must never wait for a matching run. [Prototype](phrase-map-prototype.md) · [Sessionizer](../src/sessionizer/sessionizer.py)

## Nightly work and invalidation

1. Acquire a single-run lock shared by scheduled and manual invocations. Read a consistent snapshot of the source rebuild ID, session manifest, session gap setting and ordered note inputs. Copy the required inputs into private working storage and release the source read transaction before matching. Bound the snapshot to the columns the job consumes.
2. Process a session once its last event is at least the configured session gap behind the snapshot time. Fingerprint the session boundaries and the ordered inputs used to construct its onset groups. Detect edits with the same note count as well as newly extended sessions. Persist a completed fingerprint even if a session is too short to match or produces zero candidates.
3. Compare the manifest with the previous publication. Match new or changed eligible sessions, carry forward identical results, and remove superseded or deleted session contributions. If previously published input is now ineligible, withdraw its old contribution until it settles. A fresh practice rebuild ID alone does not invalidate sessions.
4. Track **matcher inputs** separately from **scoring settings**. Changes to the reference corpus, importer, chunking, candidate retrieval or matcher version require rematching affected inputs. A changed reference can compete with other pieces, so a corpus change requires evaluating all eligible sessions. An attribution threshold, pause limit or ranking change can reuse saved candidates and onset times. Record import counts and per-file failures. An empty or unavailable corpus, or unexpected loss of previously readable references, makes the run fail visibly before publication.
5. Compute credited intervals and monthly totals for the affected history, including old and new months after timestamp corrections. Validate and publish a complete generation. Keep the stable SQLite file that Datasette has open and commit changes in a transaction. Matching and preparation happen outside that transaction. A reader sees one complete publication per query. A failed run leaves the last successful results available and can be retried.

## What the database keeps

Use UTC epoch timestamps for interval boundaries, full precision for arithmetic, and explicit New York local dates for rollups. These are logical relations. Index the session and month lookup keys as well as the candidate-to-span joins.

| Relation | Grain | Required data |
| --- | --- | --- |
| `repertoire_runs` | One job invocation | Start/end, outcome, source rebuild ID, corpus and matcher versions, scoring settings and version, changed/skipped session counts, import issues and failure detail. Identify the last successful publication. |
| `works` | One imported reference | Stable work ID from the importer, source filename, original title, display title, book page and content fingerprint. Strip a leading book-page marker such as `p122` from the display title when it agrees with the page. |
| `matched_sessions`, `practice_streams` | One processed session and its excerpts | Source session ID, fingerprint, bounds, matcher version and processing outcome. Store the stream ID, owning session, and ordered grouped onset timestamps needed for pause accounting and rescoring. |
| `song_match_candidates` | One method’s winning candidate for one excerpt, when returned | Stream, method, work ID, captured start/end, score start/end in beats, matcher confidence, runner-up score and margin, aligned/missed/extra note counts, tempo ratio and method evidence. Preserve method winners before the attribution cutoff so lowering the cutoff is possible. |
| `recognized_song_spans`, `span_candidates` | One credited interval and its supporting candidate IDs | Session, work, start/end, seconds, local date, number of agreeing methods and scoring version. Keep links to the actual candidates. Split when support or local date changes so stricter totals and distinct-day counts remain reproducible. |
| `monthly_song_practice` | One month and work with positive recognized time | `month_key` (`YYYY-MM`), `work_id`, `display_title`, `recognized_seconds`, `strict_seconds`, `days_heard`, `sessions_heard`, `month_rank`, `rule_version`. Expose as a SQL view over the published spans and works. |
| `monthly_top_song` | One winning row per represented month | View selecting rank 1 from `monthly_song_practice`. Expose the same columns. A month with zero credited time has no row. |

## How a second earns credit

Proposed initial configuration, based on the June experiment:

```toml
[recognition]
min_method_score = 0.50
min_agreeing_methods = 2
strict_agreeing_methods = 3
exclude_onset_gaps_longer_than_seconds = 5

[monthly_feature]
rank_by = "recognized_seconds"
```

The three methods are weighted local alignment, subsequence DTW and landmark seed-and-extend. Use the final per-method confidence emitted after the runner-up adjustment. A score of 0.50 is a matcher threshold with no calibrated probability interpretation. To keep tuning possible, configure evidence collection to retain all returned method winners, including ones below 0.50. Preserve the distinct retrieval and scoring settings used in each run. [Matcher implementation](../src/phrase_map/matching.py)

1. Within each excerpt, consider only the captured intervals of candidates meeting the inclusive score threshold. A work qualifies over the part where enough **distinct methods in that excerpt** name the work simultaneously. Treat intervals as half-open. For example, matches from 10–50 s and 20–45 s credit the intersection of 20–45 s.
2. Intersect with the time between successive grouped note onsets. Exclude the **entire gap** if it exceeds five seconds. A gap of exactly five seconds counts. Store onset times so this setting is tunable later.
3. Combine qualifying intervals across overlapping excerpts. Count any instant once. When different works qualify at the same instant, leave that time unattributed. For strict credit require the stricter number of methods in one excerpt on the already credited work and interval. Overlapping excerpts cannot supply extra votes. Strict seconds are a subset of recognized seconds.
4. Split at local midnight using `America/New_York`, including daylight-saving transitions. Sum duration by work and month. Count distinct local days and distinct source sessions with positive credited time. Every work in the readable corpus, including book exercises, is eligible.
5. Rank by descending recognized seconds before rounding. Break exact ties by descending strict seconds, then days heard, then ascending stable work ID. A different leader under the stricter rule is recorded in the data and does not veto the calendar title. For a future `days_heard` ranking, order by days, recognized seconds, strict seconds and work ID. Persist the effective ranking settings with the publication.

For confidence inspection, query the underlying method scores or compare `strict_seconds` with `recognized_seconds`. The fraction of credited time supported by all three methods is interpretable even when methods use different score scales. Keep the full monthly table available in Datasette, for example:

```sql
SELECT display_title,
       round(recognized_seconds / 60.0, 1) AS recognized_minutes,
       round(strict_seconds / 60.0, 1) AS strict_minutes,
       days_heard, sessions_heard
FROM monthly_song_practice
WHERE month_key = '2026-06'
ORDER BY month_rank;
```

## Serving and rollout

Backfill and validate the first repertoire database before adding its path as a second ordinary SQLite input to the existing Datasette LaunchAgent. On the calendar hostname, proxy `/repertoire/*` to the same Datasette listener on port 8001. The calendar endpoint is `/repertoire/monthly_top_song.json` in the standard Datasette columns/rows format. SQL inspection and drill-down use the same database through Datasette. Deploy the optional calendar label after verifying that this endpoint and the existing daily-practice endpoint both respond. [Calendar spec](../../cozy-pixel-practice-calendar/docs/monthly-top-song.md)

## Acceptance

- A fixture with overlapping methods and overlapping chunks credits the expected seconds exactly once. Test conflicting titles, threshold equality, a pause over five seconds, a session crossing a month boundary, and exact rank ties.
- A session with no match, and a second run with identical inputs, cause zero rematches. Corrected, removed and extended sessions update the affected months. A scoring-only change reruns attribution from saved evidence. A corpus change triggers fresh matching.
- Concurrent invocations do not duplicate work. Interrupt a run before publication and fetch the old result through Datasette. Retry, check the published generation, and verify the daily-practice endpoint continues to work during matching.
- For an end-to-end reasonableness check, the June 2026 experiment with the initial settings found about **22.2 recognized minutes on 14 days** for *Scarborough Fair* and **18.4 minutes on 10 days** for *Joshua Fought the Battle of Jericho*. Their stricter totals were about 5.8 and 14.3 minutes. Treat these as comparison figures for the same input snapshot. Investigate material differences by tracing candidates and spans. Recorded practice totals and synthetic score tests alone cannot validate song attribution.

## Running the job

From the repository root, run the same entry point used by launchd:

```sh
uv run python -m src.repertoire.nightly
```

The defaults use the three paths in “Operation on DAVLAB”. Use `--source`,
`--references` and `--output` to exercise a private fixture. Pass `--config`
with a TOML file containing the recognition and monthly feature sections above
to override the attribution settings. Add the same arguments to the LaunchAgent
when scheduling a customized rule. Each run records its effective settings.
A competing invocation exits with a lock error. The lock file can stay in place.

Check the run ledger and the June comparison before enabling serving:

```sql
SELECT id, outcome, source_rebuild_id, changed_sessions, skipped_sessions,
       json_array_length(import_report, '$.imported') AS imported,
       json_extract(import_report, '$.errors') AS import_errors, failure_detail
FROM repertoire_runs ORDER BY id DESC LIMIT 5;
```

The highest ID with outcome `published` identifies the generation available
to readers. An interrupted writer can leave a `running` ledger entry. The next
lock holder marks it failed before retrying. Import errors for files that
have never imported are recorded in the ledger. Loss of a previously imported
file requires restoring the reference before retrying.

### DAVLAB rollout

After installation, log in to the Mac desktop as `ops` following a reboot. Datasette starts serving the last publication immediately. Check the registered schedule and the local HTTP endpoint with:

```sh
launchctl print "gui/$(id -u)/com.midi-sink.repertoire"
curl --fail --silent 'http://127.0.0.1:8001/repertoire/monthly_top_song.json?_size=1'
```

Between runs, launchd can report `state = not running` with the calendar trigger still registered. The latest successful row in `repertoire_runs` gives the publication time.

After a successful backfill, install the scheduled job:

```sh
mkdir -p data/logs "$HOME/Library/LaunchAgents"
cp launchd/com.midi-sink.repertoire.plist "$HOME/Library/LaunchAgents/"
launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/com.midi-sink.repertoire.plist"
```

Install the repository's updated `launchd/com.midi-sink.datasette.plist` and
reload the Datasette agent. Keep both paths as ordinary writable-file inputs to
Datasette so existing connections observe subsequent publications. Within the existing `piano.home.arpa` Caddy block, alongside its `handle /practice/*` rule, add:

```caddyfile
handle /repertoire/* {
    reverse_proxy 127.0.0.1:8001
}
```

Reload Caddy and check both same-origin routes before rolling out the calendar
label:

```sh
curl --cacert "$HOME/caddy-local-root.pem" --fail --silent https://piano.home.arpa/repertoire/monthly_top_song.json
curl --cacert "$HOME/caddy-local-root.pem" --fail --silent 'https://piano.home.arpa/practice/daily_practice.json?_size=1'
```
