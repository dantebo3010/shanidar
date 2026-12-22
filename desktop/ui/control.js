'use strict';
const $ = s => document.querySelector(s), call = (cmd, args) => window.__TAURI__.core.invoke(cmd, args);
const show = (s, on) => { $(s).hidden = !on; }, text = (s, t) => { if ($(s).textContent !== t) $(s).textContent = t; };
const say = (s, t) => { text(s, t || ''); show(s, !!t); };
const gb = n => n >= 2 ** 30 ? (n / 2 ** 30).toFixed(1) + ' GB' : Math.max(1, Math.round(n / 2 ** 20)) + ' MB';
const WHAT = { completion: 'chat', vision: 'reads pictures', tools: 'works for agents', embedding: 'for searching files, not chat', thinking: 'thinks first, slower' };
// a "thinking" model spends its answer on reasoning, and did badly as an agent in our tests
const about1 = c => c.filter(x => !(x === 'tools' && c.includes('thinking'))).map(x => WHAT[x] || x).join(', ');
let joining = false, last = '', S = null;

function el(tag, cls, t) { const e = document.createElement(tag); if (cls) e.className = cls; if (t) e.textContent = t; return e; }
function models(s) {
  const busy = s.download?.state === 'downloading', key = JSON.stringify([s.models, busy, s.engine_size]);
  if (key === last) return;      // keep focus and hover while only the progress moves
  last = key;
  $('#models').replaceChildren(...s.models.map(m => {
    const d = el('div', 'model'), about = el('div', 'small'), lic = el('button', 'link', m.license), act = el('div', 'act');
    lic.title = 'Open the model’s page and licence in your browser'; lic.onclick = () => call('model_page', { name: m.name });
    about.append(`${gb(m.size)} · ${about1(m.caps)} · Licence: `, lic);
    if (!m.installed && !m.disk_ok) about.append(el('div', 'bad', 'Not enough free space on this disk.'));
    else if (!m.roomy) about.append(el('div', 'bad', 'Probably too big for this PC’s memory. It may be very slow.'));
    const b = el('button', '', m.installed ? 'Remove' : `Download ${gb(m.size)}`);
    b.disabled = busy || (!m.installed && !m.disk_ok);
    b.setAttribute('aria-label', `${b.textContent}: ${m.name}`);
    if (m.installed) { let sure = false; b.onclick = async () => { if (!sure) { sure = true; b.textContent = 'Click again to remove'; return; } draw(await call('remove_model', { name: m.name })); }; }
    else b.onclick = async () => { say('#merr', (await call('download', { name: m.name })).error); poll(); };
    const n = el('b', '', m.name); if (m.installed) n.append(el('span', 'small ok', '  on this PC'));
    act.append(b); d.append(n, act, about); return d;
  }));
}
function draw(s) {
  if (!s || s.error) return; S = s;
  const local = s.mode === 'local';
  if (s.mode) joining = false;
  say('#problem', s.problem);
  show('#start', !s.mode && !joining); show('#join', !s.mode && joining); show('#home', !!s.mode); show('#open', !!s.mode && (!local || s.models.some(m => m.installed && !m.caps.includes('embedding'))));
  $('#open').disabled = s.busy; text('#open', s.busy ? 'Starting…' : s.problem ? 'Try again' : 'Open Shanidar');
  if (!s.mode) return;
  text('#hh', local ? 'AI on this PC' : 'Your group');
  const have = s.models.some(m => m.installed && !m.caps.includes('embedding'));
  text('#hp', !local ? `${s.group} · signed in as ${s.account}` : have ? 'Ready. Press “Open Shanidar” to chat.' : 'Download a model to start. If you’re not sure, take gemma3:4b.');
  text('#mfree', (s.engine_size ? `The first download also gets the engine that runs models (${gb(s.engine_size)}). ` : '') + `Free space: ${gb(s.free_disk)}.` + (local ? '' : ' You only need models here if you share this PC.'));
  text('#folder', s.folder); models(s);
  const d = s.download, on = d?.state === 'downloading'; show('#dl', on);
  if (on) { text('#dlt', d.what === 'engine' ? (d.total ? `Getting the engine: ${gb(d.done)} of ${gb(d.total)}` : 'Checking the engine…') : `Getting ${d.model}: ${gb(d.done)} of ${gb(d.total || 1)}`); $('#dlp').value = d.total ? d.done / d.total : 0; }
  else if (d?.state === 'failed') say('#merr', `${d.model} was not downloaded: ${d.error}`);
  else if (d?.state === 'stopped') say('#merr', 'Download stopped. Start it again to carry on from the same point.');
  else if (d?.state === 'done') say('#merr', '');
  show('#sharing', !local);
  if (!local) {
    const p = s.pc || {}, live = p.on || p.starting;
    $('#sdot').className = 'dot' + (p.on && !p.paused ? ' on' : live ? ' wait' : '');
    text('#sstate', p.starting ? 'Starting…' : !p.on ? 'Off' : p.paused ? 'Paused' : 'On');
    const sandbox = p.sandbox && p.sandbox !== 'none';
    text('#swhy', !p.on || p.paused ? '' : p.in_use ? 'Waiting: you’re using this PC.' : p.busy ? 'Answering a question now.' : !have ? 'It has no model yet, so it can’t answer anyone.' : p.sandbox && !sandbox ? 'The sandbox check didn’t pass on this PC, so it takes no questions from others.' : 'Ready for questions.');
    show('#soff', !live); show('#son', !!live); show('#scode', !s.joined); text('#pause', p.paused ? 'Resume' : 'Pause'); $('#pause').disabled = !p.on;
    say('#serr', p.error || shareErr);
    if (!$('#pcn').value) $('#pcn').value = s.pc_name;
  }
}
let shareErr = '';
async function poll() { try { draw(await call('state')); } catch (e) {} }
$('#local').onclick = async e => { e.target.disabled = true; text('#local', 'Starting…'); draw(await call('use_this_pc')); e.target.disabled = false; text('#local', 'Use AI on this PC'); };
$('#group').onclick = () => { joining = true; draw(S); $('#jurl').focus(); };
$('#jback').onclick = () => { joining = false; draw(S); };
$('#jnew').onchange = e => { show('#jinvl', e.target.checked); text('#jgo', e.target.checked ? 'Make account and join' : 'Join'); };
$('#jurl').oninput = e => show('#jhttp', /^\s*http:/i.test(e.target.value));
$('#jform').onsubmit = async e => { e.preventDefault(); say('#jerr', ''); $('#jgo').disabled = true;
  const r = await call('join', { address: $('#jurl').value, name: $('#jname').value, password: $('#jpass').value, invite: $('#jinv').value, new: $('#jnew').checked });
  $('#jgo').disabled = false; if (r.error) say('#jerr', r.error); else { $('#jpass').value = ''; draw(r); } };
$('#open').onclick = () => { $('#open').disabled = true; call('open_shanidar'); };
$('#quit').onclick = () => call('quit');
$('#dlx').onclick = () => call('stop_download');
$('#share').onclick = async () => { shareErr = (await call('share', { code: $('#code').value, name: $('#pcn').value })).error || ''; poll(); };
$('#pause').onclick = async () => { await call('pause_sharing', { on: !S.pc.paused }); poll(); };
$('#stop').onclick = async () => { await call('stop_sharing'); poll(); };
$('#change').onclick = () => show('#sure', true); $('#no').onclick = () => show('#sure', false);
$('#yes').onclick = async () => { show('#sure', false); draw(await call('change')); };
poll(); setInterval(() => { if (!document.hidden) poll(); }, 1000);
