// Shared helpers for the local-server pages. Exposed as window.TP.
(() => {
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const dur = m => {
    if (m == null || m === '') return '–';
    const h = Math.floor(Math.abs(m) / 60), mm = Math.abs(m) % 60;
    return h ? (h + 'h' + (mm ? ' ' + mm + 'm' : '')) : mm + 'm';
  };
  const late = m => m == null || m === '' ? '–' : m < 0 ? dur(m) + ' early' : m === 0 ? 'on time' : dur(m);
  const dclass = m => m == null || m === '' ? '' : m <= 15 ? 'ok' : m <= 60 ? 'warn' : 'bad';
  const delay = m => '<span class="' + dclass(m) + '">' + late(m) + '</span>';
  const hm = iso => { const m = String(iso || '').match(/T(\d\d:\d\d)/); return m ? m[1] : ''; };
  const when = ts => ts ? String(ts).slice(0, 16) : 'never';
  const days = d => !d || d.length === 7 ? 'Daily' : d.map(x => x[0].toUpperCase() + x.slice(1, 3)).join(' ');
  const quotaLeft = q => { const k = Object.keys(q || {}).find(k => /remaining-month/i.test(k)); return k ? q[k] : null; };
  const cost = n => '<span class="cost">' + n + ' req</span>';
  const alert = (kind, html) => '<div class="alert' + (kind ? ' alert-' + kind : '') + '">' + html + '</div>';

  // All API calls carry X-Tracker so other websites can't spend the quota. On a hosted site the owner
  // runs localStorage.adminToken = '...' once in the browser console so Track works for them.
  async function api(url, opts = {}) {
    const admin = localStorage.getItem('adminToken');
    const headers = { 'X-Tracker': '1', ...(admin ? { 'X-Admin-Token': admin } : {}), ...(opts.headers || {}) };
    const res = await fetch(url, { ...opts, headers });
    return res.json();
  }
  const post = (url, body) => api(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

  // Mark a button busy (spinner) while an async action runs.
  async function busy(btn, fn) {
    btn.disabled = true; btn.setAttribute('aria-busy', 'true');
    try { return await fn(); } finally { btn.disabled = false; btn.removeAttribute('aria-busy'); }
  }

  window.TP = { esc, dur, late, dclass, delay, hm, when, days, quotaLeft, cost, alert, api, post, busy };
})();
