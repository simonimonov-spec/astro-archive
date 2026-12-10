// Beta 1.3 UI
// Tools: a panel from the right lists every tool. The files come from the Archive
// selection or the open project and follow it unless "Pin" is on. "Open" shows the
// tool on its own page; leaving it writes an automatic history entry.
"use strict";
(() => {
  const P = () => window.AstroArchivePython;
  const t = (key, values) => window.AstroArchiveI18n.t('tools.' + key, values);
  const $ = id => document.getElementById(id);
  const tools = [];
  const state = { tool: null, rows: [], pinned: false, open: null, request: 0, from: 'archive' };
  let panel, toggle, page, saveDialog;

  function node(tag, text, className) {
    const element = document.createElement(tag);
    if (text != null) element.textContent = text;
    if (className) element.className = className;
    return element;
  }
  function button(text, onclick, className = 'quiet-button') {
    const element = node('button', text, className); element.type = 'button'; element.onclick = onclick; return element;
  }
  const route = () => document.querySelector('.page:not([hidden])')?.id.replace('page-', '') || 'archive';
  const fail = error => window.AstroArchiveFunctions.error('tools', error);

  // Tools -----------------------------------------------------------------------------
  // A tool: {id, name, icon, plugin?, accepts(rows) -> '' or the reason it cannot work,
  // open(host, rows, saved) -> Promise, state() -> object, leave(), needsFiles (default true)}
  function register(tool) {
    const index = tools.findIndex(item => item.id === tool.id);
    if (index >= 0) tools[index] = tool; else tools.push(tool);
    render();
  }
  function unregister(id) {
    const index = tools.findIndex(item => item.id === id);
    if (index < 0) return;
    tools.splice(index, 1);
    if (state.tool === id) state.tool = null;
    render();
  }
  const find = id => tools.find(item => item.id === id);

  // Chosen files ----------------------------------------------------------------------
  async function selection(from) {
    if (from === 'plans') {
      const ids = window.AstroArchivePlans?.selectedFiles?.() || [];
      return ids.length ? (await P().call('python.archive.query', { filters: { ids } })).rows : [];
    }
    const items = (window.AstroArchiveSelection?.items() || []).filter(e => ['folder', 'fits', 'image'].includes(e.kind));
    const parts = await Promise.all(items.map(e => P().call('python.archive.query', { filters: { archive: e.archiveId, relative: e.relativePath } })));
    const rows = new Map();
    for (const part of parts) for (const row of part.rows) rows.set(row.id, row);
    return [...rows.values()];
  }
  async function refresh() {
    if (state.pinned || panel.hidden) return;
    const request = ++state.request;
    try {
      const rows = await selection(state.from);
      if (request === state.request && !state.pinned) { state.rows = rows; render(); }
    } catch (error) { fail(error); }
  }
  let pending = 0;
  window.addEventListener('astroarchive-selection', () => { clearTimeout(pending); pending = setTimeout(refresh, 120); });

  // Panel ---------------------------------------------------------------------------
  function render() {
    if (!panel) return;
    const list = node('div', null, 'tools-list'); list.setAttribute('role', 'listbox'); list.setAttribute('aria-label', t('title'));
    const item = tool => {
      const choice = button('', () => { state.tool = tool.id; render(); }, 'tools-item');
      choice.setAttribute('role', 'option'); choice.setAttribute('aria-selected', String(state.tool === tool.id));
      const icon = node('span', null, 'tools-icon'); icon.setAttribute('aria-hidden', 'true');
      if (tool.logo) { const img = node('img'); img.src = tool.logo; img.alt = ''; icon.append(img); }
      else if (tool.icon) icon.innerHTML = window.AstroArchiveIcons.markup(tool.icon);
      choice.append(icon, node('span', tool.name));
      choice.ondblclick = () => { state.tool = tool.id; openTool().catch(fail); };
      return choice;
    };
    list.append(...tools.filter(tool => !tool.plugin).sort((a, b) => (a.id === 'program') - (b.id === 'program')).map(item));  // "Run a program" stays last
    const plugins = tools.filter(tool => tool.plugin);
    if (plugins.length) list.append(node('p', t('fromPlugins'), 'tools-group'), ...plugins.map(item));

    const chosen = node('section', null, 'tools-chosen');
    const head = node('div', null, 'tools-chosen-head');
    head.append(node('span', t('chosen', { count: state.rows.length })));
    const pin = button(t('pin'), () => { state.pinned = !state.pinned; if (!state.pinned) refresh(); render(); });
    pin.setAttribute('aria-pressed', String(state.pinned)); pin.title = t('pinHint');
    head.append(pin);
    const names = node('ul', null, 'tools-names');
    for (const row of state.rows.slice(0, 6)) names.append(node('li', row.name));
    if (state.rows.length > 6) names.append(node('li', t('more', { count: state.rows.length - 6 }), 'tools-more'));
    if (!state.rows.length) names.append(node('li', t(state.from === 'plans' ? 'emptyPlans' : 'emptyArchive'), 'tools-more'));
    chosen.append(head, names);

    const tool = find(state.tool);
    const reason = !tool ? t('chooseTool') : !state.rows.length && tool.needsFiles !== false ? t('chooseFiles') : tool.accepts(state.rows);
    const note = node('p', reason || t('accepted'), 'tools-note'); note.dataset.ok = String(!reason);
    const open = button(t('open'), () => openTool().catch(fail), 'primary-button tools-open'); open.disabled = Boolean(reason);

    const close = button('×', hide, 'icon-button'); close.setAttribute('aria-label', t('close'));
    const title = node('div', null, 'tools-panel-head'); title.append(node('h2', t('title')), close);
    panel.replaceChildren(title, list, chosen, note, open);
  }
  function show() {
    const current = route();
    if (current !== 'tools') state.from = current;
    panel.style.setProperty('--tools-top', Math.round(document.querySelector('.topbar').getBoundingClientRect().bottom + 8) + 'px');
    panel.hidden = false; toggle.setAttribute('aria-expanded', 'true');
    render(); refresh();
  }
  function hide() { panel.hidden = true; toggle.setAttribute('aria-expanded', 'false'); }

  // The open tool ---------------------------------------------------------------------
  async function remember() {
    const open = state.open;
    if (!open) return;
    state.open = null;
    try {
      const tool = find(open.tool);
      await P().call('tools.history.save', { tool: open.tool, name: tool?.name || open.tool, files: open.rows.map(r => r.id), state: tool?.state?.() || {} });
    } catch (error) { fail(error); }
    find(open.tool)?.leave?.();
  }
  async function openTool(saved = null) {
    const tool = find(state.tool);
    if (!tool) return;
    await remember();
    const host = $('tool-host');
    for (const child of [...host.children]) child.hidden = true;
    state.open = { tool: tool.id, rows: state.rows };
    $('tool-title').textContent = tool.name;
    $('tool-count').textContent = t('files', { count: state.rows.length });
    hide();
    await P().navigate('tools');
    await tool.open(host, state.rows, saved);
  }
  async function openById(id) {
    state.tool = id;
    if (state.open) state.rows = state.open.rows;
    await openTool();
  }
  // What plugin tools receive: the files of the open tool.
  function context() {
    const rows = state.open?.rows || state.rows;
    return { ids: rows.map(r => r.id), archiveId: rows[0]?.archiveId || '', stage: 'tool' };
  }
  async function back() {
    await remember();
    await P().navigate(state.from);
    show();
  }

  // History ---------------------------------------------------------------------------
  async function history() {
    const aside = $('tool-history');
    aside.hidden = !aside.hidden;
    if (aside.hidden) return;
    const list = node('div', null, 'tool-history-list');
    const entries = (await P().call('tools.history.list')).entries;
    for (const entry of entries) {
      const row = node('div', null, 'tool-history-row');
      const when = new Date(entry.time * 1000).toLocaleString(window.AstroArchiveI18n.locale, { dateStyle: 'short', timeStyle: 'short' });
      const opener = button('', () => restore(entry.id).catch(fail), 'tool-history-open');
      opener.append(node('strong', entry.name), node('small', (entry.saved ? t('saved') : t('automatic')) + ' · ' + when + ' · ' + t('files', { count: entry.files })));
      const remove = button('×', async () => { await P().call('tools.history.delete', { id: entry.id }); aside.hidden = true; await history(); }, 'icon-button');
      remove.setAttribute('aria-label', t('delete'));
      row.append(opener, remove); list.append(row);
    }
    if (!entries.length) list.append(node('p', t('noHistory'), 'function-note'));
    aside.replaceChildren(node('h3', t('history')), list);
  }
  async function restore(id) {
    const entry = await P().call('tools.history.open', { id });
    if (!find(entry.tool)) throw new Error(t('missingTool'));
    state.rows = entry.files.length ? (await P().call('python.archive.query', { filters: { ids: entry.files } })).rows : [];
    state.pinned = true; state.tool = entry.tool; state.open = null;
    $('tool-history').hidden = true;
    await openTool(entry.state);
  }
  function save() {
    if (!state.open) return;
    const input = saveDialog.querySelector('input'); input.value = find(state.open.tool)?.name || '';
    saveDialog.showModal(); input.select();
  }
  async function saveNamed(name) {
    const open = state.open, tool = find(open.tool);
    await P().call('tools.history.save', { tool: open.tool, name, files: open.rows.map(r => r.id), state: tool?.state?.() || {}, saved: true });
    if (!$('tool-history').hidden) { $('tool-history').hidden = true; await history(); }
  }

  function connect() {
    panel = $('tools-panel'); toggle = $('tools-toggle'); page = $('page-tools'); saveDialog = $('tool-save-dialog');
    toggle.onclick = () => panel.hidden ? show() : hide();
    $('tool-back').onclick = () => back().catch(fail);
    $('tool-history-button').onclick = () => history().catch(fail);
    $('tool-save').onclick = save;
    saveDialog.querySelector('form').onsubmit = event => {
      if (event.submitter?.value !== 'save') return;
      const name = saveDialog.querySelector('input').value.trim();
      if (!name) { event.preventDefault(); return; }
      saveNamed(name).catch(fail);
    };
    // The Tools button is current while a tool is open; leaving the page keeps an automatic entry.
    new MutationObserver(() => {
      if (page.hidden) { toggle.removeAttribute('aria-current'); remember(); }
      else toggle.setAttribute('aria-current', 'page');
    }).observe(page, { attributes: true, attributeFilter: ['hidden'] });
    document.addEventListener('keydown', event => { if (event.key === 'Escape' && !panel.hidden && !document.querySelector('dialog[open]')) hide(); });
    render();
  }

  // Core tools ------------------------------------------------------------------------
  const fits = rows => rows.some(r => /\.(fits?|fts)$/i.test(r.name || '')) ? '' : t('needsFits');
  function part(host, id) { const element = $(id); host.append(element); element.hidden = false; return element; }
  register({ id: 'quality', icon: 'quality', get name() { return t('quality'); }, accepts: fits,
    open: (host, rows, saved) => { part(host, 'tool-analysis'); return window.AstroArchiveAnalysis.openWith(rows, { reportId: saved?.reportId }); },
    state: () => window.AstroArchiveAnalysis.toolState() });
  register({ id: 'coverage', icon: 'coverage', get name() { return t('coverage'); }, accepts: fits,
    open: (host, rows, saved) => { part(host, 'tool-analysis'); return window.AstroArchiveAnalysis.openWith(rows, { coverage: true, reportId: saved?.reportId }); },
    state: () => window.AstroArchiveAnalysis.toolState() });
  register({ id: 'viewer', icon: 'viewer', get name() { return t('viewer'); }, accepts: () => '',
    open(host, rows) {
      let box = $('tool-viewer');
      if (!box) { box = node('div', null, 'tool-viewer'); box.id = 'tool-viewer'; }
      host.append(box); box.hidden = false;
      const ids = rows.map(r => r.id), show = id => P().image(id, null, ids).catch(fail);
      box.replaceChildren(...rows.slice(0, 500).map(row => button(row.name, () => show(row.id), 'quiet-button tool-viewer-file')));
      if (rows.length) show(rows[0].id);
    } });

  // Run a program: tiles of the programs the user added; a click starts one with the files.
  register({ id: 'program', icon: 'program', needsFiles: false, get name() { return t('program'); }, accepts: () => '',
    async open(host, rows) {
      let box = $('tool-programs');
      if (!box) { box = node('div', null, 'tool-programs'); box.id = 'tool-programs'; }
      host.append(box); box.hidden = false;
      const ids = rows.map(r => r.id);
      const draw = list => {
        const tiles = list.programs.map(program => {
          const tile = button('', () => P().call('tools.programs.run', { id: program.id, ids }).catch(fail), 'tool-program');
          const icon = node('span', null, 'tools-icon'); icon.innerHTML = window.AstroArchiveIcons.markup('program');
          tile.append(icon, node('strong', program.name), node('small', t(program.stacksOnly ? 'stacksOnly' : 'opensFiles')));
          tile.oncontextmenu = event => { event.preventDefault(); edit(program); };
          tile.title = t('programHint');
          return tile;
        });
        const add = button('', () => P().call('tools.programs.add').then(r => { if (!r.cancelled) draw(r); }).catch(fail), 'tool-program tool-program-add');
        add.append(node('strong', t('addProgram')), node('small', t('chooseExe')));
        const grid = node('div', null, 'tool-program-grid'); grid.append(...tiles, add);
        box.replaceChildren(node('p', t('programNote', { count: rows.length }), 'function-note'), grid);
      };
      const edit = program => window.AstroArchiveFunctions.modal(program.name, (body, dialog) => {
        const name = node('input'); name.value = program.name; name.maxLength = 80;
        const label = node('label', null, 'function-field'); label.append(node('span', t('name')), name);
        const only = node('input'); only.type = 'checkbox'; only.checked = program.stacksOnly;
        const check = node('label', null, 'checkbox-field'); check.append(only, node('span', t('stacksOnlyLabel')));
        const save = button(t('save'), async () => { draw(await P().call('tools.programs.update', { id: program.id, name: name.value, stacksOnly: only.checked })); dialog.close(); }, 'primary-button');
        const remove = button(t('removeProgram'), async () => { draw(await P().call('tools.programs.remove', { id: program.id })); dialog.close(); });
        const actions = node('div', null, 'dialog-actions'); actions.append(remove, save);
        body.append(label, check, actions);
      });
      draw(await P().call('tools.programs.list'));
    } });

  window.AstroArchiveTools = { show, register, unregister, back, openById, context, translate: render, current: () => state.open, from: () => state.from };
  connect();
})();
