// Beta 1.3 UI
// Image plate solver: finds where each chosen picture is on the sky (online, Gaia DR3).
// The picture shows the coordinate grid, constellations, named stars and objects; the
// result is on the right and the files with ✓ / ✗ below. Writing the coordinates into
// the FITS header is off unless the user turns it on.
"use strict";
(() => {
  const P = () => window.AstroArchivePython;
  const t = (key, values) => window.AstroArchiveI18n.t('tools.' + key, values);
  const SVG = 'http://www.w3.org/2000/svg';
  let root = null, view = null, rows = [], results = new Map(), selected = '', running = false, serial = 0, follow = true;
  let settings = {};

  function node(tag, text, className) {
    const element = document.createElement(tag);
    if (text != null) element.textContent = text;
    if (className) element.className = className;
    return element;
  }
  function svg(tag, attributes) {
    const element = document.createElementNS(SVG, tag);
    for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
    return element;
  }
  function check(key, onchange) {
    const input = node('input'); input.type = 'checkbox'; input.checked = settings[key];
    input.onchange = () => { settings[key] = input.checked; onchange?.(); };
    const field = node('label', null, 'checkbox-field'); field.append(input, node('span', t('solver_' + key)));
    return field;
  }
  const pad = (value, size = 2) => String(value).padStart(size, '0');
  function hours(degrees) {
    const total = Math.round(((degrees % 360) + 360) % 360 / 15 * 3600);
    return `${pad(Math.floor(total / 3600) % 24)}h ${pad(Math.floor(total / 60) % 60)}m ${pad(total % 60)}s`;
  }
  function arc(degrees, seconds = true) {
    const sign = degrees < 0 ? '−' : '+', total = Math.round(Math.abs(degrees) * 3600);
    return `${sign}${pad(Math.floor(total / 3600))}° ${pad(Math.floor(total / 60) % 60)}′` + (seconds ? ` ${pad(total % 60)}″` : '');
  }
  const number = (value, digits = 1) => value.toLocaleString(window.AstroArchiveI18n.locale, { maximumFractionDigits: digits, minimumFractionDigits: digits });
  const field = degrees => degrees >= 1 ? number(degrees) + '°' : number(degrees * 60, 0) + '′';

  function build(host) {
    root = node('div', null, 'tool-solver'); root.id = 'tool-solver';
    const stage = node('div', null, 'solver-stage');
    const frame = node('div', null, 'solver-frame');
    const image = node('img'); image.alt = '';
    const layer = svg('svg', { class: 'solver-overlay' });
    frame.append(image, layer);
    const message = node('p', t('solver_start'), 'solver-message');
    stage.append(frame, message);

    const side = node('aside', null, 'solver-result');
    const facts = node('dl', null, 'solver-facts');
    const options = node('div', null, 'solver-options');
    options.append(check('grid', draw), check('lines', draw), check('names', draw), check('useHeader'), check('write', warn));
    const note = node('p', t('solver_limit'), 'function-note');
    const solve = node('button', t('solver_solveAll'), 'primary-button'); solve.type = 'button';
    solve.onclick = () => solveAll().catch(window.AstroArchiveFunctions.error.bind(null, 'tools'));
    const details = node('div', null, 'solver-details'); details.append(facts, options, note);
    side.append(node('h3', t('solver_result')), details, solve);   // "Solve all" stays in sight

    const files = node('div', null, 'solver-files');
    const top = node('div', null, 'solver-top'); top.append(stage, side);
    root.append(top, files);
    host.append(root);
    view = { stage, frame, image, layer, message, facts, files, solve };
    new ResizeObserver(fit).observe(stage);
    image.onload = fit;
  }
  function warn() {
    if (settings.write) view.message.textContent = t('solver_writeWarning');
  }
  function fit() {
    const { stage, frame, image } = view;
    if (!image.naturalWidth) { frame.hidden = true; return; }
    frame.hidden = false;
    const scale = Math.min(stage.clientWidth / image.naturalWidth, stage.clientHeight / image.naturalHeight);
    frame.style.width = Math.floor(image.naturalWidth * scale) + 'px';
    frame.style.height = Math.floor(image.naturalHeight * scale) + 'px';
  }

  function listFiles() {
    view.files.replaceChildren(...rows.map(row => {
      const result = results.get(row.id);
      const mark = !result ? '' : result.busy ? ' …' : result.error ? ' ✗' : ' ✓';
      const chip = node('button', row.name + mark, 'solver-file'); chip.type = 'button';
      chip.dataset.state = !result ? '' : result.busy ? 'busy' : result.error ? 'failed' : 'solved';
      chip.setAttribute('aria-pressed', String(row.id === selected));
      if (result?.error) chip.title = result.error;
      chip.onclick = () => { selected = row.id; follow = false; show(); };
      return chip;
    }));
  }
  function show() {
    listFiles();
    const result = results.get(selected), row = rows.find(r => r.id === selected);
    view.facts.replaceChildren();
    if (!result || result.busy || result.error) {
      view.image.removeAttribute('src'); view.frame.hidden = true; view.layer.replaceChildren();
      view.message.hidden = false;
      view.message.textContent = !result ? t('solver_start') : result.busy ? t('solver_working', { name: row?.name || '' }) + (result.phase ? ' · ' + result.phase : '') : result.error;
      return;
    }
    view.message.hidden = true;
    if (view.image.getAttribute('src') !== result.image) view.image.src = result.image;
    const w = result.wcs;
    const facts = [[t('solver_time'), t('solver_seconds', { count: number(result.seconds) })], ['RA', hours(w.centreRa)], ['Dec', arc(w.centreDec)],
      [t('solver_scale'), number(w.scale, 2) + '″/px'], [t('solver_rotation'), number(w.rotation) + '°' + (w.flipped ? ' · ' + t('solver_flipped') : '')],
      [t('solver_field'), field(w.width) + ' × ' + field(w.height)], [t('solver_constellation'), result.constellation || '—'],
      [t('solver_stars'), t('solver_matched', { matched: result.matched, stars: result.stars, rms: number(result.rms) })]];
    if (result.written) facts.push([t('solver_header'), t('solver_written')]);
    for (const [label, value] of facts) view.facts.append(node('dt', label), node('dd', value));
    draw();
  }

  // The overlay is drawn in picture pixels; the browser scales it with the picture.
  function draw() {
    const result = results.get(selected);
    view.layer.replaceChildren();
    if (!result?.overlay) return;
    const [width, height] = result.size, text = Math.max(10, height / 42);
    view.layer.setAttribute('viewBox', `0 0 ${width} ${height}`);
    const pieces = (points, className) => {
      let part = [];
      const flush = () => { if (part.length > 1) view.layer.append(svg('polyline', { points: part.join(' '), class: className })); part = []; };
      for (const point of points) { if (point) part.push(point.join(',')); else flush(); }
      flush();
    };
    // Near the right edge a label goes to the left of its point, so it stays on the picture.
    const label = (x, y, value, className, gap = 0) => {
      const right = x > width * .7, element = svg('text', { x: right ? x - gap : x + gap, y, class: className, 'font-size': text, 'text-anchor': right ? 'end' : 'start' });
      element.textContent = value; view.layer.append(element);
    };
    if (settings.grid) for (const line of result.overlay.grid) {
      pieces(line.points, 'solver-grid');
      // Declination is named at the left edge, right ascension at the bottom.
      const inside = line.points.filter(p => p && p[0] >= 0 && p[1] >= 0 && p[0] <= width && p[1] <= height);
      const at = inside.reduce((best, p) => !best || (line.kind === 'ra' ? p[1] > best[1] : p[0] < best[0]) ? p : best, null);
      if (at) label(Math.min(at[0], width * .65), at[1] - text * .4, line.kind === 'ra' ? hours(line.value).slice(0, 7) : arc(line.value, false), 'solver-grid-label', text * .3);
    }
    if (settings.lines) for (const line of result.overlay.lines) pieces(line, 'solver-line');
    for (const item of result.overlay.labels) {
      if (item.kind === 'constellation' ? !settings.lines : !settings.names) continue;
      if (item.kind === 'object') view.layer.append(svg('circle', { cx: item.x, cy: item.y, r: text * 1.2, class: 'solver-object' }));
      if (item.kind === 'star') view.layer.append(svg('circle', { cx: item.x, cy: item.y, r: text * .5, class: 'solver-star' }));
      const name = item.kind === 'object' && item.alt && item.alt !== item.name ? `${item.name} · ${item.alt}` : item.name;
      label(item.x, item.y + text * .35, name, 'solver-' + item.kind, item.kind === 'constellation' ? 0 : text * 1.4);
    }
  }

  async function solveAll() {
    if (running) return;
    running = true; follow = true; view.solve.disabled = true;
    const request = ++serial;
    try {
      for (const row of rows) {
        if (request !== serial || !view) return;
        results.set(row.id, { busy: true });
        if (follow) selected = row.id;   // the view follows the work until the user picks a file
        show();
        try {
          const result = await P().task('tools.solver.solve', { id: row.id, useHeader: settings.useHeader, write: settings.write },
            task => { const current = results.get(row.id); if (current?.busy) { current.phase = task.phase; if (selected === row.id && view) show(); } });
          results.set(row.id, result);
        } catch (error) {
          results.set(row.id, { error: error.message || String(error) });
        }
        if (view) show();
      }
    } finally {
      running = false;
      if (view) view.solve.disabled = false;
    }
  }

  function leave() { serial++; running = false; root?.remove(); root = view = null; results = new Map(); }

  window.AstroArchiveTools.register({
    id: 'solver', icon: 'solver', get name() { return t('solver'); },
    accepts: chosen => chosen.length ? '' : t('chooseFiles'),
    open(host, chosen, saved) {
      leave();
      rows = chosen.slice(0, 200);
      settings = { grid: true, lines: true, names: true, useHeader: true, ...(saved || {}), write: false };
      selected = rows.some(r => r.id === saved?.selected) ? saved.selected : rows[0]?.id || '';
      build(host); show();
    },
    state: () => ({ grid: settings.grid, lines: settings.lines, names: settings.names, useHeader: settings.useHeader, selected }),
    leave
  });
})();
