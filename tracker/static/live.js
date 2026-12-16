// Live status page: one run of one train, stored after the first fetch.
(() => {
  const { esc, delay, hm, when, quotaLeft, cost, alert, api, busy } = window.TP;
  const $ = s => document.querySelector(s);
  let last = null;

  function render(res) {
    last = res;
    const out = $('#out');
    if (!res.ok) { out.innerHTML = alert('error', '<b>' + esc(res.error_code || 'Error') + '</b> ' + esc(res.error)); return; }
    const d = (res.body && res.body.data) || {}, cur = d.currentLocation || {};
    const route = (d.route || []).filter(s => $('#all').checked || s.isHalt);
    const rows = route.map(s =>
      '<tr><td class="primary" data-label="Station"><b>' + esc(s.stationName) + '</b><span class="code-tag">' + esc(s.stationCode) + '</span>'
      + (s.platform ? '<span class="sub">Platform ' + esc(s.platform) + '</span>' : '') + '</td>'
      + '<td class="num" data-label="Sched. arr">' + hm(s.scheduledArrival) + '</td>'
      + '<td class="num" data-label="Actual arr">' + hm(s.actualArrival) + '</td>'
      + '<td class="num" data-label="Arr. delay">' + (s.delayArrival == null ? '' : delay(s.delayArrival)) + '</td>'
      + '<td class="num" data-label="Sched. dep">' + hm(s.scheduledDeparture) + '</td>'
      + '<td class="num" data-label="Actual dep">' + hm(s.actualDeparture) + '</td>'
      + '<td class="num" data-label="Dep. delay">' + (s.delayDeparture == null ? '' : delay(s.delayDeparture)) + '</td>'
      + '<td data-label="Status"><span class="badge">' + esc(s.status || '') + '</span></td></tr>').join('');
    const left = quotaLeft(res.quota);
    const chips = [
      'Journey from ' + esc(d.startDate),
      esc(d.status || ''),
      d.delayMinutes != null ? delay(d.delayMinutes) + ' late now' : '',
      cur.stationName ? 'near ' + esc(cur.stationName) : '',
    ].filter(Boolean).map(c => '<span class="chip">' + c + '</span>').join('');
    out.innerHTML = '<h2><a href="/train/' + encodeURIComponent(d.trainNumber || '') + '">' + esc(d.trainNumber) + ' ' + esc(d.trainName) + '</a></h2>'
      + '<div class="chips">' + chips + '</div>'
      + '<div class="toolbar"><span>' + (res.cached ? 'Stored copy from ' : 'Fetched ') + esc(when(res.fetchedAt)) + ' IST'
      + (left ? ' · ' + esc(left) + ' requests left' : '') + '</span>'
      + '<button class="btn btn-secondary btn-sm" id="refresh">Refresh ' + cost(1) + '</button></div>'
      + '<div id="msg"></div>'
      + ((d.exceptions || []).length ? alert('warn', '<b>Exceptions for this run</b><pre>' + esc(JSON.stringify(d.exceptions, null, 2)) + '</pre>') : '')
      + '<div class="table-wrap"><table class="stack"><thead><tr><th>Station</th><th class="num">Sched. arr</th><th class="num">Actual arr</th>'
      + '<th class="num">Arr. delay</th><th class="num">Sched. dep</th><th class="num">Actual dep</th><th class="num">Dep. delay</th><th>Status</th></tr></thead>'
      + '<tbody>' + (rows || '<tr><td colspan="8" class="faint">No stations in the response.</td></tr>') + '</tbody></table></div>'
      + '<details style="margin-top:16px"><summary>Raw response</summary><pre class="raw">' + esc(JSON.stringify(res.body, null, 2)) + '</pre></details>';
  }

  async function load(refresh, btn) {
    const params = new URLSearchParams({ train: $('#train').value.trim() });
    if ($('#date').value) params.set('date', $('#date').value);
    history.replaceState(null, '', '?' + params);
    if (refresh) params.set('refresh', '1'); else $('#out').innerHTML = '<p class="faint">Loading…</p>';
    const run = async () => {
      const r = await api('/api/live?' + params);
      if (refresh && !r.ok && last && last.ok) {
        render(last);
        $('#msg').innerHTML = alert('warn', 'Refresh failed, still showing the stored copy. ' + esc(r.error_code || '') + ' ' + esc(r.error));
      } else render(r);
    };
    try { btn ? await busy(btn, run) : await run(); }
    catch (err) { $('#out').innerHTML = alert('error', 'Could not reach the local server: ' + esc(err)); }
  }

  $('#f').addEventListener('submit', e => { e.preventDefault(); load(false, $('#go')); });
  $('#out').addEventListener('click', e => { const b = e.target.closest('#refresh'); if (b) load(true, b); });
  $('#all').addEventListener('change', () => last && render(last));
  const init = new URLSearchParams(location.search);
  if (init.get('train')) { $('#train').value = init.get('train'); $('#date').value = init.get('date') || ''; load(false); }
})();
