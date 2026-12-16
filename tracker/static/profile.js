// Train profile: stored current run, refresh buttons, track button.
(() => {
  const { esc, delay, hm, when, alert, api, post, busy } = window.TP;
  const train = document.getElementById('profile').dataset.train;
  const out = document.getElementById('liveout'), btn = document.getElementById('live');

  function renderLive(r) {
    document.getElementById('liveage').textContent = 'As of ' + when(r.fetchedAt) + ' IST';
    btn.firstChild.textContent = 'Refresh current run ';
    const d = r.body.data || {}, cur = d.currentLocation || {};
    const rows = (d.route || []).filter(s => s.isHalt).map(s =>
      '<tr><td class="primary" data-label="Station"><b>' + esc(s.stationName) + '</b><span class="code-tag">' + esc(s.stationCode) + '</span></td>'
      + '<td class="num" data-label="Sched. arr">' + hm(s.scheduledArrival) + '</td>'
      + '<td class="num" data-label="Actual arr">' + hm(s.actualArrival) + '</td>'
      + '<td class="num" data-label="Arr. delay">' + (s.delayArrival == null ? '' : delay(s.delayArrival)) + '</td>'
      + '<td class="num" data-label="Sched. dep">' + hm(s.scheduledDeparture) + '</td>'
      + '<td class="num" data-label="Actual dep">' + hm(s.actualDeparture) + '</td>'
      + '<td class="num" data-label="Dep. delay">' + (s.delayDeparture == null ? '' : delay(s.delayDeparture)) + '</td>'
      + '<td data-label="Status"><span class="badge">' + esc(s.status || '') + '</span></td></tr>').join('');
    const chips = ['Journey from ' + esc(d.startDate), esc(d.status || ''),
      d.delayMinutes != null ? delay(d.delayMinutes) + ' late' : '', cur.stationName ? 'near ' + esc(cur.stationName) : '']
      .filter(Boolean).map(c => '<span class="chip">' + c + '</span>').join('');
    out.innerHTML = '<div class="chips" style="margin:0 0 12px">' + chips + '</div>'
      + ((d.exceptions || []).length ? alert('warn', '<b>Exceptions</b><pre>' + esc(JSON.stringify(d.exceptions, null, 2)) + '</pre>') : '')
      + '<div class="table-wrap"><table class="stack"><thead><tr><th>Station</th><th class="num">Sched. arr</th><th class="num">Actual arr</th>'
      + '<th class="num">Arr. delay</th><th class="num">Sched. dep</th><th class="num">Actual dep</th><th class="num">Dep. delay</th><th>Status</th></tr></thead>'
      + '<tbody>' + rows + '</tbody></table></div>';
  }

  const stored = document.getElementById('stored-live');
  if (stored) renderLive(JSON.parse(stored.textContent));

  btn.addEventListener('click', async () => {
    const r = await busy(btn, () => api('/api/live?refresh=1&train=' + encodeURIComponent(train)));
    if (r.ok) renderLive(r);
    else out.insertAdjacentHTML('afterbegin', alert('warn', '<b>' + esc(r.error_code || 'Error') + '</b> ' + esc(r.error)
      + (stored ? ' Still showing the stored copy.' : '')));
  });

  const rt = document.getElementById('refresh-train');
  rt.addEventListener('click', async () => {
    const r = await busy(rt, () => post('/api/refresh', { train }));
    if (r.ok) location.reload();
    else rt.closest('.toolbar').insertAdjacentHTML('afterend', alert('warn', 'Refresh failed: ' + esc(r.error_code || '') + ' ' + esc(r.error)));
  });

  const tb = document.getElementById('track');
  if (tb) tb.addEventListener('click', async () => {
    const r = await busy(tb, () => post('/api/track', { train, from: tb.dataset.from, to: tb.dataset.to }));
    if (r.ok) location.reload();
    else tb.closest('.profile-head').insertAdjacentHTML('afterend', alert('error', '<b>Could not track:</b> ' + esc(r.error)));
  });
})();
