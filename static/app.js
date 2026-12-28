'use strict';
const $ = id => document.getElementById(id);
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
const touch = matchMedia('(pointer: coarse)').matches;
const small = matchMedia('(max-width: 760px)');
const store = { get(k, d) { try { return JSON.parse(localStorage.getItem('cw-' + k)) ?? d; } catch { return d; } }, set(k, v) { try { localStorage.setItem('cw-' + k, JSON.stringify(v)); } catch {} } };
let sid = null, es = null, limit = 200, rows = [], home = '', live = null, ext = null, timer = null;
let keys = new Set(), tools = new Map(), partials = [], waits = [], drafts = store.get('drafts', {}), picked = {}, fresh = false, cardEls = new Map(), stick = true;

async function api(path, data) {
  const r = await fetch('api/' + path, data === undefined ? {} :
    { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CW': '1' }, body: JSON.stringify(data) });
  const j = await r.json().catch(() => ({ error: 'Máy chủ không phản hồi đúng (' + r.status + ')' }));
  if (r.status === 401 && path !== 'login') showLogin();
  if (!r.ok) throw Object.assign(new Error(j.error || r.statusText), { status: r.status, info: j });
  return j;
}
// Sends survive a dropped connection (screen locked, app switched): retry with the same key,
// and the server delivers the message only once.
const awake = () => new Promise(ok => { const t = () => { if (!document.hidden) { document.removeEventListener('visibilitychange', t); setTimeout(ok, 1200); } }; document.addEventListener('visibilitychange', t); t(); });
async function retry(f) { for (let n = 0; ; n++) try { return await f(); } catch (x) { if (!(x instanceof TypeError) || n >= 6) throw x instanceof TypeError ? new Error('Mất kết nối tới máy chủ, tin nhắn chưa gửi được') : x; await awake(); } }
const newKey = () => [...crypto.getRandomValues(new Uint8Array(12))].map(b => b.toString(16).padStart(2, '0')).join('');
const sendOnce = (path, d) => { const key = newKey(); return retry(() => api(path, { ...d, key })); };

// ---------- sidebar and viewport ----------
function nav(on, save) {
  $('app').classList.toggle('nav', on); $('side').inert = !on; document.querySelector('main').inert = on && small.matches;
  $('menu').setAttribute('aria-expanded', on);
  if (save && !small.matches) store.set('nav', on);
}
$('menu').onclick = () => nav(true, true);
$('hide').onclick = () => { nav(false, true); $('menu').focus({ preventScroll: true }); };
$('shade').onclick = () => nav(false);
small.onchange = () => nav(small.matches ? false : store.get('nav', true));
addEventListener('keydown', e => { if (e.key === 'Escape' && small.matches && !$('dlg').open && !$('usage').open && !$('acct').open) nav(false); });
let tx = null, ty = 0;
$('app').addEventListener('touchstart', e => { tx = $('app').classList.contains('nav') && small.matches ? e.touches[0].clientX : null; ty = e.touches[0].clientY; }, { passive: true });
$('app').addEventListener('touchend', e => { const t = e.changedTouches[0]; if (tx != null && tx - t.clientX > 60 && Math.abs(ty - t.clientY) < 50) nav(false); tx = null; }, { passive: true });
// iOS lays the keyboard over the page instead of resizing it, so size the app to the visible part.
const vv = window.visualViewport;
function fit() {
  const st = document.documentElement.style, kb = vv.scale < 1.05 && innerHeight - vv.height > 100;
  document.documentElement.classList.toggle('kb', kb);
  if (kb) { st.setProperty('--vh', vv.height + 'px'); st.setProperty('--top', vv.offsetTop + 'px'); } else { st.removeProperty('--vh'); st.removeProperty('--top'); }
  if (stick) bottom();
}
if (vv) { vv.addEventListener('resize', fit); vv.addEventListener('scroll', fit); }

let toastT;
function toast(m) { const t = $('toast'); t.textContent = m; t.hidden = false; clearTimeout(toastT); toastT = setTimeout(() => t.hidden = true, 6000); }

// ---------- login ----------
function showLogin() { if (es) es.close(); es = null; clearInterval(timer); timer = null; $('app').hidden = true; $('login').hidden = false; $('pw').focus(); }
$('login').onsubmit = async e => {
  e.preventDefault(); $('loginErr').textContent = '';
  try { await api('login', { password: $('pw').value }); $('pw').value = ''; boot(); }
  catch (x) { $('loginErr').textContent = x.message; }
};
$('logout').onclick = async () => { try { await api('logout', {}); } catch (x) { return toast(x.message); } $('acct').close(); showLogin(); };

// ---------- session list ----------
async function refresh() {
  try { const j = await api('sessions'); rows = j.sessions; home = j.home; drawList(); } catch (x) { if (x.status !== 401 && !rows.length) toast(x.message); }
}
const short = p => !p ? '' : p === home ? '~' : p.startsWith(home + '/') ? '~' + p.slice(home.length) : p;
function ago(ms) {
  const m = (Date.now() - ms) / 6e4;
  return m < 1 ? 'vừa xong' : m < 60 ? (m | 0) + ' phút' : m < 1440 ? (m / 60 | 0) + ' giờ' : (m / 1440 | 0) + ' ngày';
}
const STALE = 4 * 3600e3;
let showOld = false;
function entry(r) {
  const w = el('div', 'entry' + (r.sid === sid ? ' on' : '')), a = el('a'); a.href = '#' + r.sid; a.onclick = () => { if (small.matches) nav(false); };
  a.append(el('div', 't', r.title));
  const m = el('div', 'm');
  if (r.ask) m.append(el('span', 's ask', 'chờ duyệt'));
  else if (r.busy) m.append(el('span', 's', 'đang chạy'));
  else if (r.done && r.sid !== sid) m.append(el('span', 's done', 'đã xong'));
  else if (r.live || r.ext) m.append(el('span', 's', 'đang mở'));
  m.append(el('span', '', ago(r.at)), el('span', 'p', '\u200e' + short(r.cwd)));
  const b = el('button', 'round quiet dots', '⋯'); b.setAttribute('aria-label', 'Tùy chọn cho ' + r.title); b.onclick = () => options(r);
  a.append(m); w.append(a, b); return w;
}
async function options(r) {
  const what = await ask(r.title, [[r.pinned ? 'Bỏ ghim' : 'Ghim lên đầu', 'pin'], ['Đổi tên', 'name'], ['Hủy', null, 'quiet']]);
  if (what === 'name') return rename(r);
  if (what !== 'pin') return;
  try { await api('sessions/' + r.sid + '/pin', { pinned: !r.pinned }); await refresh(); } catch (x) { toast(x.message); }
}
function rename(r) {
  const d = $('dlg'), f = el('form', 'nameform'), i = el('input'), no = el('button', 'quiet', 'Hủy'), l = el('label', '', 'Tên session');
  i.id = 'newName'; l.htmlFor = i.id; i.value = r.title; i.maxLength = 200; i.required = true; i.autocomplete = 'off'; i.enterKeyHint = 'done';
  no.type = 'button'; no.onclick = () => d.close();
  f.append(l, i, el('button', 'primary', 'Lưu'), no);
  f.onsubmit = async e => { e.preventDefault(); if (!i.value.trim()) return; try { await api('sessions/' + r.sid + '/rename', { title: i.value }); d.close(); await refresh(); } catch (x) { d.close(); toast(x.message); } };
  $('dlgText').textContent = ''; $('dlgBtns').replaceChildren(f); d.onclose = null; d.showModal(); i.focus(); i.select();
}
$('title').onclick = () => { const r = rows.find(r => r.sid === sid); if (r) rename(r); };
function drawList() {
  const q = $('search').value.trim().toLowerCase(), box = $('list'), top = box.scrollTop;
  const hit = rows.filter(r => (r.title + ' ' + r.cwd).toLowerCase().includes(q)), pinned = hit.filter(r => r.pinned), rest = hit.filter(r => !r.pinned);
  // Old sessions fold away, except those that need attention or are on screen. A search looks everywhere.
  const fresh = r => q || r.ask || r.busy || r.done || r.sid === sid || Date.now() - r.at < STALE;
  const now = rest.filter(fresh), old = rest.filter(r => !fresh(r)), out = [];
  if (pinned.length) out.push(el('h2', '', 'Đã ghim'), ...pinned.map(entry));
  if (pinned.length && now.length) out.push(el('h2', '', q ? 'Kết quả khác' : 'Gần đây'));
  out.push(...now.map(entry));
  if (!hit.length) out.push(el('p', 'note', q ? 'Không có kết quả' : 'Chưa có session nào'));
  if (old.length) {
    const b = el('button', 'quiet older', (showOld ? 'Ẩn' : 'Hiện') + ' ' + old.length + ' session cũ hơn 4 giờ'); b.setAttribute('aria-expanded', showOld);
    b.onclick = () => { showOld = !showOld; drawList(); }; out.push(b);
    if (showOld) out.push(...old.map(entry));
  }
  box.replaceChildren(...out); box.scrollTop = top;
  const r = rows.find(r => r.sid === sid);
  if (r) { $('title').textContent = r.title; $('cwd').textContent = short(r.cwd); }
  $('dot').hidden = !rows.some(r => r.sid !== sid && (r.ask || r.done));
  const n = rows.filter(r => r.ask).length;
  document.title = (n ? '(' + n + ') ' : '') + 'Claude Web';
}
$('search').oninput = drawList;

// ---------- open a session ----------
function route() {
  const h = location.hash.slice(1);
  if (es) es.close();
  es = null; live = ext = null; limit = 200; waits = []; stick = true;
  sid = h && h !== 'new' ? h : null;
  $('newRow').hidden = !!sid;
  $('title').textContent = sid ? '…' : 'Session mới'; $('cwd').textContent = '';
  $('text').value = drafts[sid || 'new'] || ''; grow(); drawFiles();
  const pf = store.get('prefs', {})[sid || 'new'] || {}; $('mode').value = 'default'; pick('model', pf.model || ''); $('effort').value = pf.effort || ''; limits();
  clear(); $('tail').replaceChildren(); cardEls = new Map(); $('net').hidden = true; drawState(); drawList();
  if (sid) connect(); else { const h = el('div', 'empty'); h.append(el('h2', '', 'Hôm nay làm gì nhỉ?'), el('p', '', 'Nhập tin nhắn để tạo session mới, hoặc chọn một session có sẵn.')); $('items').append(h); if (!$('dir').value) $('dir').value = home || '~'; }
}
function clear() { $('items').replaceChildren(); $('more').hidden = true; keys = new Set(); tools = new Map(); partials = []; turn = null; }
function connect() {
  if (es) es.close();
  const me = es = new EventSource('api/sessions/' + encodeURIComponent(sid) + '/stream?limit=' + limit);
  const on = (n, f) => me.addEventListener(n, e => { if (es === me) f(JSON.parse(e.data)); });
  on('reset', d => {
    const box = $('msgs'), fromEnd = box.scrollHeight - box.scrollTop, keep = !stick;
    clear(); fresh = true; $('more').hidden = !d.more; d.items.forEach(add); drawState();
    if (keep) box.scrollTop = box.scrollHeight - fromEnd; else bottom();
  });
  on('items', d => { d.forEach(add); follow(); });
  on('state', d => {
    const was = live && live.busy; live = d.live ? d : null;
    if (fresh) { d.partial.forEach(p => delta(p)); fresh = false; }
    if (!d.busy) { partials.forEach(p => p.e.remove()); partials = []; waits = []; }
    if (d.live) { for (const k of PICKS) pick(k, d[k] || ''); limits(); }
    else if (d.error) live = { ...d, live: false };
    drawState(); follow(); if (was !== d.busy || d.perms.length) refresh();
  });
  on('delta', d => { delta(d); follow(); });
  on('blockend', d => partials.forEach(p => { if (p.mid === d.mid) p.done = true; }));
  on('ext', d => { ext = d; drawState(); follow(); });
  me.onopen = () => { if (es === me) $('net').hidden = true; };
  me.onerror = () => { if (es === me && !document.hidden) $('net').hidden = false; if (es === me && me.readyState === 2) { api('sessions').then(() => setTimeout(() => { if (es === me) connect(); }, 4000)).catch(x => { if (x.status !== 401) setTimeout(() => { if (es === me) connect(); }, 4000); }); } };
}
$('more').onclick = () => { limit += 400; stick = false; connect(); };

// ---------- messages ----------
function delta(d) {
  let p = partials.find(p => p.mid === d.mid && !p.done);
  if (!p) { p = { mid: d.mid, s: '', e: el('div', 'md') }; partials.push(p); $('items').append(p.e); }
  p.s += d.text;
  if (!p.raf) p.raf = requestAnimationFrame(() => { p.raf = 0; md(p.e, p.s); follow(); });
}
function hint(i) {
  if (!i || typeof i !== 'object') return '';
  const v = i.description || i.command || i.file_path || i.path || i.pattern || i.query || i.url || i.prompt || i.skill || '';
  return typeof v === 'string' ? v.split('\n')[0].slice(0, 200) : '';
}
function inputText(name, i) {
  if (!i || typeof i !== 'object') return String(i ?? '');
  if (name === 'Bash' && i.command) return i.command;
  if (name === 'Edit') return i.file_path + (i.replace_all ? ' (thay tất cả)' : '') + '\n\n--- cũ\n' + i.old_string + '\n\n+++ mới\n' + i.new_string;
  if (name === 'Write') return i.file_path + '\n\n' + i.content;
  return Object.entries(i).map(([k, v]) => k + ': ' + (typeof v === 'string' ? v : JSON.stringify(v, null, 2))).join('\n');
}
function bubble(text, files, cls) {
  const e = el('div', 'msg' + (cls ? ' ' + cls : ''));
  if (files.length) {
    const box = el('div', 'atts');
    for (const f of files) {
      const a = el('a', f.img ? 'pic' : 'file'); a.title = f.name;
      if (f.url && !f.url.startsWith('blob:')) { a.href = f.url; a.target = '_blank'; a.rel = 'noopener'; if (!f.img) a.download = f.name; }
      if (f.img) { const i = el('img'); i.alt = f.name; i.onload = follow; i.src = f.url; a.append(i); } else a.textContent = f.name;
      box.append(a);
    }
    e.append(box);
  }
  if (text) e.append(el('div', 'user', text));
  e.dataset.s = text.trim();
  return e;
}
function add(x) {
  if (keys.has(x.k)) return; keys.add(x.k);
  let e;
  if (x.t === 'user') {
    const i = waits.findIndex(w => w.s.trim() === x.text.trim()); if (i >= 0) { waits[i].e.remove(); waits.splice(i, 1); }
    e = bubble(x.text, (x.files || []).map(f => ({ name: f.name, url: 'api/files/' + f.id, img: f.img })));
  } else if (x.t === 'text') {
    const i = partials.findIndex(p => p.mid === x.mid); if (i >= 0) { cancelAnimationFrame(partials[i].raf); partials[i].e.remove(); partials.splice(i, 1); }
    e = el('div', 'md'); md(e, x.text);
  } else if (x.t === 'note') e = el('div', 'note', x.text);
  else if (x.t === 'thinking') { e = el('details'); e.append(el('summary', '', 'Suy nghĩ'), el('pre', '', x.text)); }
  else if (x.t === 'tool') {
    e = el('details'); const s = el('summary'); s.append(el('b', '', x.name), ' ' + hint(x.input));
    e.append(s, el('pre', '', inputText(x.name, x.input))); tools.set(x.id, e);
  } else if (x.t === 'result') {
    const d = tools.get(x.id); if (!d) return;
    if (x.error) d.classList.add('fail');
    if (x.text) d.append(el('pre', '', x.text));
    return;
  } else return;
  // Finished entries go above text that is still streaming and messages still waiting.
  const before = (partials[0] || waits[0] || {}).e;
  $('items').insertBefore(e, before && before.parentNode === $('items') ? before : null);
  if (x.t === 'user') {
    const raw = [x.text, ...(x.files || []).map(f => '[Đính kèm: ' + f.name + ']')].filter(Boolean).join('\n\n');
    e.append(copyBtn('Chép', () => raw)); asked(raw);
  } else if (x.t === 'text') answered(x.text, e);
  else if (x.t === 'tool' && turn) turn.cut = true;
}

// ---------- copying ----------
// navigator.clipboard only exists on HTTPS, so fall back to copying from a hidden field.
// Both paths must start inside the tap itself.
async function copy(text, btn) {
  let ok = false;
  if (navigator.clipboard && isSecureContext) ok = await navigator.clipboard.writeText(text).then(() => true, () => false);
  if (!ok) {
    const t = el('textarea', 'offscreen'), had = document.activeElement; t.value = text; t.readOnly = true;
    (document.querySelector('dialog[open]') || document.body).append(t);
    t.focus({ preventScroll: true }); t.setSelectionRange(0, text.length);
    try { ok = document.execCommand('copy'); } catch {}
    t.remove(); if (had && had.focus && !touch) had.focus({ preventScroll: true });
  }
  if (!ok) return toast('Trình duyệt không cho chép. Bạn hãy bôi đen rồi chép tay.');
  if (btn) { const s = btn.lastChild, was = btn.dataset.t = btn.dataset.t || s.textContent; s.textContent = 'Đã chép'; clearTimeout(btn.timer); btn.timer = setTimeout(() => s.textContent = was, 1600); }
}
function copyBtn(label, get) {
  const b = el('button', 'quiet cp'); b.type = 'button'; b.append($('copyAll').firstElementChild.cloneNode(true), el('span', '', label));
  b.onclick = () => copy(get(), b); return b;
}
// One question with Claude's closing reply. Remarks made between tool calls are left out.
let turn = null;
function asked(raw) { if (!turn || turn.e) { document.querySelector('.acts.cur')?.classList.remove('cur'); turn = { q: [], a: [] }; } turn.q.push(raw); }
function answered(raw, after) {
  if (!turn) turn = { q: [], a: [] };
  const t = turn; if (t.cut) { t.a = []; t.cut = false; } t.a.push(raw);
  if (!t.e) {
    document.querySelector('.acts.cur')?.classList.remove('cur');
    t.e = el('div', 'acts cur'); t.e.append(copyBtn('Chép trả lời', () => t.a.join('\n\n')));
    if (t.q.length) t.e.append(copyBtn('Chép hỏi và đáp', () => '## Bạn\n\n' + t.q.join('\n\n') + '\n\n## Claude\n\n' + t.a.join('\n\n')));
  }
  after.after(t.e);
}
$('copyAll').onclick = async () => {
  const url = 'api/sessions/' + sid + '/export', b = $('copyAll'); b.disabled = true;
  try {
    const r = await fetch(url); if (r.status === 401) return showLogin(); if (!r.ok) throw new Error('lỗi ' + r.status);
    const text = await r.text(), d = $('dlg'), n = (text.match(/^## Bạn$/gm) || []).length;
    $('dlgText').textContent = 'Cả đoạn chat: ' + n + ' lượt hỏi, ' + text.length.toLocaleString('vi-VN') + ' ký tự. Không gồm các lệnh Claude đã chạy.';
    const go = el('button', 'primary', 'Chép tất cả'), save = el('a', 'btn', 'Tải file .md'), no = el('button', 'quiet', 'Hủy');
    go.onclick = async () => { await copy(text, go); setTimeout(() => d.close(), 700); };
    save.href = url; save.download = ''; save.onclick = no.onclick = () => d.close();
    $('dlgBtns').replaceChildren(go, save, no); d.onclose = null; d.showModal();
  } catch (x) { toast('Không lấy được đoạn chat: ' + x.message); }
  finally { b.disabled = false; }
};

// Minimal Markdown. Builds DOM nodes only, so transcript text can never become markup.
function inline(p, s) {
  const re = /(`+)([\s\S]+?)\1|\*\*([\s\S]+?)\*\*|\[([^\]]+)\]\(([^)\s]+)\)|(https?:\/\/[^\s<>()]+[^\s<>().,;:!?'"])|(?<![\w*])\*([^*\s][^*]*?)\*(?![\w*])/g;
  let m, at = 0;
  while ((m = re.exec(s))) {
    p.append(s.slice(at, m.index)); at = re.lastIndex;
    if (m[1]) p.append(el('code', '', m[2]));
    else if (m[3]) { const b = el('strong'); inline(b, m[3]); p.append(b); }
    else if (m[4] || m[6]) {
      const u = m[5] || m[6];
      if (/^https?:\/\//i.test(u)) { const a = el('a'); a.href = u; a.target = '_blank'; a.rel = 'noopener noreferrer'; if (m[4]) inline(a, m[4]); else a.textContent = u; p.append(a); }
      else { const c = el('code', '', m[4]); c.title = u; p.append(c); }
    } else { const i = el('em'); inline(i, m[7]); p.append(i); }
    // recursion above uses its own regex object, so lastIndex here is untouched
  }
  p.append(s.slice(at));
}
function md(root, src) {
  root.replaceChildren();
  const L = src.split('\n'); let i = 0;
  const li = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/, special = /^\s*(```|~~~|#{1,6}\s|>|([-*_])\s*\2\s*\2[\s\2]*$)/;
  while (i < L.length) {
    const s = L[i]; let m;
    if (!s.trim()) { i++; continue; }
    if ((m = s.match(/^\s*(```+|~~~+)/))) {
      const buf = []; i++;
      while (i < L.length && !L[i].trim().startsWith(m[1])) buf.push(L[i++]);
      i++; const code = buf.join('\n'), pre = el('pre'), box = el('div', 'codebox'); pre.append(el('code', '', code)); box.append(pre, copyBtn('Chép', () => code)); root.append(box);
    } else if ((m = s.match(/^\s*(#{1,6})\s+(.*)$/))) { const h = el('h' + Math.min(4, m[1].length)); inline(h, m[2]); root.append(h); i++; }
    else if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(s)) { root.append(el('hr')); i++; }
    else if (/^\s*>/.test(s)) { const buf = []; while (i < L.length && /^\s*>/.test(L[i])) buf.push(L[i++].replace(/^\s*>\s?/, '')); const b = el('blockquote'); md(b, buf.join('\n')); root.append(b); }
    else if (s.includes('|') && i + 1 < L.length && L[i + 1].includes('-') && /^\s*\|?[\s:|-]+\|?\s*$/.test(L[i + 1])) {
      const cells = r => r.trim().replace(/^\||\|$/g, '').split(/(?<!\\)\|/).map(c => c.trim().replace(/\\\|/g, '|'));
      const t = el('table'), row = (r, tag) => { const tr = el('tr'); cells(r).forEach(c => { const d = el(tag); inline(d, c); tr.append(d); }); t.append(tr); };
      row(s, 'th'); i += 2; while (i < L.length && L[i].includes('|')) row(L[i++], 'td');
      const w = el('div', 'tbl'); w.append(t); root.append(w);
    } else if ((m = s.match(li))) {
      const stack = [];
      while (i < L.length) {
        const k = L[i].match(li);
        if (k) {
          const ind = k[1].length;
          while (stack.length > 1 && ind < stack[stack.length - 1].ind) stack.pop();
          if (!stack.length || ind > stack[stack.length - 1].ind + 1) {
            const l = el(/\d/.test(k[2]) ? 'ol' : 'ul'); if (/\d/.test(k[2])) l.start = parseInt(k[2]);
            (stack.length ? stack[stack.length - 1].l.lastChild : root).append(l); stack.push({ ind, l });
          }
          const it = el('li'); inline(it, k[3]); stack[stack.length - 1].l.append(it); i++;
        } else if (L[i].trim() && /^\s+/.test(L[i]) && !special.test(L[i])) { const it = stack[stack.length - 1].l.lastChild; it.append(el('br')); inline(it, L[i++].trim()); }
        else if (!L[i].trim() && i + 1 < L.length && li.test(L[i + 1])) i++;
        else break;
      }
    } else {
      const buf = [L[i++]];
      while (i < L.length && L[i].trim() && !special.test(L[i]) && !li.test(L[i])) buf.push(L[i++]);
      const p = el('p'); buf.forEach((b, n) => { if (n) p.append(el('br')); inline(p, b); }); root.append(p);
    }
  }
}

// ---------- state, permissions ----------
const PICKS = ['mode', 'model', 'effort'];
let catalog = [];
async function loadModels() {
  try { catalog = await api('models'); } catch { return; }  // the built-in options stay
  if (!catalog.length) return;
  const s = $('model'), was = s.value, opt = (m, t) => { const o = el('option', '', t || m.name); o.value = m.value; o.dataset.s = m.name; return o; };
  const def = catalog.find(m => !m.value), group = (label, l) => { const g = el('optgroup'); g.label = label; g.append(...l.map(m => opt(m))); return g; };
  s.replaceChildren(...(def ? [opt(def, 'Mặc định (' + def.name + ')')] : []),
    group('Mới nhất', catalog.filter(m => m.value && !m.older)), group('Phiên bản khác', catalog.filter(m => m.older)));
  pick('model', was);
}
// Selects a value even if the list no longer offers it (a retired model, say).
function pick(k, v) {
  const s = $(k); s.value = v;
  if (s.value !== v) { const o = el('option', '', v); o.value = v; o.dataset.s = v; s.append(o); s.value = v; }
}
// Greys out what the chosen model cannot do. Returns the settings that had to change with it.
function limits() {
  const m = catalog.find(m => m.value === $('model').value), out = {};
  for (const o of $('effort').options) o.disabled = !!m && !!o.value && !m.efforts.includes(o.value);
  const auto = $('mode').querySelector('[value=auto]'); auto.disabled = !!m && !m.auto;
  if ($('effort').selectedOptions[0]?.disabled) { $('effort').value = ''; out.effort = ''; }
  if (auto.disabled && $('mode').value === 'auto') { $('mode').value = 'default'; out.mode = 'default'; }
  return out;
}
function pills() { for (const k of PICKS) { const o = $(k).selectedOptions[0]; $(k).previousElementSibling.textContent = o ? o.dataset.s : ''; } }
// Model and effort are remembered per session; the permission mode deliberately is not.
function remember(id) { const p = store.get('prefs', {}); p[id] = { model: $('model').value, effort: $('effort').value }; store.set('prefs', p); }
function drawState() {
  pills(); $('copyAll').hidden = !sid; $('items').classList.toggle('busy', !!((live && live.live && live.busy) || (ext && ext.busy)));
  const on = live && live.live, tail = $('tail'), perms = on ? live.perms : [];
  $('stop').hidden = !(on && live.busy); $('closeBtn').hidden = !on;
  const b = $('banner'); b.hidden = !ext;
  if (ext) b.textContent = (ext.busy ? 'Đang chạy ở ' : 'Đang mở ở ') + where(ext.where) + '. Bạn đang xem trực tiếp; khi gửi tin, app sẽ hỏi cách tiếp tục.';
  [...tail.children].forEach(c => { if (!c.dataset.perm) c.remove(); });
  for (const [id, c] of cardEls) if (!perms.some(p => p.id === id)) { c.remove(); cardEls.delete(id); }
  for (const p of perms) if (!cardEls.has(p.id)) { const c = card(p); c.dataset.perm = p.id; cardEls.set(p.id, c); tail.append(c); }
  if (live && live.error) tail.append(el('div', 'oops', live.error));
  if (on && !live.busy && live.tasks) tail.append(el('div', 'working', live.tasks + ' tác vụ nền đang chạy'));
  buttons();
  if (((on && live.busy) || (ext && ext.busy)) && !perms.length) tail.append(el('div', 'working', 'Claude đang làm việc' + (on ? '. Bạn có thể đóng trang, việc vẫn chạy.' : '')));
}
const where = w => /vscode/.test(w) ? 'code-server' : w === 'cli' ? 'terminal' : w;
function card(p) {
  const c = el('div', 'card'), my = sid;
  const reply = async d => {
    c.querySelectorAll('button').forEach(b => b.disabled = true);
    try { await api('sessions/' + my + '/permission', { id: p.id, ...d }); }
    catch (x) { toast(x.message); c.querySelectorAll('button').forEach(b => b.disabled = false); }
  };
  const row = el('div', 'row'), btn = (t, f, cls) => { const b = el('button', cls, t); b.type = 'button'; b.onclick = f; row.append(b); };
  if (p.name === 'AskUserQuestion') {
    c.append(el('h3', '', 'Claude hỏi bạn'));
    const qs = p.input.questions || [], get = [];
    qs.forEach((q, n) => {
      const f = el('fieldset'); f.append(el('legend', '', q.question)); const ins = [];
      const line = (label, desc) => { const l = el('label'), i = el('input'), s = el('span', '', label); i.type = q.multiSelect ? 'checkbox' : 'radio'; i.name = p.id + n; if (desc) s.append(el('small', '', desc)); l.append(i, s); f.append(l); ins.push(i); return i; };
      (q.options || []).forEach(o => { line(o.label, o.description).value = o.label; if (o.preview) f.append(el('pre', '', o.preview)); });
      const oi = line('Khác'), t = el('input'); t.placeholder = 'Câu trả lời khác'; t.oninput = () => oi.checked = true; f.append(t); c.append(f);
      get.push(() => [q.question, ins.filter(i => i.checked).map(i => i === oi ? t.value.trim() : i.value).filter(Boolean).join(', ')]);
    });
    btn('Trả lời', () => { const a = get.map(g => g()); if (a.some(x => !x[1])) return toast('Hãy trả lời hết các câu hỏi'); reply({ decision: 'allow', answers: Object.fromEntries(a) }); }, 'primary');
    btn('Bỏ qua', () => reply({ decision: 'deny', message: 'Người dùng bỏ qua câu hỏi.' }));
  } else if (p.name === 'ExitPlanMode') {
    c.append(el('h3', '', 'Duyệt kế hoạch')); const m = el('div', 'md'); md(m, p.input.plan || inputText('', p.input)); c.append(m);
    btn('Duyệt, bắt đầu làm', () => reply({ decision: 'allow' }), 'primary');
    btn('Chưa, lập lại', () => reply({ decision: 'deny', message: $('text').value.trim() || 'Người dùng chưa duyệt kế hoạch, hãy tiếp tục lập kế hoạch.' }));
  } else {
    c.append(el('h3', '', p.title || 'Claude muốn dùng ' + p.name));
    if (p.desc) c.append(el('p', 'why', p.desc));
    if (p.reason) c.append(el('p', 'why', p.reason));
    c.append(el('pre', '', inputText(p.name, p.input)));
    btn('Cho phép', () => reply({ decision: 'allow' }), 'primary');
    btn('Từ chối', () => reply({ decision: 'deny' }));
    p.always.forEach((t, which) => btn('Cho phép, và từ nay ' + t, () => reply({ decision: 'always', which })));
  }
  c.append(row); return c;
}

// ---------- composer ----------
function ask(text, choices) {
  return new Promise(ok => {
    const d = $('dlg'); $('dlgText').textContent = text;
    $('dlgBtns').replaceChildren(...choices.map(([t, v, c]) => { const b = el('button', c, t); b.onclick = () => { d.onclose = null; d.close(); ok(v); }; return b; }));
    d.onclose = () => ok(null); d.showModal();
  });
}
function grow() { const t = $('text'); t.style.height = 'auto'; t.style.height = t.scrollHeight + 2 + 'px'; }
function buttons() { const l = picked[sid || 'new'] || []; $('send').hidden = !!(live && live.live && live.busy) && !$('text').value.trim() && !l.length; }
function draft() { const k = sid || 'new', v = $('text').value; if (v) drafts[k] = v; else delete drafts[k]; store.set('drafts', drafts); }
$('text').oninput = () => { grow(); draft(); buttons(); };
$('text').onkeydown = e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && !touch) { e.preventDefault(); $('composer').requestSubmit(); } };
$('composer').onsubmit = async e => {
  e.preventDefault();
  const from = sid, files = picked[from || 'new'] || [], text = $('text').value;
  if (!(text.trim() || files.length) || $('send').disabled) return;
  const d = { text, mode: $('mode').value, model: $('model').value, effort: $('effort').value };
  $('send').disabled = true;
  try {
    let j;
    d.files = await uploadAll(files);
    if (!from) j = await sendOnce('new', { ...d, cwd: $('dir').value });
    else try { j = await sendOnce('sessions/' + from + '/send', d); } catch (x) {
      if (x.status !== 409 || !x.info.where) throw x;
      const how = await ask('Session này đang mở ở ' + where(x.info.where) + '. Nếu cả hai nơi cùng ghi, lịch sử có thể bị rẽ nhánh.', [
        ['Tạo bản sao rồi chat tiếp (nên dùng)', 'fork', 'primary'], ['Vẫn chat vào session này', 'force'], ['Hủy', null, 'quiet']]);
      if (!how) return;
      j = await sendOnce('sessions/' + from + '/send', { ...d, how });
    }
    if (sid === from) remember(j.sid);
    delete drafts[from || 'new']; store.set('drafts', drafts); picked[from || 'new'] = [];
    if (sid === from) {
      $('text').value = ''; grow(); drawFiles(); if (touch) $('text').blur();
      if (j.sid !== sid) location.hash = j.sid;
      else if ([...$('items').querySelectorAll('.msg')].slice(-1).every(u => u.dataset.s !== text.trim())) { const w = { s: text, e: bubble(text, files.map(f => ({ name: f.name, url: f.url, img: !!f.url })), 'wait') }; waits.push(w); $('items').append(w.e); bottom(); }
    }
    refresh();
  } catch (x) { toast(x.message); }
  finally { $('send').disabled = false; drawFiles(); }
};

// ---------- attachments ----------
const VIEWABLE = ['image/png', 'image/jpeg', 'image/gif', 'image/webp'];
const size = n => n < 1024 ? n + ' B' : n < 1048576 ? (n / 1024 | 0) + ' KB' : (n / 1048576).toFixed(1) + ' MB';
// Claude cannot view very large images or formats such as HEIC, so convert those here.
async function prepare(f) {
  if (!f.type.startsWith('image/') || f.type === 'image/svg+xml') return f;
  try {
    const b = await createImageBitmap(f), k = Math.min(1, 2000 / Math.max(b.width, b.height));
    if (k === 1 && f.size < 3.6e6 && VIEWABLE.includes(f.type)) return f;
    const c = el('canvas'); c.width = Math.round(b.width * k); c.height = Math.round(b.height * k);
    const g = c.getContext('2d'); g.fillStyle = '#fff'; g.fillRect(0, 0, c.width, c.height); g.drawImage(b, 0, 0, c.width, c.height);
    const out = await new Promise(ok => c.toBlob(ok, 'image/jpeg', 0.88));
    return out ? new File([out], f.name.replace(/\.[^.]*$/, '') + '.jpg', { type: 'image/jpeg' }) : f;
  } catch { return f; }
}
async function attach(list) {
  const k = sid || 'new', mine = picked[k] = picked[k] || [];
  for (const raw of list) {
    if (mine.length >= 20) { toast('Tối đa 20 file mỗi tin nhắn'); break; }
    const f = await prepare(raw);
    if (f.size > 100 * 1048576) { toast(f.name + ' lớn hơn 100 MB'); continue; }
    mine.push({ file: f, name: f.name || 'file', url: VIEWABLE.includes(f.type) ? URL.createObjectURL(f) : null });
    drawFiles();
  }
}
function drawFiles() {
  const l = picked[sid || 'new'] || [], box = $('files'), busy = $('send').disabled; buttons();
  box.hidden = !l.length;
  box.replaceChildren(...l.map(f => {
    const c = el('div', 'chip');
    if (f.url) { const i = el('img'); i.src = f.url; i.alt = ''; c.append(i); }
    const t = el('div', 'n'); t.append(el('div', '', f.name), el('small', '', f.up && busy ? 'Đang tải lên…' : f.id ? 'Đã tải lên' : size(f.file.size))); c.append(t);
    const x = el('button', 'quiet', '×'); x.type = 'button'; x.disabled = busy; x.setAttribute('aria-label', 'Bỏ ' + f.name);
    x.onclick = () => { l.splice(l.indexOf(f), 1); drawFiles(); }; c.append(x);
    return c;
  }));
}
async function uploadAll(l) {
  for (const f of l) {
    if (f.id) continue;  // already uploaded by an attempt that failed later
    f.up = true; drawFiles();
    try {
      const r = await retry(() => fetch('api/upload', { method: 'POST', headers: { 'X-CW': '1', 'X-Name': encodeURIComponent(f.name), 'Content-Type': 'application/octet-stream' }, body: f.file }));
      const j = await r.json().catch(() => ({}));
      if (r.status === 401) showLogin();
      if (!r.ok) throw new Error(j.error || (r.status === 413 ? 'proxy từ chối vì file quá lớn' : 'lỗi ' + r.status));
      f.id = j.id;
    } catch (x) { throw new Error('Không tải lên được ' + f.name + ': ' + x.message); }
    finally { f.up = false; }
  }
  return l.map(f => f.id);
}
$('attach').onclick = () => $('pick').click();
$('pick').onchange = () => { const l = [...$('pick').files]; $('pick').value = ''; attach(l); };
$('text').onpaste = e => { const l = [...e.clipboardData.files]; if (l.length && !e.clipboardData.getData('text/plain')) { e.preventDefault(); attach(l); } };
const hasFiles = e => e.dataTransfer && [...e.dataTransfer.types].includes('Files') && !$('app').hidden;
addEventListener('dragover', e => { if (hasFiles(e)) { e.preventDefault(); $('drop').hidden = false; } });
addEventListener('dragleave', e => { if (!e.relatedTarget) $('drop').hidden = true; });
addEventListener('drop', e => { if (hasFiles(e)) { e.preventDefault(); $('drop').hidden = true; attach([...e.dataTransfer.files]); } });

// ---------- usage ----------
let use = { limits: [] };
const SPAN = { session: 5 * 3600e3, weekly: 7 * 86400e3 };
const label = l => l.kind === 'session' ? 'Phiên 5 giờ' : l.name ? 'Tuần, riêng ' + l.name : l.group === 'weekly' ? 'Tuần, mọi model' : l.kind;
const level = p => p >= 90 ? 'crit' : p >= 75 ? 'high' : '';
const clock = t => new Date(t).toLocaleString('vi-VN', Math.abs(t - Date.now()) < 20 * 3600e3 ? { hour: '2-digit', minute: '2-digit' } : { weekday: 'long', day: 'numeric', month: 'numeric', hour: '2-digit', minute: '2-digit' });
function until(t) { const m = Math.max(0, Math.round((t - Date.now()) / 6e4)), h = m / 60 | 0; return h >= 48 ? (h / 24 | 0) + ' ngày ' + h % 24 + ' giờ' : h ? h + ' giờ ' + m % 60 + ' phút' : m + ' phút'; }
const num = n => n < 1000 ? '' + n : n < 1e6 ? (n / 1e3).toLocaleString('vi-VN', { maximumFractionDigits: 1 }) + 'k' : (n / 1e6).toLocaleString('vi-VN', { maximumFractionDigits: 1 }) + 'M';
async function loadUsage(fresh) {
  try { use = await api('usage' + (fresh ? '?fresh=1' : '')); } catch { return; }
  const s = use.limits.find(l => l.kind === 'session'), w = use.limits.find(l => l.group === 'weekly' && !l.name);
  $('mini').textContent = s || w ? [s && 'Phiên ' + s.percent + '%', w && 'Tuần ' + w.percent + '%'].filter(Boolean).join(' · ') : 'Hạn mức';
  $('usageBtn').title = 'Đã dùng. Bấm để xem chi tiết';
  const top = [...use.limits].sort((a, b) => b.percent - a.percent)[0], low = $('low');
  low.hidden = !top || top.percent < 75;
  if (!low.hidden) { low.className = 'quiet ' + level(top.percent); low.textContent = label(top) + ': đã dùng ' + top.percent + '%' + (top.resets ? ', đặt lại sau ' + until(Date.parse(top.resets)) : ''); }
}
function meter(l) {
  const e = el('section', 'lim ' + level(l.percent)), h = el('div', 'lh'), bar = el('div', 'track'), fill = el('i'), end = l.resets && Date.parse(l.resets);
  h.append(el('b', '', label(l)), el('span', '', 'đã dùng ' + l.percent + '%'));
  fill.style.width = Math.min(100, l.percent) + '%'; bar.append(fill);
  bar.setAttribute('role', 'meter'); bar.setAttribute('aria-label', label(l)); bar.setAttribute('aria-valuenow', l.percent); bar.setAttribute('aria-valuemin', 0); bar.setAttribute('aria-valuemax', 100);
  e.append(h, bar);
  if (end) {
    e.append(el('p', '', 'Đặt lại sau ' + until(end) + ' (' + clock(end) + ')'));
    const span = SPAN[l.group], gone = span && Date.now() - (end - span), full = gone > 0 && l.percent && end - span + gone * 100 / l.percent;
    // Too early in a window, the pace says nothing.
    if (l.percent >= 100) e.append(el('p', 'pace', 'Đã hết hạn mức.'));
    else if (full && l.percent >= 10 && gone > span / 20 && full < end) e.append(el('p', 'pace', 'Nếu giữ tốc độ này, sẽ hết khoảng ' + clock(full) + ', trước khi đặt lại.'));
  }
  return e;
}
function grid(head, rows) {
  const t = el('table'), tr = (r, tag) => { const x = el('tr'); r.forEach(c => x.append(el(tag, '', c))); t.append(x); };
  tr([head, 'Vào mới', 'Đọc cache', 'Ra'], 'th'); rows.forEach(([n, v]) => tr([n, ...v.map(num)], 'td'));
  const w = el('div', 'tbl'); w.append(t); return w;
}
async function openUsage() {
  const d = $('usage'), b = $('uBody'), my = sid; if (!d.open) d.showModal();
  b.replaceChildren(el('p', 'why', 'Đang tải…'));
  await loadUsage(true); if (!d.open) return;
  const lim = el('div'); b.replaceChildren(lim);
  if (use.limits.length) lim.append(...use.limits.map(meter)); else lim.append(el('p', 'why', 'Chưa lấy được hạn mức từ Claude Code. Bạn thử mở lại sau ít phút.'));
  const more = el('p', 'why', 'Đang đếm token…'); b.append(more);
  const s = use.limits.find(l => l.kind === 'session'), w = use.limits.find(l => l.group === 'weekly' && l.resets), now = Date.now(), day = new Date(); day.setHours(0, 0, 0, 0);
  const since = [s && s.resets ? Date.parse(s.resets) - SPAN.session : now - SPAN.session, +day, w ? Date.parse(w.resets) - SPAN.weekly : now - SPAN.weekly];
  try {
    const t = await api('tokens?since=' + since.map(x => x / 1000).join() + (my ? '&sid=' + my : ''));
    const names = {}; catalog.forEach(m => { if (m.id) names[m.id] = m.name; });
    more.remove();
    b.append(el('h3', '', 'Token đã dùng trên máy này'), grid('', [...(t.session ? [['Session đang mở', t.session]] : []), ['Phiên 5 giờ', t.windows[0]], ['Hôm nay', t.windows[1]], ['Tuần này', t.windows[2]]]));
    if (t.context) b.append(el('p', 'why', 'Ngữ cảnh session đang mở: ' + num(t.context.used) + (t.context.max ? ' / ' + num(t.context.max) + ' token (' + Math.round(t.context.used * 100 / t.context.max) + '%)' : ' token')));
    const ms = Object.entries(t.models).sort((a, b) => b[1][2] - a[1][2]);
    if (ms.length) b.append(el('h3', '', 'Tuần này theo model'), grid('', ms.map(([m, v]) => [names[m] || m.replace(/^claude-/, ''), v])));
    b.append(el('p', 'why', 'Hạn mức tính cho cả tài khoản, gồm cả claude.ai và máy khác. Token chỉ đếm Claude Code trên máy này, nên hai số không quy đổi trực tiếp được.'));
  } catch (x) { more.textContent = 'Không đếm được token: ' + x.message; }
}
$('usageBtn').onclick = $('low').onclick = openUsage;
$('uClose').onclick = () => $('usage').close();
$('usage').onclick = e => { if (e.target === $('usage')) $('usage').close(); };

// ---------- Claude account ----------
let acct = null;
async function loadAccount() {
  try { acct = await api('account'); } catch { return; }
  $('acctDot').hidden = acct.loggedIn;
  $('acctBtn').title = acct.loggedIn ? 'Claude: ' + (acct.email || 'đã đăng nhập') : 'Claude chưa đăng nhập';
}
const line = (t, cls) => el('p', cls || 'why', t);
function button(t, f, cls) { const b = el('button', cls, t); b.type = 'button'; b.onclick = f; return b; }
function drawAccount() {
  const b = $('aBody'), a = acct; b.replaceChildren(el('h3', '', 'Tài khoản Claude'));
  if (!a) return b.append(line('Không đọc được trạng thái đăng nhập của Claude Code.'), button('Thử lại', openAccount));
  if (a.login) return drawLogin(a.login);
  if (a.loggedIn) {
    b.append(line(a.email || 'Đã đăng nhập', 'who'), line([a.plan && 'Gói ' + a.plan, a.org].filter(Boolean).join(' · ') || 'Đăng nhập bằng ' + a.method));
    b.append(line('Đây là phiên đăng nhập của Claude Code trên máy chủ, dùng chung với VS Code và terminal. Đổi hoặc đăng xuất ở đây thì những nơi đó cũng đổi theo.'));
  } else b.append(line('Chưa đăng nhập', 'who'), line('Đăng nhập ở đây hoặc trong VS Code, terminal trên máy chủ đều được, vì tất cả dùng chung một phiên.'));
  if (a.override) return b.append(line('Máy chủ đang đặt biến ' + a.override + ', biến này được ưu tiên hơn đăng nhập. Muốn đổi tài khoản ở đây thì gỡ biến đó rồi khởi động lại app.'));
  const row = el('div', 'row'); b.append(row);
  row.append(button(a.loggedIn ? 'Đổi tài khoản' : 'Đăng nhập Claude', startLogin, 'primary'));
  if (a.loggedIn) row.append(button('Đăng xuất Claude', claudeLogout));
}
async function openAccount() {
  if (!$('acct').open) $('acct').showModal();
  $('aBody').replaceChildren(line('Đang tải…'));
  acct = null; await loadAccount(); drawAccount();
}
const running = () => acct && acct.working ? acct.working + ' session đang chạy trên web' : '';
async function startLogin(e) {
  const b = e && e.currentTarget; if (b) { b.disabled = true; b.textContent = 'Đang lấy link…'; }
  try { acct.login = await api('account/login', {}); } catch (x) { toast(x.message); }
  drawAccount();
}
function drawLogin(l) {
  const b = $('aBody'), one = el('div', 'step'), two = el('form', 'step'), row = el('div', 'row'), open = el('a', 'btn primary', 'Mở trang đăng nhập');
  open.href = l.url; open.target = '_blank'; open.rel = 'noopener noreferrer';
  const cp = copyBtn('Chép link', () => l.url); cp.className = 'cp'; row.append(open, cp);
  one.append(el('b', '', '1. Đăng nhập trên trang của Claude'), line('Mở link ở đây, hoặc chép sang máy khác. Link dùng tài khoản claude.ai đang có trong trình duyệt đó; muốn tài khoản khác thì mở bằng cửa sổ ẩn danh.'), row);
  const i = el('input'), lab = el('label', '', ''), msg = line('', 'err'), go = el('button', 'primary', 'Hoàn tất đăng nhập');
  i.id = 'code'; lab.htmlFor = 'code'; lab.append(el('b', '', '2. Dán mã nhận được')); i.autocomplete = 'off'; i.autocapitalize = 'off'; i.spellcheck = false; i.required = true; i.placeholder = 'Mã dài, có dấu # ở giữa'; msg.setAttribute('role', 'alert');
  two.append(lab, i, msg, go);
  if (running()) two.append(line(running() + ' sẽ làm nốt bằng tài khoản cũ. Tin nhắn sau đó dùng tài khoản mới.'));
  two.onsubmit = async e => {
    e.preventDefault(); go.disabled = true; go.textContent = 'Đang kiểm tra…'; msg.textContent = '';
    try {
      await api('account/code', { id: l.id, code: i.value }); i.value = '';
      await loadAccount(); drawAccount(); toast('Đã đăng nhập' + (acct && acct.email ? ': ' + acct.email : '')); loadModels(); loadUsage(true); refresh();
    } catch (x) {
      msg.textContent = x.message; go.disabled = false; go.textContent = 'Hoàn tất đăng nhập';
      if (x.info && !x.info.again) { go.remove(); i.disabled = true; two.append(button('Lấy link mới', startLogin, 'primary')); }
    }
  };
  b.append(one, two, button('Hủy, giữ như cũ', async () => { try { await api('account/cancel', {}); } catch {} openAccount(); }, 'quiet'));
}
async function claudeLogout() {
  const b = $('aBody'), row = el('div', 'row'), more = [running() && running() + ' có thể bị lỗi giữa chừng.', acct.elsewhere && acct.elsewhere + ' session đang mở ở VS Code hoặc terminal cũng mất đăng nhập.'].filter(Boolean).join(' ');
  row.append(button('Đăng xuất Claude', async e => {
    e.currentTarget.disabled = true;
    try { await api('account/logout', {}); toast('Đã đăng xuất Claude'); refresh(); } catch (x) { toast(x.message); }
    use = { limits: [] }; $('mini').textContent = 'Hạn mức'; $('low').hidden = true; openAccount();
  }, 'primary'), button('Hủy', drawAccount));
  b.replaceChildren(el('h3', '', 'Đăng xuất Claude trên máy chủ?'), line('Claude sẽ không trả lời được ở web, VS Code và terminal cho tới khi có người đăng nhập lại. Lịch sử chat vẫn còn.'), ...(more ? [line(more, 'err')] : []), row);
}
$('acctBtn').onclick = openAccount;
$('aClose').onclick = () => $('acct').close();
$('acct').onclick = e => { if (e.target === $('acct')) $('acct').close(); };

$('stop').onclick = () => api('sessions/' + sid + '/interrupt', {}).catch(x => toast(x.message));
$('closeBtn').onclick = async () => {
  if (!await ask((live && (live.busy || live.tasks) ? 'Claude đang chạy, kết thúc sẽ dừng việc đang làm. ' : '') + 'Kết thúc tiến trình Claude của session này? Lịch sử vẫn còn, gửi tin mới là chạy tiếp. Nếu chỉ muốn rời đi, bạn cứ đóng trang.', [['Kết thúc', true, 'primary'], ['Hủy', null, 'quiet']])) return;
  api('sessions/' + sid + '/close', {}).then(refresh).catch(x => toast(x.message));
};
for (const k of PICKS) $(k).onchange = () => { const more = limits(); pills(); remember(sid || 'new'); if (live && live.live) api('sessions/' + sid + '/settings', { [k]: $(k).value, ...more }).catch(x => { toast(x.message); if (live) for (const j of PICKS) pick(j, live[j] || ''); limits(); pills(); }); };
$('newBtn').onclick = $('newTop').onclick = () => { location.hash = 'new'; if (small.matches) nav(false); if (!touch) $('text').focus(); };
let dirT; $('dir').oninput = () => { clearTimeout(dirT); dirT = setTimeout(async () => { try { const l = await api('dirs?path=' + encodeURIComponent($('dir').value)); $('dirs').replaceChildren(...l.map(p => { const o = el('option'); o.value = p; return o; })); } catch {} }, 200); };

// ---------- scrolling ----------
function bottom() { stick = true; const m = $('msgs'); m.scrollTop = m.scrollHeight; }
function follow() { if (stick) bottom(); else $('down').hidden = false; }
$('msgs').onscroll = () => { const m = $('msgs'); stick = m.scrollHeight - m.scrollTop - m.clientHeight < 80; $('down').hidden = stick; };
$('down').onclick = bottom;

let hooked = false, usedAt = 0;
async function boot() {
  try { const j = await api('sessions'); rows = j.sessions; home = j.home; } catch (x) { if (x.status !== 401) { toast(x.message); setTimeout(boot, 4000); } return; }
  $('login').hidden = true; $('app').hidden = false;
  if (!hooked) { hooked = true; addEventListener('hashchange', route); let away = 0; const wake = () => { if (!timer) return; refresh(); if (sid && Date.now() - away > 3000) connect(); };
    document.addEventListener('visibilitychange', () => { if (document.hidden) away = Date.now(); else wake(); });
    addEventListener('pageshow', e => { if (e.persisted) { away = 0; wake(); } }); addEventListener('online', () => { away = 0; wake(); }); }
  nav(small.matches ? !location.hash.slice(1) : store.get('nav', true));
  await loadModels();
  route(); clearInterval(timer); timer = setInterval(() => { if (!document.hidden) { refresh(); if (Date.now() - usedAt > 150000) { usedAt = Date.now(); loadUsage(); loadAccount(); } } }, 5000);
  usedAt = Date.now(); loadUsage(); loadAccount();
}
boot();
