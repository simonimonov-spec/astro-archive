// Beta 1.3 UI
// Compare frames: each chosen file in its own window, as in PixInsight. Layouts: free
// (move by the title, resize by the corner), grid, side by side. "Link zoom" moves every
// window with the active one; "Same stretch" gives the others its black, white and midtones.
"use strict";
(() => {
  const P = () => window.AstroArchivePython;
  const t = (key, values) => window.AstroArchiveI18n.t('tools.' + key, values);
  const MAX = 8;
  const measured = new Map();   // file id -> measurement promise, kept while the program runs
  let queue = Promise.resolve();  // one measurement at a time: each reads the whole file
  let root = null, area, chips, adder, tools, rows = [], windows = [], active = null, serial = 0;
  let layout = 'grid', linked = true, same = true, quiet = false;

  function node(tag, text, className) {
    const element = document.createElement(tag);
    if (text != null) element.textContent = text;
    if (className) element.className = className;
    return element;
  }
  function check(label, value, onchange) {
    const input = node('input'); input.type = 'checkbox'; input.checked = value; input.onchange = () => onchange(input.checked);
    const field = node('label', null, 'checkbox-field compare-check'); field.append(input, node('span', label));
    return field;
  }
  const number = value => value.toLocaleString(window.AstroArchiveI18n.locale, { maximumFractionDigits: 1 });

  function build(host) {
    root = node('div', null, 'tool-compare image-compare'); root.id = 'tool-compare';
    const bar = node('div', null, 'compare-bar');
    const layouts = node('div', null, 'compare-layouts');
    for (const key of ['free', 'grid', 'side']) {
      const choice = node('button', t('layout_' + key), 'quiet-button'); choice.type = 'button'; choice.dataset.layout = key;
      choice.onclick = () => setLayout(key);
      layouts.append(choice);
    }
    tools = node('div', null, 'viewer-compare-tools');
    bar.append(node('span', t('layout'), 'compare-label'), layouts,
      check(t('linkZoom'), linked, value => { linked = value; align(); }),
      check(t('sameStretch'), same, value => { same = value; if (value) for (const item of windows) follow(item); }), tools);
    const side = node('aside', null, 'compare-open');
    chips = node('div', null, 'compare-chips');
    adder = node('select', null, 'compare-add'); adder.setAttribute('aria-label', t('addWindow'));
    adder.onchange = () => { const id = adder.value; adder.value = ''; if (id) add(rows.find(r => r.id === id)); };
    side.append(node('h3', t('opened')), chips, adder);
    area = node('div', null, 'compare-area');
    const body = node('div', null, 'compare-body'); body.append(side, area);
    root.append(bar, body);
    host.append(root);
  }

  // Windows ---------------------------------------------------------------------------
  function add(row, place) {
    if (!row || windows.length >= MAX || windows.some(item => item.row.id === row.id)) return;
    const key = String(++serial);
    const element = node('section', null, 'compare-window');
    const head = node('header', null, 'compare-window-head');
    const zoom = node('span', '', 'compare-zoom');
    const close = node('button', '×', 'icon-button'); close.type = 'button'; close.setAttribute('aria-label', t('closeWindow'));
    head.append(node('strong', row.name), zoom, close);
    const host = node('div', null, 'viewer-compare-pane'); host.dataset.pane = key;
    const foot = node('footer', t('measuring'), 'compare-window-foot');
    element.append(head, host, foot);
    area.append(element);
    const item = { key, row, element, zoom, foot, place: place || null };
    windows.push(item);
    const pick = () => { if (!quiet) activate(item); };   // a new window takes focus by itself; only the user picks
    element.addEventListener('pointerdown', pick); element.addEventListener('focusin', pick);
    close.onclick = event => { event.stopPropagation(); remove(item); };
    head.addEventListener('pointerdown', event => drag(item, event));
    item.pane = window.AstroArchiveViewer.pane(host, 'compareTitle', {
      viewChanged(userMoved) {
        showZoom(item);
        if (userMoved) activate(item);
        if (item === active) align();
      },
      ready() { showZoom(item); if (item === active) { align(); for (const other of windows) follow(other); } else { follow(item); align(); } measure(item); }
    });
    item.pane.connect({ call: (method, params) => P().call(method, params) });
    quiet = true; item.pane.openComparisonFrame({ id: row.id }); quiet = false;
    if (!active) activate(item);
    arrange(); listOpened();
  }
  function remove(item) {
    item.pane.destroy(); item.element.remove();
    windows = windows.filter(other => other !== item);
    if (active === item) { active = null; if (windows[0]) activate(windows[0]); }
    arrange(); listOpened();
  }
  function activate(item) {
    if (active === item) return;
    active = item; item.followed = null;   // the reference forgets what it was given as a follower
    tools.dataset.active = item.key;
    for (const toolbar of tools.querySelectorAll('.viewer-toolbar')) toolbar.hidden = toolbar.dataset.pane !== item.key;
    for (const other of windows) {
      other.element.classList.toggle('is-active', other === item);
      other.element.querySelector('.viewer-compare-pane').classList.toggle('is-active', other === item);
    }
    if (layout === 'free') item.element.style.zIndex = String(++serial);
    listOpened();
  }
  function showZoom(item) { const view = item.pane.viewport(); item.zoom.textContent = view ? Math.round(view.zoom * 100) + '%' : ''; }
  // Link zoom: every window shows the same place and scale as the active one.
  function align() {
    if (!linked || !active) return;
    const view = active.pane.viewport();
    if (!view) return;
    for (const other of windows) if (other !== active && other.pane.viewport()) { other.pane.syncViewport(view); showZoom(other); }
  }
  // Same stretch: a window takes the active one's settings and its black, white and midtones.
  function follow(item) {
    if (!same || !active || item === active) return;
    const reference = active.pane.display();
    if (!reference || !item.pane.display() || !reference.parameters?.length) return;
    const options = { ...reference.display.options, fixed: reference.parameters }, wanted = JSON.stringify(options);
    if (item.followed === wanted) return;   // already asked; its own render must not start another round
    item.followed = wanted;
    item.pane.setDisplay({ ...reference.display, options });
  }
  async function measure(item) {
    if (item.measured) return;
    item.measured = true;
    if (!measured.has(item.row.id)) {
      const next = queue.then(() => P().call('tools.compare.measure', { id: item.row.id }));
      queue = next.catch(() => {});
      measured.set(item.row.id, next);
    }
    try {
      const result = await measured.get(item.row.id);
      const fwhm = result.fwhmArcsec ? number(result.fwhmArcsec) + '″' : result.fwhm ? number(result.fwhm) + ' px' : '—';
      item.foot.textContent = 'FWHM ' + fwhm + ' · ' + t('stars', { count: result.stars });
    } catch { measured.delete(item.row.id); item.foot.textContent = t('noMeasure'); }
  }

  // Layouts ---------------------------------------------------------------------------
  function setLayout(key) {
    windows.forEach(keep);
    layout = key;
    for (const choice of root.querySelectorAll('.compare-layouts button')) choice.setAttribute('aria-pressed', String(choice.dataset.layout === key));
    arrange();
  }
  function arrange() {
    area.dataset.layout = layout;
    setTimeout(align, 120);   // after every window has refitted to its new size
    const count = Math.max(1, windows.length), columns = layout === 'side' ? count : Math.ceil(Math.sqrt(count));
    area.style.setProperty('--compare-columns', columns);
    windows.forEach((item, index) => {
      const style = item.element.style;
      if (layout !== 'free') { style.left = style.top = style.width = style.height = style.zIndex = ''; return; }
      if (!item.place) {   // a new free window starts where the grid would put it
        const across = Math.ceil(Math.sqrt(count)), down = Math.ceil(count / across);
        const w = (area.clientWidth - 6 * (across + 1)) / across, h = (area.clientHeight - 6 * (down + 1)) / down;
        item.place = { x: 6 + (index % across) * (w + 6), y: 6 + Math.floor(index / across) * (h + 6), w, h };
      }
      const { x, y, w, h } = item.place;
      Object.assign(style, { left: x + 'px', top: y + 'px', width: w + 'px', height: h + 'px' });
    });
  }
  // Free layout: the title moves the window, the corner resizes it (CSS resize).
  function drag(item, event) {
    if (layout !== 'free' || event.button !== 0 || event.target.closest('button')) return;
    event.preventDefault();
    const start = { x: event.clientX, y: event.clientY, left: item.element.offsetLeft, top: item.element.offsetTop };
    const head = event.currentTarget; head.setPointerCapture(event.pointerId);
    const move = e => {
      const x = Math.max(0, Math.min(area.clientWidth - 60, start.left + e.clientX - start.x));
      const y = Math.max(0, Math.min(area.clientHeight - 30, start.top + e.clientY - start.y));
      item.element.style.left = x + 'px'; item.element.style.top = y + 'px';
    };
    const end = () => { head.removeEventListener('pointermove', move); keep(item); };
    head.addEventListener('pointermove', move);
    head.addEventListener('lostpointercapture', end, { once: true });
  }
  function keep(item) {
    if (layout === 'free') item.place = { x: item.element.offsetLeft, y: item.element.offsetTop, w: item.element.offsetWidth, h: item.element.offsetHeight };
  }

  function listOpened() {
    chips.replaceChildren(...windows.map(item => {
      const chip = node('button', item.row.name, 'compare-chip'); chip.type = 'button';
      chip.setAttribute('aria-pressed', String(item === active));
      chip.onclick = () => activate(item);
      return chip;
    }));
    const left = rows.filter(row => !windows.some(item => item.row.id === row.id));
    const first = node('option', windows.length >= MAX ? t('maxWindows', { count: MAX }) : t('addWindow')); first.value = '';
    adder.replaceChildren(first, ...left.slice(0, 500).map(row => { const option = node('option', row.name); option.value = row.id; return option; }));
    adder.disabled = !left.length || windows.length >= MAX;
  }

  function leave() {
    for (const item of windows) item.pane.destroy();
    windows = []; active = null; root?.remove(); root = null;
  }

  window.AstroArchiveTools.register({
    id: 'compare', icon: 'compare', get name() { return t('compare'); },
    accepts: chosen => chosen.length < 2 ? t('needsTwo') : '',
    open(host, chosen, saved) {
      leave();
      rows = chosen;
      layout = ['free', 'grid', 'side'].includes(saved?.layout) ? saved.layout : 'grid';
      linked = saved?.linked ?? true; same = saved?.same ?? true;
      build(host); setLayout(layout);
      const places = saved?.places || {};
      const ids = saved?.ids?.length ? saved.ids : chosen.slice(0, 4).map(r => r.id);
      for (const id of ids) add(chosen.find(r => r.id === id), places[id]);
      listOpened();
    },
    state() {
      windows.forEach(keep);
      return { ids: windows.map(item => item.row.id), layout, linked, same,
        places: Object.fromEntries(windows.filter(item => item.place).map(item => [item.row.id, item.place])) };
    },
    leave
  });
})();
