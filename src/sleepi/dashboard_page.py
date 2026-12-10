"""Self-contained operator UI, with no external assets or application URLs."""

PAGE = """<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Sleepi · Services</title><style>
*{box-sizing:border-box}body{font:1rem/1.55 system-ui,sans-serif;margin:0;background:#f5f6f2;color:#182c27}
main{max-width:68rem;margin:auto;padding:clamp(1rem,4vw,3rem)}h1{font-size:2.4rem;margin:0}
h2{margin:0;overflow-wrap:anywhere}#services{display:grid;gap:1rem;grid-template-columns:repeat(auto-fit,minmax(min(100%,22rem),1fr))}
article{background:white;border:1px solid #b9c6bf;border-radius:.6rem;padding:1.4rem}
dl{display:grid;grid-template-columns:auto 1fr;gap:.5rem 1rem}dt{color:#41584f}dd{margin:0;overflow-wrap:anywhere}
form{border-top:1px solid #cbd4ce;padding-top:1rem;display:flex;align-items:end;gap:.75rem;flex-wrap:wrap}
input,button{font:inherit;padding:.5rem .75rem;border:1px solid #74867a;border-radius:.35rem}
input{display:block;width:9rem}button{background:#145641;color:white}button:disabled{background:#e3e8e3;color:#506157}
:focus-visible{outline:3px solid #1265ad;outline-offset:3px}article p:empty{display:none}
</style><main><h1>Services</h1><p id="connection" role="status">Contacting dashboard…</p>
<div id="services"></div><noscript>Enable JavaScript for live service status and wake controls.</noscript></main>
<template id="card"><article><h2></h2><dl><dt>State</dt><dd></dd><dt>Decision</dt><dd></dd>
<dt>Reason</dt><dd></dd><dt>Remaining hold</dt><dd></dd></dl>
<form><label>Wake duration (seconds)<input type="number" min="0" max="9007199254740991" step="1" required disabled></label>
<button disabled>Wake service</button></form><p role="status"></p></article></template>
<script src="/dashboard.js" defer></script></html>"""

SCRIPT = """
const cards = new Map();
const connection = document.querySelector('#connection');
let deadline = 0, epoch = 0;
function controls(card) {
  const disabled = !card.allowed || card.busy || performance.now() >= deadline || document.hidden;
  card.input.disabled = card.button.disabled = disabled;
}
function offline() {
  deadline = 0;
  connection.textContent = 'Dashboard status unavailable. Reconnecting…';
  for (const card of cards.values()) {
    card.allowed = false;
    card.cells.forEach(cell => cell.textContent = 'unknown');
    controls(card);
  }
}
function create(id) {
  const node = document.querySelector('#card').content.firstElementChild.cloneNode(true);
  const card = {input:node.querySelector('input'), button:node.querySelector('button'),
    cells:node.querySelectorAll('dd'), message:node.querySelector('p'), allowed:false, busy:false};
  node.querySelector('h2').textContent = id;
  card.button.setAttribute('aria-label', 'Wake ' + id);
  node.querySelector('form').onsubmit = async event => {
    event.preventDefault();
    controls(card);
    if (card.button.disabled) return;
    const seconds = card.input.valueAsNumber;
    if (!Number.isSafeInteger(seconds) || seconds < 0) return;
    card.busy = true;
    controls(card);
    card.message.textContent = 'Requesting wake…';
    try {
      const result = await fetch('/api/wake', {method:'POST', cache:'no-store',
        headers:{'Content-Type':'application/json'}, body:JSON.stringify({id,seconds}),
        signal:AbortSignal.timeout(10000)});
      card.message.textContent = await result.text();
      if (result.ok) card.input.value = card.defaultSeconds;
    } catch { card.message.textContent = 'Wake outcome unknown. Check live status.'; }
    finally { card.busy = false; card.allowed = false; controls(card); }
  };
  document.querySelector('#services').append(node);
  cards.set(id, card);
  return card;
}
async function poll() {
  const generation = epoch;
  const started = performance.now();
  const token = Array.from(crypto.getRandomValues(new Uint32Array(4))).join('-');
  try {
    const result = await fetch('/api/status?poll=' + token, {cache:'no-store',signal:AbortSignal.timeout(2500)});
    if (!result.ok) throw Error();
    const data = await result.json();
    if (generation !== epoch || document.hidden) return;
    if (data.poll !== token || performance.now()-started >= 2500) throw Error();
    deadline = started + 3200;
    for (const row of data.services) {
      const card = cards.get(row.id) || create(row.id);
      const state = row.state === 'unreachable' ? 'daemon unreachable' : row.state;
      [state,row.decision,row.reason,row.remaining_min_awake_seconds == null ? 'unknown' :
        row.remaining_min_awake_seconds + ' s'].forEach((value,i) => card.cells[i].textContent = value ?? 'unknown');
      card.defaultSeconds = row.min_awake_seconds;
      if (!card.initialized || (!card.allowed && row.can_wake && !card.busy)) card.input.value = card.defaultSeconds;
      card.initialized = true;
      card.allowed = row.can_wake === true && row.state !== 'unreachable';
      controls(card);
    }
    connection.textContent = 'Live service overview';
  } catch { if (generation === epoch) offline(); }
}
document.addEventListener('visibilitychange', () => { epoch++; offline(); });
window.addEventListener('pagehide', () => { epoch++; offline(); });
setInterval(() => { if (deadline && performance.now() >= deadline) offline(); }, 200);
(async () => { while (true) { if (!document.hidden) await poll(); await new Promise(r=>setTimeout(r,750)); } })();
"""
