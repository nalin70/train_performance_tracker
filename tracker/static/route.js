// Home page: find trains between two stations (RailRadar timetable + RailRadar averages).
(() => {
  const { esc, dur, delay, days, when, quotaLeft, cost, alert, api, post, busy, stationInput, stationCode, setStation } = window.TP;
  const $ = s => document.querySelector(s);
  let state = null;

  const arrivalWithDelay = (hhmm, mins, baseDay) => {
    if (!hhmm || mins == null) return null;
    const [h, m] = hhmm.split(':').map(Number);
    const t = h * 60 + m + mins, d = Math.floor(t / 1440) + baseDay;
    return String(Math.floor(t / 60) % 24).padStart(2, '0') + ':' + String(t % 60).padStart(2, '0')
      + (d ? '<span class="plus">+' + d + 'd</span>' : '');
  };

  function card(t, i) {
    const a = t.average, nextDay = (t.to.day || 1) - (t.from.day || 1);
    const action = t.tracked
      ? '<span class="badge badge-ok">✓ Tracked</span>'
      : '<button class="btn btn-secondary btn-sm" data-track="' + i + '">Track</button>';
    let facts;
    if (!a) {
      facts = '<button class="btn btn-ghost btn-sm" data-load="' + i + '">Load RailRadar average ' + cost(1) + '</button>';
    } else if (a.error) {
      facts = '<span class="faint small">Average unavailable: ' + esc(a.code || '') + ' ' + esc(a.error) + '</span>';
    } else {
      const fact = (k, v) => '<div><span class="k">' + k + '</span><span class="v">' + v + '</span></div>';
      facts = fact('Avg. late leaving', delay(a.departureDelayAtFrom))
        + fact('Avg. late arriving', delay(a.arrivalDelayAtTo))
        + fact('Arrives ≈', arrivalWithDelay(t.to.arrival, a.arrivalDelayAtTo, nextDay) || '–')
        + fact('Punctual', a.punctualityPercentage == null ? '–' : esc(a.punctualityPercentage) + '%');
    }
    return '<article class="train-card">'
      + '<div class="top"><div>'
      + '<a class="name" href="/train/' + encodeURIComponent(t.number) + '"><span class="no">' + esc(t.number) + '</span>' + esc(t.name) + '</a>'
      + '<div class="meta">' + esc(t.type || '') + ' · ' + days(t.runDays)
      + ' · <a href="/search?train=' + encodeURIComponent(t.number) + '">live status</a></div>'
      + '</div>' + action + '</div>'
      + '<div class="journey">'
      + '<div><div class="t">' + esc(t.from.departure) + '</div><div class="stn">' + esc(t.from.code) + '</div></div>'
      + '<div class="line"><span class="dur">' + dur(t.duration) + '</span></div>'
      + '<div style="text-align:right"><div class="t">' + esc(t.to.arrival) + (nextDay ? '<span class="plus">+' + nextDay + 'd</span>' : '')
      + '</div><div class="stn">' + esc(t.to.code) + '</div></div>'
      + '</div>'
      + '<div class="facts">' + facts + '</div>'
      + '</article>';
  }

  function render() {
    const r = state, out = $('#out');
    if (!r.ok) { out.innerHTML = alert('error', '<b>' + esc(r.error_code || 'Error') + '</b> ' + esc(r.error)); return; }
    if (!r.trains.length) {
      const name = s => esc(s.name || s.code);
      const alts = (side, label) => {
        const a = (r.alternatives || {})[side];
        if (!a || !a.stations.length) return '';
        return '<p class="small" style="margin-top:12px">' + label + ' ' + esc(a.city) + ':</p><div class="form-row">'
          + a.stations.map(s => '<button class="btn btn-ghost btn-sm" data-alt="' + side + '" data-code="' + esc(s.code)
            + '" data-name="' + esc(s.name) + '">' + esc(s.name) + ' <span class="faint">' + esc(s.code) + '</span></button>').join('')
          + '</div>';
      };
      const hints = alts('to', 'Try another station in') + alts('from', 'Or leave from another station in');
      out.innerHTML = '<div class="card empty"><h3>No direct trains between ' + name(r.from) + ' and ' + name(r.to) + '</h3>'
        + '<p class="small">RailRadar only lists trains that stop at both of these exact stations. A city often has several big'
        + ' stations, and trains may use a different one.</p>' + hints
        + (hints ? '<p class="faint small" style="margin-top:8px">A new search costs ' + cost(1) + ' plus 1 per train found.</p>' : '')
        + '</div><div class="toolbar"><span>' + (r.requestsSpent ? r.requestsSpent + ' request(s) used' : 'From stored data (0 requests)')
        + ' · list fetched ' + esc(when(r.fetchedAt)) + ' IST</span>'
        + '<button class="btn btn-secondary btn-sm" id="refreshlist">Refresh list ' + cost(1) + '</button></div>';
      return;
    }
    const left = quotaLeft(r.quota);
    out.innerHTML = '<h2>' + esc(r.from.name || r.from.code) + ' → ' + esc(r.to.name || r.to.code)
      + ' <span class="faint">· ' + r.trains.length + ' train' + (r.trains.length > 1 ? 's' : '') + '</span></h2>'
      + '<div id="msg"></div>'
      + '<div class="results">' + r.trains.map(card).join('') + '</div>'
      + '<div class="toolbar">'
      + '<span>Timetable at your two stations. "Avg." and "Punctual" are RailRadar averages, not our data.</span></div>'
      + '<div class="toolbar"><span>' + (r.requestsSpent ? r.requestsSpent + ' request(s) used' : 'From stored data (0 requests)')
      + ' · list fetched ' + esc(when(r.fetchedAt)) + ' IST' + (left ? ' · ' + esc(left) + ' left this month' : '') + '</span>'
      + '<button class="btn btn-secondary btn-sm" id="refreshlist">Refresh list ' + cost(1) + '</button></div>';
  }

  async function search(refresh, btn) {
    const from = await stationCode($('#from')), to = await stationCode($('#to'));
    if (!from || !to) {
      $('#out').innerHTML = alert('warn', 'Pick a station from the suggestions for ' + (!from ? '<b>From</b>' : '<b>To</b>') + '.');
      return;
    }
    history.replaceState(null, '', '?from=' + from + '&to=' + to);
    if (!refresh) $('#out').innerHTML = '<p class="faint">Searching…</p>';
    const run = async () => {
      const r = await api('/api/route?from=' + encodeURIComponent(from) + '&to=' + encodeURIComponent(to) + (refresh ? '&refresh=1' : ''));
      if (refresh && !r.ok && state && state.ok) {
        render();
        $('#msg').innerHTML = alert('warn', 'Refresh failed, still showing the stored list. ' + esc(r.error_code || '') + ' ' + esc(r.error));
        return;
      }
      state = r; render();
      if (r.ok) {   // show station names in the fields once we know them
        if (r.from && r.from.name) setStation($('#from'), r.from.code || from, r.from.name);
        if (r.to && r.to.name) setStation($('#to'), r.to.code || to, r.to.name);
      }
    };
    try { btn ? await busy(btn, run) : await run(); }
    catch (err) { $('#out').innerHTML = alert('error', 'Could not reach the local server: ' + esc(err)); }
  }

  $('#f').addEventListener('submit', e => { e.preventDefault(); search(false, $('#go')); });

  $('#out').addEventListener('click', async e => {
    const btn = e.target.closest('button');
    if (!btn) return;
    if (btn.id === 'refreshlist') return search(true, btn);
    if (btn.dataset.alt) {   // try a nearby station from the "no direct trains" card
      setStation($(btn.dataset.alt === 'to' ? '#to' : '#from'), btn.dataset.code, btn.dataset.name);
      return search(false, btn);
    }
    if (btn.dataset.load) {
      const t = state.trains[+btn.dataset.load];
      await busy(btn, async () => {
        t.average = await api('/api/average?train=' + encodeURIComponent(t.number) + '&from=' + state.from.code + '&to=' + state.to.code);
      });
      render();
    }
    if (btn.dataset.track) {
      const t = state.trains[+btn.dataset.track];
      const r = await busy(btn, () => post('/api/track', { train: t.number, from: state.from.code, to: state.to.code }));
      if (r.ok) {
        t.tracked = true; render();
        $('#msg').innerHTML = alert('ok', 'Now tracking <b>' + esc(r.train.train_no) + ' ' + esc(r.train.name) + '</b> at '
          + r.train.stations.map(s => esc(s.name)).join(' → ') + '.' + (r.removedPlaceholders.length ? ' Removed the example trains.' : ''));
      } else {
        $('#msg').innerHTML = alert('error', '<b>Could not track:</b> ' + esc(r.error));
      }
    }
  });

  stationInput($('#from'));
  stationInput($('#to'));
  // Picking "From" moves on to "To"; picking "To" with both filled starts the search.
  $('#from').addEventListener('station-chosen', () => { if (!$('#to').dataset.code) $('#to').focus(); });
  $('#to').addEventListener('station-chosen', () => { if ($('#from').dataset.code) search(false, $('#go')); });

  $('#swap').addEventListener('click', () => {
    const f = $('#from'), t = $('#to');
    [f.value, t.value] = [t.value, f.value];
    const [fc, tc] = [f.dataset.code, t.dataset.code];
    if (tc) f.dataset.code = tc; else delete f.dataset.code;
    if (fc) t.dataset.code = fc; else delete t.dataset.code;
  });

  const init = new URLSearchParams(location.search);
  if (init.get('from') && init.get('to')) {
    setStation($('#from'), init.get('from').toUpperCase()); setStation($('#to'), init.get('to').toUpperCase()); search(false);
  }
})();
