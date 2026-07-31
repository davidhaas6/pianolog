from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from .models import MatchResult, PracticeStream, ScoreWork


def select_review_examples(results: list[MatchResult], limit: int = 50) -> list[str]:
    by_stream: dict[str, list[MatchResult]] = defaultdict(list)
    for result in results:
        by_stream[result.stream_id].append(result)
    ranked = []
    for stream_id, matches in by_stream.items():
        works = {match.work_id for match in matches}
        average = sum(match.confidence for match in matches) / len(matches)
        disagreement = len(works) > 1
        confidence_bin = 0 if average >= 0.7 else 1 if average >= 0.35 else 2
        ranked.append((not disagreement, confidence_bin, stream_id))
    # Round-robin confidence/disagreement strata rather than taking only easy cases.
    buckets: dict[tuple[bool, int], list[str]] = defaultdict(list)
    for agreement, confidence_bin, stream_id in sorted(ranked):
        buckets[(agreement, confidence_bin)].append(stream_id)
    selected = []
    keys = sorted(buckets)
    while len(selected) < limit and any(buckets.values()):
        for key in keys:
            if buckets[key] and len(selected) < limit:
                selected.append(buckets[key].pop(0))
    return selected


def write_review_page(
    output: Path, results: list[MatchResult], streams: list[PracticeStream], works: list[ScoreWork], limit: int = 50,
) -> None:
    stream_by_id = {stream.id: stream for stream in streams}
    work_by_id = {work.id: work for work in works}
    chosen = select_review_examples(results, limit)
    by_stream: dict[str, list[MatchResult]] = defaultdict(list)
    for result in results:
        by_stream[result.stream_id].append(result)
    items = []
    approach_blinds = dict(zip(sorted({result.approach for result in results}), "ABC"))
    for stream_id in chosen:
        stream = stream_by_id[stream_id]
        candidates = []
        result_by_approach = {result.approach: result for result in by_stream[stream_id]}
        for approach, blind in approach_blinds.items():
            result = result_by_approach.get(approach)
            if result is None:
                candidates.append(
                    {"blind": blind, "approach": approach, "result": None, "reference": []}
                )
                continue
            work = work_by_id[result.work_id]
            excerpt = [token for token in work.tokens if result.score_start_beat <= token.position <= result.score_end_beat]
            candidates.append(
                {
                    "blind": blind,
                    "approach": approach,
                    "result": result.as_dict(),
                    "reference": [token.__dict__ for token in excerpt],
                }
            )
        items.append({"stream": stream.as_dict(), "candidates": candidates})
    payload = json.dumps(items, ensure_ascii=False).replace("</", "<\\/")
    html = f"""<!doctype html><html><head><meta charset='utf-8'><title>Phrase map review</title>
<style>body{{font:15px system-ui;max-width:1100px;margin:2rem auto;padding:0 1rem;background:#faf8f3;color:#25231f}}article{{background:white;border:1px solid #d8d1c4;border-radius:10px;padding:1rem;margin:1rem 0}}button{{margin:.2rem;padding:.4rem .7rem}}canvas{{width:100%;height:120px;border:1px solid #ddd}}label{{margin-right:1rem}}textarea{{width:100%}}.candidate{{border-top:1px solid #ddd;margin-top:1rem;padding-top:.5rem}}small{{color:#665}}</style></head><body>
<h1>Score-guided phrase map review</h1><p>Approaches are blinded as A/B/C. Listen and inspect the piano rolls, then label each proposal. Labels stay in this browser until exported.</p><p id='audio-status'><small>Sampled piano loads on first playback.</small></p><div id='review'></div><button onclick='download()'>Export review labels</button>
<script>const items={payload};let audio,piano,pianoLoadPromise,activeStops=[],activeTimer,playbackRequest=0;const root=document.querySelector('#review'),audioStatus=document.querySelector('#audio-status');
function setAudioStatus(message){{audioStatus.innerHTML=`<small>${{message}}</small>`}}
function stopPlayback(){{clearTimeout(activeTimer);activeStops.forEach(stop=>{{try{{stop()}}catch{{}}}});activeStops=[];piano?.stop()}}
function playbackNotes(tokens,score){{if(!tokens.length)return[];const origin=tokens[0].position,scale=score?.35:1;return tokens.flatMap((token,index)=>{{const next=tokens[index+1];const gap=next?Math.max(.03,(next.position-token.position)*scale):.22;return token.pitches.map(note=>({{note,velocity:82,startSec:(token.position-origin)*scale,durationSec:Math.min(.8,Math.max(.18,gap*.82))}}))}})}}
function ensurePiano(){{if(pianoLoadPromise)return pianoLoadPromise;audio=audio||new AudioContext();setAudioStatus('Loading sampled piano…');pianoLoadPromise=import('https://unpkg.com/smplr@1.0.0/dist/index.mjs').then(module=>{{piano=module.SplendidGrandPiano(audio,{{volume:95,onLoadProgress:progress=>setAudioStatus(`Loading sampled piano ${{progress.loaded}}/${{progress.total}} samples…`)}});return piano.ready}}).then(()=>{{setAudioStatus('Sampled piano ready.');return piano}}).catch(error=>{{pianoLoadPromise=null;setAudioStatus(`Sampled piano unavailable: ${{error.message}}`);throw error}});return pianoLoadPromise}}
async function play(tokens,score=false){{stopPlayback();const request=++playbackRequest;audio=audio||new AudioContext();await audio.resume();try{{await ensurePiano()}}catch{{return}}if(request!==playbackRequest||!piano)return;const notes=playbackNotes(tokens,score),startAt=audio.currentTime+.04;notes.forEach(note=>{{const stop=piano.start({{note:note.note,velocity:note.velocity,time:startAt+note.startSec,duration:note.durationSec}});if(stop)activeStops.push(stop)}});const duration=Math.max(0,...notes.map(note=>note.startSec+note.durationSec));activeTimer=setTimeout(()=>{{activeStops=[]}},(duration+.2)*1000)}}
function roll(canvas,tokens){{const c=canvas.getContext('2d'),w=canvas.width=canvas.clientWidth*devicePixelRatio,h=canvas.height=120*devicePixelRatio;c.fillStyle='#fff';c.fillRect(0,0,w,h);if(!tokens.length)return;const xs=tokens.map(t=>t.position),p=tokens.flatMap(t=>t.pitches),lo=Math.min(...p)-2,hi=Math.max(...p)+2,start=Math.min(...xs),span=Math.max(1,Math.max(...xs)-start);c.fillStyle='#285f8f';tokens.forEach(t=>t.pitches.forEach(n=>c.fillRect((t.position-start)/span*w,(hi-n)/(hi-lo)*h,Math.max(3,w/tokens.length*.6),5*devicePixelRatio)))}}
items.forEach((item,i)=>{{const a=document.createElement('article');a.innerHTML=`<h2>Example ${{i+1}}</h2><button class=cap>Play captured</button><canvas class=caproll></canvas><small>${{item.stream.tokens.length}} onsets; ${{(item.stream.ended_at-item.stream.started_at).toFixed(1)}} seconds</small>`;a.querySelector('.cap').onclick=()=>play(item.stream.tokens);roll(a.querySelector('.caproll'),item.stream.tokens);item.candidates.forEach(c=>{{const d=document.createElement('div');d.className='candidate';const r=c.result;if(!r){{d.innerHTML=`<h3>Approach ${{c.blind}}</h3><p><em>No confident proposal.</em></p>`;a.appendChild(d);return}}d.innerHTML=`<h3>Approach ${{c.blind}}</h3><button>Play reference</button> ${{r.title}} — beats ${{r.score_start_beat.toFixed(2)}}–${{r.score_end_beat.toFixed(2)}}; confidence ${{r.confidence.toFixed(2)}}<canvas></canvas><div><label>Song <select data-field=song><option></option><option>correct</option><option>wrong</option><option>unsure</option></select></label><label>Span <select data-field=span><option></option><option>useful</option><option>not useful</option><option>unsure</option></select></label><label>Boundary <select data-field=boundary><option></option><option>good</option><option>useful</option><option>bad</option><option>unsure</option></select></label></div><textarea data-field=comments placeholder='Failure pattern or comment'></textarea>`;d.querySelector('button').onclick=()=>play(c.reference,true);roll(d.querySelector('canvas'),c.reference);d.querySelectorAll('[data-field]').forEach(el=>{{const key=`phrase-review:${{r.id}}:${{el.dataset.field}}`;el.value=localStorage.getItem(key)||'';el.onchange=()=>localStorage.setItem(key,el.value)}});a.appendChild(d)}});root.appendChild(a)}});
function download(){{const labels=[];items.forEach(item=>item.candidates.forEach(c=>{{if(!c.result)return;const row={{match_id:c.result.id,blind:c.blind,approach:c.result.approach,confidence:c.result.confidence}};['song','span','boundary','comments'].forEach(f=>row[f]=localStorage.getItem(`phrase-review:${{c.result.id}}:${{f}}`)||'');labels.push(row)}}));const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([JSON.stringify(labels,null,2)],{{type:'application/json'}}));a.download='review-labels.json';a.click()}}</script></body></html>"""
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(html)
