// Beta 1.3 UI (в разработка, не е издание) · виж docs/BETA-1.3-UI.md
// Automation of a project as a scheme of blocks: on the left the settings of the chosen
// block and the list of blocks, on the right the canvas where blocks are joined by arrows.
"use strict";
(() => {
  const U = window.AstroArchiveFunctions, P = window.AstroArchivePython, i18n = window.AstroArchiveI18n;
  const { node } = U;
  const TEXT = {
    bg: {
      g_input: 'Вход', g_process: 'Обработка', g_logic: 'Логика', g_notify: 'Уведомяване', g_output: 'Изход',
      t_import: 'Внасяне', t_use: 'Използвай', t_wait: 'Изчакай края на нощта', t_quality: 'Оценка на качеството', t_plugin: 'От плъгин',
      t_tool: 'Инструмент', tool: 'Инструмент', toolProgram: 'Пусни програма', t_if: 'Ако … тогава / иначе', t_confirm: 'Искай потвърждение', t_filter: 'Филтър', t_log: 'Лог на действията',
      t_notify: 'Уведоми ме', t_output: 'Изход',
      blocks: 'Блокове', settings: 'Настройки на блока', pick: 'Избери блок на платното, за да видиш настройките му.', name: 'Име на блока',
      remove: 'Махни блока', yes: 'да', no: 'не', out: '', connectHint: 'Натисни изход (●) на блок и после блока, към който води. Изход и празно място махат стрелката.',
      oneInput: 'Схемата има само един вход.', soon: 'Идва с общата функция за обработка.', noPlugin: 'Плъгинът на този блок не е включен. Блокът ще бъде пропуснат.',
      askStart: 'Питай преди да започне', open: 'Отвори', later: 'По-късно', ok: 'Добре', start: 'Започни', ready: 'Готово',
      autoOn: 'Автоматизацията е включена', runNow: 'Пусни сега', stop: 'Спри', save: 'Запази', saved: 'Запазено.', unsaved: 'Има незапазени промени.',
      continue: 'Продължи', history: 'История', noHistory: 'Още няма изпълнения.', log: 'Лог',
      source: 'Откъде', s_folder: 'Папка', s_telescope: 'Смарт телескоп', s_cloud: 'Облак', options: 'Настройки…', choose: 'Избери…',
      folder: 'Папка', kind: 'Програма за снимане', ask: 'Първо питай с известие', brand: 'Марка', model: 'Модел', device: 'Конкретен телескоп (път или име)',
      fitsOnly: 'Само FITS кадрите', deleteAfter: 'След внасяне изтрий снимките и папката им от телескопа', provider: 'Облак', p_folder: 'Синхронизирана папка (OneDrive, Google Drive, Dropbox)',
      p_onedrive: 'OneDrive (директно)', p_gdrive: 'Google Drive (директно)', p_dropbox: 'Dropbox (директно)', direct: 'Директната връзка идва по-късно; използвай синхронизираната папка.',
      group: 'Група', materials: 'Групата материали', category: 'Вид файлове', any: 'Всички', minutes: 'Минути без нови кадри', threshold: 'Праг (0–100)',
      drop: 'Отхвърли най-слабите (% от нощта)', autoAccept: 'Приемай стаковете сами (без преглед)', program: 'Програма', noPrograms: 'Няма добавени програми (Инструменти → Пусни програма).',
      condition: 'Условие', c_count: 'Останали поне … файла', c_excluded: 'Отхвърлени най-много … %', value: 'Стойност', question: 'Въпрос',
      field: 'Поле', f_filter: 'Филтър', f_telescope: 'Телескоп', f_object: 'Обект', f_exposureMin: 'Експозиция поне (s)', f_exposureMax: 'Експозиция най-много (s)',
      logHint: 'Записва стъпките на изпълнението в историята.', notices: 'Уведомления', addNotice: '+ Уведомление', when: 'Кога', w_reached: 'Когато се стигне блокът',
      w_done: 'Когато всичко свърши', w_error: 'При грешка', text: 'Текст', target: 'Къде', o_archive: 'Връщане в архива', o_cloud: 'Качване в облак', o_folder: 'Папка на компютъра',
      o_email: 'Имейл', archiveFolder: 'Папка в архива (може и по-горна; програмата подрежда под нея)', to: 'До (имейл)', subject: 'Тема', body: 'Текст на писмото',
      emailHint: '{project} е името на проекта, {count} е броят на резултатите. Писмото се отваря в пощенската програма; ти натискаш „Изпрати“.',
      resultsHint: 'Всеки изход пази резултатите в група „Резултати“ в проекта.',
      st_off: 'Изключена', st_waiting: 'Чака', st_running: 'Работи', st_rating: 'AI оценка', st_stacking: 'Стакване', st_review: 'Чака преглед', st_confirm: 'Чака отговор',
      st_program: 'Чака програмата', st_done: 'Готово', st_error: 'Грешка'
    },
    en: {
      g_input: 'Input', g_process: 'Processing', g_logic: 'Logic', g_notify: 'Notifications', g_output: 'Output',
      t_import: 'Import', t_use: 'Use', t_wait: 'Wait for the night to end', t_quality: 'Quality rating', t_plugin: 'From a plugin',
      t_tool: 'Tool', tool: 'Tool', toolProgram: 'Run a program', t_if: 'If … then / else', t_confirm: 'Ask for confirmation', t_filter: 'Filter', t_log: 'Log of actions',
      t_notify: 'Notify me', t_output: 'Output',
      blocks: 'Blocks', settings: 'Block settings', pick: 'Choose a block on the canvas to see its settings.', name: 'Block name',
      remove: 'Remove block', yes: 'yes', no: 'no', out: '', connectHint: 'Press an output (●) of a block, then the block it leads to. An output and empty space remove the arrow.',
      oneInput: 'A scheme has one input.', soon: 'Comes with the shared processing function.', noPlugin: 'The plugin of this block is not switched on. The block will be skipped.',
      askStart: 'Ask before it starts', open: 'Open', later: 'Later', ok: 'OK', start: 'Start', ready: 'Done',
      autoOn: 'Automation is on', runNow: 'Run now', stop: 'Stop', save: 'Save', saved: 'Saved.', unsaved: 'There are unsaved changes.',
      continue: 'Continue', history: 'History', noHistory: 'No runs yet.', log: 'Log',
      source: 'From', s_folder: 'Folder', s_telescope: 'Smart telescope', s_cloud: 'Cloud', options: 'Settings…', choose: 'Choose…',
      folder: 'Folder', kind: 'Capture program', ask: 'Ask first with a notice', brand: 'Brand', model: 'Model', device: 'A specific telescope (path or name)',
      fitsOnly: 'FITS frames only', deleteAfter: 'After import delete the pictures and their folder on the telescope', provider: 'Cloud', p_folder: 'Synced folder (OneDrive, Google Drive, Dropbox)',
      p_onedrive: 'OneDrive (direct)', p_gdrive: 'Google Drive (direct)', p_dropbox: 'Dropbox (direct)', direct: 'The direct connection comes later; use the synced folder.',
      group: 'Group', materials: 'The materials group', category: 'Kind of files', any: 'All', minutes: 'Minutes without new frames', threshold: 'Threshold (0–100)',
      drop: 'Reject the weakest (% of the night)', autoAccept: 'Accept stacks automatically (no review)', program: 'Program', noPrograms: 'No programs added (Tools → Run a program).',
      condition: 'Condition', c_count: 'At least … files left', c_excluded: 'At most … % rejected', value: 'Value', question: 'Question',
      field: 'Field', f_filter: 'Filter', f_telescope: 'Telescope', f_object: 'Object', f_exposureMin: 'Exposure at least (s)', f_exposureMax: 'Exposure at most (s)',
      logHint: 'Writes the steps of the run to the history.', notices: 'Notices', addNotice: '+ Notice', when: 'When', w_reached: 'When the block is reached',
      w_done: 'When everything is done', w_error: 'On an error', text: 'Text', target: 'Where', o_archive: 'Back to the archive', o_cloud: 'Upload to a cloud', o_folder: 'A folder on this computer',
      o_email: 'E-mail', archiveFolder: 'Folder in the archive (a higher one is fine; the program sorts below it)', to: 'To (e-mail)', subject: 'Subject', body: 'Text of the letter',
      emailHint: '{project} is the project name, {count} the number of results. The letter opens in your mail program; you press Send.',
      resultsHint: 'Every output keeps its results in a "Results" group of the project.',
      st_off: 'Off', st_waiting: 'Waiting', st_running: 'Working', st_rating: 'AI rating', st_stacking: 'Stacking', st_review: 'Waiting for review', st_confirm: 'Waiting for an answer',
      st_program: 'Waiting for the program', st_done: 'Done', st_error: 'Error'
    }
  };
  const L = key => { const table = String(i18n.locale || 'en').toLowerCase().startsWith('bg') ? TEXT.bg : TEXT.en; return table[key] ?? TEXT.en[key] ?? key; };
  const GROUPS = { input: ['import', 'use'], process: ['wait', 'quality', 'tool', 'plugin'], logic: ['if', 'confirm', 'filter', 'log'], notify: ['notify'], output: ['output'] };
  const GROUP_OF = Object.fromEntries(Object.entries(GROUPS).flatMap(([g, list]) => list.map(t => [t, g])));
  const PORTS = { if: ['yes', 'no'], confirm: ['yes', 'no'] };
  const DEFAULTS = {
    import: { source: 'folder', folder: '', watchKind: 'folder', ask: false, telescope: { brand: '', model: '', device: '', fitsOnly: true, deleteAfter: false }, cloud: { provider: 'folder', folder: '' } },
    use: { group: '', category: 'frame' }, wait: { quietMinutes: 45 }, quality: { threshold: 50 }, plugin: { block: '', values: {} }, tool: { tool: 'program', program: '' },
    if: { kind: 'count', value: 20 }, confirm: { text: '' }, filter: { field: 'filter', value: '' }, log: {}, notify: { items: [] },
    output: { target: 'archive', folder: '', provider: 'folder', to: '', subject: '', body: '' }
  };
  const WIDTH = 210, HEIGHT = 58;
  const ports = type => PORTS[type] || ['out'];

  const button = (label, action, cls = 'quiet-button') => {
    const b = node('button', label, cls); b.type = 'button';
    b.onclick = () => Promise.resolve(action()).catch(error => U.error('plans', error)); return b;
  };
  const field = (label, input) => { const wrap = node('label', null, 'function-field'); wrap.append(node('span', label), input); return wrap; };
  const check = (label, checked, change, disabled = false) => {
    const wrap = node('label', null, 'checkbox-field'), box = node('input'); box.type = 'checkbox'; box.checked = !!checked; box.disabled = disabled;
    box.onchange = () => change(box.checked); wrap.append(box, node('span', label)); if (disabled) wrap.classList.add('is-unavailable'); return wrap;
  };
  const input = (value, change, type = 'text') => { const el = node('input'); el.type = type; el.value = value ?? ''; el.oninput = () => change(type === 'number' ? Number(el.value) : el.value); return el; };
  const select = (value, options, change) => {
    const el = node('select');
    for (const [v, label, disabled] of options) { const o = node('option', label); o.value = v; o.disabled = !!disabled; el.append(o); }
    el.value = value; el.onchange = () => change(el.value); return el;
  };
  const chooseFolder = async title => (await P.call('archive.sources.choose', { title }))?.path || '';
  const folderRow = (value, change) => {
    const row = node('div', null, 'plans-inline'), path = node('code', value || '—', 'plans-path');
    row.append(path, button(L('choose'), async () => { const chosen = await chooseFolder(L('folder')); if (chosen) { change(chosen); path.textContent = chosen; } }));
    return row;
  };

  let view = null;  // { plan, flow, settings, data, selected, armed, root, canvas, svg, panel, ... }

  async function render(body, plan) {
    const data = await P.call('plans.automation.get', { id: plan.id });
    view = { plan, data, flow: structuredClone(data.settings.flow), enabled: data.settings.enabled, askStart: data.settings.askStart, selected: null, armed: null, dirty: false };
    const top = node('section', null, 'plans-card flow-top');
    view.pill = node('span', null, 'plans-status'); view.message = node('p', '', 'function-note flow-message');
    view.answers = node('span', null, 'plans-inline');
    view.savedNote = node('span', '', 'function-note');
    const head = node('div', null, 'plans-inline');
    head.append(check(L('autoOn'), view.enabled, v => { view.enabled = v; changed(); }), check(L('askStart'), view.askStart, v => { view.askStart = v; changed(); }), view.pill, view.answers, node('span', null, 'plans-spacer'),
      button(L('history'), showHistory), button(L('runNow'), async () => { await save(); await P.call('plans.automation.run', { id: plan.id }); await refresh(); }),
      button(L('stop'), async () => { await P.call('plans.automation.stop', { id: plan.id }); await refresh(); }),
      button(L('save'), save, 'primary-button'), view.savedNote);
    top.append(head, view.message);
    const editor = node('div', null, 'flow-editor');
    const side = node('aside', null, 'flow-side');
    view.panel = node('section', null, 'plans-card flow-settings');
    view.palette = node('section', null, 'plans-card flow-palette');
    side.append(view.panel, view.palette);
    view.canvas = node('div', null, 'flow-canvas');
    view.canvas.addEventListener('click', event => { if (event.target === view.canvas || event.target === view.svg) { if (view.armed) link(view.armed, null); pick(null); } });
    editor.append(side, view.canvas);
    body.replaceChildren(top, editor);
    showState(data.state || {});
    draw();
  }

  function changed() { view.dirty = true; view.savedNote.textContent = L('unsaved'); }
  async function save() {
    const result = await P.call('plans.automation.save', { id: view.plan.id, settings: { enabled: view.enabled, askStart: view.askStart, flow: view.flow } });
    view.flow = structuredClone(result.settings.flow); view.dirty = false; view.savedNote.textContent = L('saved');
    showState(result.state || {}); draw();
  }
  async function refresh() {
    if (!view) return;
    const data = await P.call('plans.automation.get', { id: view.plan.id });
    view.data = data; showState(data.state || {});
    if (!view.dirty) { view.flow = structuredClone(data.settings.flow); view.enabled = data.settings.enabled; view.askStart = data.settings.askStart; }
    draw();
  }

  function showState(state) {
    view.state = state;
    const status = state.status || 'off';
    view.pill.textContent = L('st_' + status);
    view.pill.dataset.status = { done: 'done', error: 'paused', off: 'paused', review: 'paused', confirm: 'paused', program: 'paused' }[status] || 'active';
    view.message.textContent = state.message || '';
    view.answers.replaceChildren();
    const starting = status === 'confirm' && GROUP_OF[view.flow.blocks.find(b => b.id === state.run?.at)?.type] === 'input';
    if (status === 'confirm') view.answers.append(answer(L(starting ? 'start' : 'yes'), true), answer(L(starting ? 'later' : 'no'), false));
    if (status === 'program') view.answers.append(answer(L('continue'), true));
  }
  const answer = (label, accept) => button(label, async () => { await P.call('plans.automation.answer', { id: view.plan.id, accept }); await refresh(); }, accept ? 'primary-button' : 'quiet-button');

  function showHistory() {
    const state = view.state || {};
    U.modal(L('history'), content => {
      if (!state.history?.length) content.append(node('p', L('noHistory'), 'function-note'));
      for (const entry of state.history || []) content.append(node('p', new Date(entry.finished * 1000).toLocaleString(i18n.locale) + ' · ' + L('st_' + entry.status) + ' · ' + entry.message));
      if (state.log?.length) {
        content.append(node('h3', L('log')));
        for (const item of state.log.slice(-40)) content.append(node('small', new Date(item.at * 1000).toLocaleTimeString(i18n.locale) + ' · ' + (L('t_' + item.block) !== 't_' + item.block ? L('t_' + item.block) : item.block) + (item.text ? ' · ' + item.text : ''), 'flow-log-line'));
      }
    });
  }

  // Beta 1.3 UI: blocks of plugins come from the switched-on plugins ("role:x" finds one by its role).
  const offered = () => view.data.steps?.blocks || [];
  const provider = block => { const key = block?.settings?.block || ''; return offered().find(b => key.startsWith('role:') ? b.role === key.slice(5) : b.id === key); };
  const title = block => block.name || (block.type === 'plugin' ? provider(block)?.name || L('t_plugin') : L('t_' + block.type));
  function unavailable(type, block) {
    if (type === 'quality') return L('soon');
    if (type === 'plugin' && block && !provider(block)) return L('noPlugin');
    return '';
  }
  const hasInput = () => view.flow.blocks.some(b => GROUP_OF[b.type] === 'input');

  function draw() { drawPalette(); drawCanvas(); drawSettings(); }

  function drawPalette() {
    const list = node('div', null, 'flow-palette-list');
    for (const [group, types] of Object.entries(GROUPS)) {
      list.append(node('small', L('g_' + group), 'flow-palette-group'));
      for (const type of types) {
        if (type === 'plugin') {  // one entry per block a plugin offers; none without plugins
          for (const offer of offered()) {
            const item = node('button', offer.name, 'flow-palette-item'); item.type = 'button'; item.dataset.group = group;
            item.title = offer.note || offer.pluginName || '';
            item.onclick = () => add('plugin', { block: offer.id, values: Object.fromEntries(offer.settings.map(x => [x.key, x.default])) });
            list.append(item);
          }
          continue;
        }
        const item = node('button', L('t_' + type), 'flow-palette-item'); item.type = 'button'; item.dataset.group = group;
        const missing = unavailable(type), blocked = group === 'input' && hasInput();
        if (missing || blocked) { item.classList.add('is-unavailable'); item.title = blocked ? L('oneInput') : missing; }
        item.disabled = blocked;
        item.onclick = () => add(type);
        list.append(item);
      }
    }
    view.palette.replaceChildren(node('h3', L('blocks')), list, node('p', L('connectHint'), 'function-note'));
  }

  function add(type, settings = null) {
    const ids = new Set(view.flow.blocks.map(b => b.id));
    let n = view.flow.blocks.length + 1; while (ids.has('b' + n)) n++;
    const lowest = Math.max(0, ...view.flow.blocks.map(b => b.y + 90));
    const block = { id: 'b' + n, type, name: '', x: 40, y: view.flow.blocks.length ? lowest : 30, settings: settings || structuredClone(DEFAULTS[type]) };
    view.flow.blocks.push(block); view.selected = block.id; changed(); draw();
  }

  function link(armed, target) {
    view.flow.links = view.flow.links.filter(l => !(l.from === armed.block && l.port === armed.port));
    if (target && target !== armed.block) view.flow.links.push({ from: armed.block, port: armed.port, to: target });
    view.armed = null; changed(); draw();
  }

  function pick(id) { view.selected = id; drawCanvas(); drawSettings(); }

  function drawCanvas() {
    const blocks = view.flow.blocks, run = view.state?.run;
    const width = Math.max(600, ...blocks.map(b => b.x + WIDTH + 40)), height = Math.max(360, ...blocks.map(b => b.y + HEIGHT + 60));
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('width', width); svg.setAttribute('height', height); svg.classList.add('flow-arrows');
    svg.innerHTML = '<defs><marker id="flow-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M2 1L8 5L2 9" fill="none" stroke="context-stroke" stroke-width="1.6" stroke-linecap="round"/></marker></defs>';
    const byId = Object.fromEntries(blocks.map(b => [b.id, b]));
    for (const l of view.flow.links) {
      const from = byId[l.from], to = byId[l.to]; if (!from || !to) continue;
      const list = ports(from.type), x1 = from.x + WIDTH * (list.indexOf(l.port) + 1) / (list.length + 1), y1 = from.y + HEIGHT;
      const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
      if (to.y >= y1 + 10) {  // below: into the top of the block
        const x2 = to.x + WIDTH / 2, y2 = to.y - 2, bend = Math.max(30, (y2 - y1) / 2);
        path.setAttribute('d', `M${x1} ${y1} C${x1} ${y1 + bend} ${x2} ${y2 - bend} ${x2} ${y2}`);
      } else {  // beside or above: into the nearer side of the block
        const right = to.x >= from.x + WIDTH / 2, x2 = right ? to.x - 2 : to.x + WIDTH + 2, y2 = to.y + HEIGHT / 2;
        path.setAttribute('d', `M${x1} ${y1} C${x1} ${y1 + 40} ${x2 + (right ? -60 : 60)} ${y2} ${x2} ${y2}`);
      }
      path.setAttribute('class', 'flow-arrow' + (l.port === 'no' ? ' is-no' : '')); path.setAttribute('marker-end', 'url(#flow-arrow)');
      svg.append(path);
    }
    view.svg = svg;
    const items = blocks.map(block => {
      const el = node('div', null, 'flow-block'); el.dataset.group = GROUP_OF[block.type];
      el.style.left = block.x + 'px'; el.style.top = block.y + 'px'; el.style.width = WIDTH + 'px';
      el.classList.toggle('is-selected', view.selected === block.id);
      el.classList.toggle('is-current', run?.at === block.id);
      el.classList.toggle('is-passed', Boolean(run?.passed?.includes(block.id)) && run?.at !== block.id);
      const missing = unavailable(block.type, block); if (missing) { el.classList.add('is-unavailable'); el.title = missing; }
      el.append(node('strong', title(block)), node('small', block.name || block.type === 'plugin' ? L('t_' + block.type) : L('g_' + GROUP_OF[block.type])));
      const row = node('div', null, 'flow-ports');
      for (const port of ports(block.type)) {
        const p = node('button', '●' + (port === 'out' ? '' : ' ' + L(port)), 'flow-port'); p.type = 'button';
        p.classList.toggle('is-armed', view.armed?.block === block.id && view.armed?.port === port);
        p.onclick = event => { event.stopPropagation(); if (view.armed?.block === block.id && view.armed.port === port) link(view.armed, null); else { view.armed = { block: block.id, port }; drawCanvas(); } };
        row.append(p);
      }
      el.append(row);
      el.addEventListener('click', () => { if (view.armed) link(view.armed, block.id); else pick(block.id); });
      drag(el, block);
      return el;
    });
    view.canvas.replaceChildren(svg, ...items);
  }

  // Blocks move by dragging; positions snap to 10 px.
  function drag(el, block) {
    el.addEventListener('pointerdown', event => {
      if (event.button !== 0 || event.target.closest('button')) return;
      const startX = event.clientX, startY = event.clientY, x = block.x, y = block.y; let moved = false;
      const move = e => {
        const dx = e.clientX - startX, dy = e.clientY - startY;
        if (!moved && Math.abs(dx) + Math.abs(dy) < 4) return;
        moved = true; block.x = Math.max(0, Math.round((x + dx) / 10) * 10); block.y = Math.max(0, Math.round((y + dy) / 10) * 10);
        el.style.left = block.x + 'px'; el.style.top = block.y + 'px';
      };
      const up = () => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up); if (moved) { changed(); el.addEventListener('click', e => e.stopPropagation(), { capture: true, once: true }); drawCanvas(); } };
      window.addEventListener('pointermove', move); window.addEventListener('pointerup', up);
    });
  }

  // Settings of the chosen block ---------------------------------------------------------------
  function drawSettings() {
    const block = view.flow.blocks.find(b => b.id === view.selected);
    if (!block) { view.panel.replaceChildren(node('h3', L('settings')), node('p', L('pick'), 'function-note')); return; }
    const s = block.settings, set = (key, value) => { s[key] = value; changed(); };
    const rename = input(block.name, v => { block.name = v; changed(); drawCanvas(); }); rename.maxLength = 60; rename.placeholder = title({ ...block, name: '' });
    const parts = [node('h3', title({ ...block, name: '' })), field(L('name'), rename)];
    const missing = unavailable(block.type, block);
    if (missing) parts.push(node('p', missing, 'function-note plans-warning'));
    const off = Boolean(missing);
    const add = (...items) => parts.push(...items);
    switch (block.type) {
      case 'import':
        add(node('small', L('source'), 'function-note'), ...['folder', 'telescope', 'cloud'].map(source => option('source', source, s.source, v => { set('source', v); drawSettings(); }, () => importOptions(s, source))));
        break;
      case 'use': {
        const groups = (view.plan.groups || []).filter(g => g.kind === 'manual');
        add(field(L('group'), select(s.group, [['', L('materials')], ...groups.map(g => [g.id, g.name])], v => set('group', v))),
          field(L('category'), select(s.category, [['', L('any')], ...['frame', 'stack', 'calibration', 'photo', 'raw', 'xisf', 'data', 'document'].map(c => [c, window.AstroArchivePlans.L('cat_' + c)])], v => set('category', v))));
        break;
      }
      case 'wait': add(field(L('minutes'), input(s.quietMinutes, v => set('quietMinutes', v), 'number'))); break;
      case 'quality': { const el = input(s.threshold, v => set('threshold', v), 'number'); el.disabled = off; add(field(L('threshold'), el)); break; }
      case 'plugin': {  // the settings the plugin describes
        const offer = provider(block);
        if (offer?.note) add(node('p', offer.note, 'function-note'));
        for (const item of offer?.settings || []) {
          const value = item.key in s.values ? s.values[item.key] : item.default, keep = v => { s.values[item.key] = v; changed(); };
          if (item.type === 'checkbox') add(check(item.label, value, keep, off));
          else { const el = input(value, v => keep(Number(v)), 'number'); el.min = item.min; el.max = item.max; add(field(item.label, el)); }
        }
        break;
      }
      case 'tool': {
        const programs = view.data.steps?.programs || [];
        add(field(L('tool'), select(s.tool, [['program', L('toolProgram')]], v => set('tool', v))));
        if (!programs.length) add(node('p', L('noPrograms'), 'function-note plans-warning'));
        add(field(L('program'), select(s.program, [['', '—'], ...programs.map(p => [p.id, p.name])], v => set('program', v))));
        break;
      }
      case 'if':
        add(field(L('condition'), select(s.kind, [['count', L('c_count')], ['excluded', L('c_excluded')]], v => set('kind', v))), field(L('value'), input(s.value, v => set('value', v), 'number')));
        break;
      case 'confirm': add(field(L('question'), input(s.text, v => set('text', v)))); break;
      case 'filter':
        add(field(L('field'), select(s.field, ['filter', 'telescope', 'object', 'exposureMin', 'exposureMax'].map(f => [f, L('f_' + f)]), v => set('field', v))), field(L('value'), input(s.value, v => set('value', v))));
        break;
      case 'log': add(node('p', L('logHint'), 'function-note')); break;
      case 'notify': add(...notices(s)); break;
      case 'output':
        add(node('small', L('target'), 'function-note'), ...['archive', 'cloud', 'folder', 'email'].map(target => option('target', target, s.target, v => { set('target', v); drawSettings(); }, () => outputOptions(s, target))),
          node('p', L('resultsHint'), 'function-note'));
        break;
    }
    parts.push(button(L('remove'), () => {
      view.flow.blocks = view.flow.blocks.filter(b => b.id !== block.id);
      view.flow.links = view.flow.links.filter(l => l.from !== block.id && l.to !== block.id);
      view.selected = null; changed(); draw();
    }, 'quiet-button flow-remove'));
    view.panel.replaceChildren(...parts);
  }

  // One choice of a block (radio) with a "Settings…" button that opens its own menu.
  function option(name, value, current, change, open) {
    const row = node('div', null, 'flow-option'), label = node('label', null, 'checkbox-field'), radio = node('input');
    radio.type = 'radio'; radio.name = 'flow-' + name; radio.checked = current === value; radio.onchange = () => change(value);
    label.append(radio, node('span', L((name === 'source' ? 's_' : 'o_') + value)));
    row.append(label, button(L('options'), open));
    return row;
  }

  function importOptions(s, source) {
    U.modal(L('s_' + source), (content, box) => {
      if (source === 'folder') {
        content.append(field(L('folder'), folderRow(s.folder, v => { s.folder = v; changed(); })),
          field(L('kind'), select(s.watchKind, [['folder', L('folder')], ['nina', 'N.I.N.A.'], ['asiair', 'ASIAIR'], ['siril', 'Siril']], v => { s.watchKind = v; changed(); })),
          check(L('ask'), s.ask, v => { s.ask = v; changed(); }));
      } else if (source === 'telescope') {
        const t = s.telescope;
        content.append(field(L('brand'), input(t.brand, v => { t.brand = v; changed(); })), field(L('model'), input(t.model, v => { t.model = v; changed(); })),
          field(L('device'), input(t.device, v => { t.device = v; changed(); })), check(L('fitsOnly'), t.fitsOnly, v => { t.fitsOnly = v; changed(); }),
          check(L('deleteAfter'), t.deleteAfter, v => { t.deleteAfter = v; changed(); }));
      } else {
        content.append(...cloud(s.cloud));
      }
      content.append(button('OK', () => box.close(), 'primary-button'));
    });
  }
  function cloud(c) {
    const note = node('p', L('direct'), 'function-note');
    return [field(L('provider'), select(c.provider, ['folder', 'onedrive', 'gdrive', 'dropbox'].map(p => [p, L('p_' + p), p !== 'folder']), v => { c.provider = v; changed(); })), note,
      field(L('folder'), folderRow(c.folder, v => { c.folder = v; changed(); }))];
  }
  function outputOptions(s, target) {
    U.modal(L('o_' + target), (content, box) => {
      if (target === 'archive') content.append(field(L('archiveFolder'), input(s.folder, v => { s.folder = v; changed(); })));
      if (target === 'cloud') content.append(...cloud(s));  // provider and folder sit on the output settings
      if (target === 'folder') content.append(field(L('folder'), folderRow(s.folder, v => { s.folder = v; changed(); })));
      if (target === 'email') {
        const body = node('textarea'); body.rows = 4; body.value = s.body; body.oninput = () => { s.body = body.value; changed(); };
        content.append(field(L('to'), input(s.to, v => { s.to = v; changed(); }, 'email')), field(L('subject'), input(s.subject, v => { s.subject = v; changed(); })), field(L('body'), body),
          node('p', L('emailHint'), 'function-note'));
      }
      content.append(button('OK', () => box.close(), 'primary-button'));
    });
  }
  function notices(s) {
    const list = node('div', null, 'flow-notices');
    const drawList = () => list.replaceChildren(...s.items.map((item, index) => {
      const row = node('div', null, 'plans-inline');
      row.append(select(item.when, ['reached', 'done', 'error'].map(w => [w, L('w_' + w)]), v => { item.when = v; changed(); }),
        input(item.text, v => { item.text = v; changed(); }), button('×', () => { s.items.splice(index, 1); changed(); drawList(); }));
      return row;
    }));
    drawList();
    return [node('small', L('notices'), 'function-note'), list, button(L('addNotice'), () => { s.items.push({ when: 'reached', text: '' }); changed(); drawList(); })];
  }

  // Notices and the green dot on "Plans" --------------------------------------------------------
  // A project that waits for an answer or has finished says so in a notice; the dot stays
  // until the finished project is opened. Nothing blinks.
  const shownNotices = new Set();
  async function projectName(id) {
    try { return (await P.call('plans.list')).plans.find(p => p.id === id)?.name || ''; } catch { return ''; }
  }
  async function notice(id, text, kind) {
    const key = id + '|' + text; if (shownNotices.has(key)) return; shownNotices.add(key);
    const box = node('div', null, 'source-notice project-notice'); box.setAttribute('role', 'status'); box.dataset.kind = kind || 'notice';
    const close = () => { box.classList.add('closing'); setTimeout(() => box.remove(), 260); shownNotices.delete(key); };
    box.append(node('strong', await projectName(id) || L('ready')), node('small', text),
      button(L('open'), () => { close(); return openProject(id); }, 'primary-button'), button(kind === 'question' ? L('later') : L('ok'), close));
    document.body.append(box);
  }
  async function openProject(id) {
    document.querySelector('[data-route="plans"]')?.click();
    await window.AstroArchivePlans.openProject(id);
  }
  async function updateDot() {
    let states = {}; try { states = await P.call('plans.automation.states'); } catch { return {}; }
    document.querySelector('[data-route="plans"]')?.classList.toggle('has-ready', Object.values(states).some(s => s.ready));
    return states;
  }
  window.addEventListener('astroarchive-python-event', event => {
    const detail = event.detail || {};
    if (detail.name === 'plans.notify') notice(detail.id, detail.text, detail.kind).catch(() => {});
    if (detail.name === 'plans.automation') updateDot().then(states => window.AstroArchivePlans?.states?.(states)).catch(() => {});
  });
  // On start: "there is work" for every project that waits for an answer.
  document.addEventListener('DOMContentLoaded', () => setTimeout(async () => {
    const states = await updateDot();
    for (const [id, s] of Object.entries(states)) if (['confirm', 'program'].includes(s.status)) notice(id, s.message, 'question');
  }, 1500));

  window.AstroArchiveFlowEditor = { render, refresh, L, updateDot };
})();
