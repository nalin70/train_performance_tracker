// Station autocomplete. Suggestions come from our server's stored station list, so typing costs no API requests.
// Usage: TP.stationInput(inputElement). The chosen code is kept in input.dataset.code; TP.stationCode(input) reads it.
(() => {
  const { esc, api } = window.TP;
  const CODE_RE = /^[A-Za-z]{1,6}$/;

  function highlight(text, q) {
    const i = text.toLowerCase().indexOf(q.toLowerCase());
    if (!q || i < 0) return esc(text);
    return esc(text.slice(0, i)) + '<mark>' + esc(text.slice(i, i + q.length)) + '</mark>' + esc(text.slice(i + q.length));
  }

  function stationInput(input) {
    const box = document.createElement('div');
    box.className = 'combo';
    input.parentNode.insertBefore(box, input);
    box.appendChild(input);
    const list = document.createElement('ul');
    list.className = 'suggest';
    list.setAttribute('role', 'listbox');
    list.id = input.id + '-list';
    list.hidden = true;
    box.appendChild(list);
    input.setAttribute('role', 'combobox');
    input.setAttribute('aria-autocomplete', 'list');
    input.setAttribute('aria-controls', list.id);
    input.setAttribute('aria-expanded', 'false');
    input.autocomplete = 'off';
    input.spellcheck = false;

    let items = [], active = -1, timer = null, seq = 0;

    const close = () => { list.hidden = true; active = -1; input.setAttribute('aria-expanded', 'false'); };
    const choose = s => {
      input.value = s.name + ' (' + s.code + ')';
      input.dataset.code = s.code;
      close();
      input.dispatchEvent(new CustomEvent('station-chosen', { detail: s, bubbles: true }));
    };
    const paint = q => {
      if (!items.length) {
        list.innerHTML = '<li class="none">No station matches “' + esc(q) + '”</li>';
      } else {
        list.innerHTML = items.map((s, i) =>
          '<li role="option" id="' + list.id + '-' + i + '" data-i="' + i + '"' + (i === active ? ' class="active" aria-selected="true"' : '') + '>'
          + '<span class="sname">' + highlight(s.name, q) + '</span><span class="scode">' + highlight(s.code, q) + '</span></li>').join('');
      }
      list.hidden = false;
      input.setAttribute('aria-expanded', 'true');
      input.setAttribute('aria-activedescendant', active >= 0 ? list.id + '-' + active : '');
    };

    async function lookup() {
      const q = input.value.trim();
      if (!q) { items = []; close(); return; }
      const mine = ++seq;
      const r = await api('/api/stations?q=' + encodeURIComponent(q));
      if (mine !== seq) return;               // a newer keystroke already answered
      if (!r.ok) { list.innerHTML = '<li class="none">' + esc(r.error || 'Station list unavailable') + '</li>'; list.hidden = false; return; }
      items = r.stations || [];
      active = items.length ? 0 : -1;
      paint(q);
    }

    input.addEventListener('input', () => {
      delete input.dataset.code;               // typing again means the old choice no longer applies
      clearTimeout(timer);
      timer = setTimeout(lookup, 120);
    });
    input.addEventListener('focus', () => { if (input.value.trim() && !input.dataset.code) lookup(); });
    input.addEventListener('keydown', e => {
      if (list.hidden) { if (e.key === 'ArrowDown' && input.value.trim()) lookup(); return; }
      if (e.key === 'ArrowDown') { e.preventDefault(); active = Math.min(active + 1, items.length - 1); paint(input.value.trim()); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); active = Math.max(active - 1, 0); paint(input.value.trim()); }
      else if (e.key === 'Enter' && active >= 0 && items[active]) { e.preventDefault(); choose(items[active]); }
      else if (e.key === 'Escape') { close(); }
      else if (e.key === 'Tab' && active >= 0 && items[active] && !input.dataset.code) { choose(items[active]); }
    });
    list.addEventListener('mousedown', e => {            // mousedown so it fires before the input loses focus
      const li = e.target.closest('li[data-i]');
      if (li) { e.preventDefault(); choose(items[+li.dataset.i]); }
    });
    input.addEventListener('blur', () => setTimeout(close, 100));
    return input;
  }

  // The station code for an input: the chosen suggestion, a typed code, or "Name (CODE)".
  async function stationCode(input) {
    if (input.dataset.code) return input.dataset.code;
    const v = input.value.trim();
    const m = v.match(/\(([A-Za-z]{1,6})\)\s*$/);
    if (m) return m[1].toUpperCase();
    if (CODE_RE.test(v)) return v.toUpperCase();
    if (!v) return '';
    const r = await api('/api/stations?q=' + encodeURIComponent(v));   // typed a name: take the best match
    const top = r.ok && r.stations && r.stations[0];
    if (top) { input.value = top.name + ' (' + top.code + ')'; input.dataset.code = top.code; return top.code; }
    return '';
  }

  function setStation(input, code, name) {
    input.dataset.code = code;
    input.value = name ? name + ' (' + code + ')' : code;
  }

  Object.assign(window.TP, { stationInput, stationCode, setStation });
})();
