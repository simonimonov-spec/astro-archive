// Beta 1.3 UI (в разработка, не е издание) · виж docs/BETA-1.3-UI.md
// Plans: projects for observed objects. The list of plans is on the left; the
// chosen plan shows Overview, Files, Groups and Transfer as underlined tabs.
"use strict";
(() => {
  const U = window.AstroArchiveFunctions, P = window.AstroArchivePython, i18n = window.AstroArchiveI18n;
  const { node, number: n, time } = U;
  const TEXT = {
    bg: {
      progress: 'Напредък', tasks: 'Задачи', addTask: 'Добави', taskPlaceholder: 'Нова задача…', tasksLeft: 'Остават задачи: {count}', noTasks: 'Няма задачи.',
      charts: 'Диаграми', newChart: 'Нова диаграма', metric: 'Показател', split: 'Разделяне', chartKind: 'Вид', bar: 'Стълбове', line: 'Линия',
      m_exposure: 'Часове експозиция', m_frames: 'Брой кадри', m_files: 'Брой файлове', s_filter: 'Филтър', s_night: 'Нощ', s_telescope: 'Телескоп', s_category: 'Вид файл', s_object: 'Обект',
      chartTitle: 'Заглавие', noCharts: 'Няма диаграми. Избери готова или направи нова.', presets: 'Готови:', removeChart: 'Махни',
      shown: 'Показани', noShown: 'Отбележи с окото във „Файлове“ кои снимки и графики да се виждат тук.', show: 'Покажи в прегледа', 
      intake: 'Внасяне в проекта', intakeAuto: 'Автоматично: всеки нов кадър на обектите', intakeManual: 'Ръчно: избирам проекта при внасяне', end: 'Край на проекта',
      e_never: 'Безкраен', e_goals: 'При постигнати цели', e_date: 'На дата', e_frames: 'След брой кадри', e_hours: 'След часове експозиция', endValue: 'Стойност', ended: 'Завършен на {date}',
      template: 'Започни от', blank: 'Празен проект', blankHint: 'Само име и описание; опциите се включват после.', t_iasc: 'IASC кампания', t_iascHint: 'Данни от кампанията → програма → готово ли е → архив и отчет. Името на проекта е името на кампанията.',
      t_stacking: 'Стакване с проверка', t_stackingHint: 'Телескоп → край на нощта → оценка → махни лошите → Siril → одобрение → архив.', campaign: 'Име на кампанията',
      copy: 'Копирай', paste: 'Постави', pasted: 'В проекта са добавени {count} файла (без копиране).', pasteReport: 'Добавени от архива: {linked} · внесени: {imported} · вече ги има: {duplicates} · грешки: {errors}',
      oneArchive: 'Копирани са само файловете от първия архив.', nothingToPaste: 'Няма нищо за поставяне.',
      newProject: 'Нов проект', optional: 'по желание', materials: 'Група материали', materialsDefault: 'Материали', materialsHint: 'Тук влиза всичко, внесено в проекта отвън.',
      options: 'Опции', optWork: 'Работен план', optWorkHint: 'Цели, задачи, напредък и диаграми за файловете, по които има работа.', optAuto: 'Автоматизация', optAutoHint: 'План от блокове, които програмата следва и изпълнява.',
      title: 'Планове', add: 'Нов план', empty: 'Още няма планове', emptyHint: 'Планът събира всичко от архива за избраните обекти: кадри, стакове, снимки и материали. Добави цели по филтри и свои групи.',
      choose: 'Избери план отляво или създай нов.', overview: 'Преглед', files: 'Файлове', groups: 'Групи', transfer: 'Пренасяне',
      edit: 'Редактирай', remove: 'Изтрий плана', removeText: 'Планът, групите и списъците му ще бъдат изтрити. Файловете в архива остават.', removeButton: 'Изтрий',
      name: 'Име', description: 'Описание', targets: 'Обекти', targetsHint: 'Разделени със запетая, напр. M31, NGC 7000', goals: 'Цели', goalFilter: 'Филтър (празно = общо)',
      addGoal: 'Добави цел', status: 'Състояние', active: 'Активен', paused: 'На пауза', done: 'Завършен', notes: 'Бележки', save: 'Запази', cancel: 'Откажи',
      newPlan: 'Нов план', editPlan: 'Редактиране на плана', filesCount: 'Файлове', size: 'Размер', exposure: 'Експозиция на кадрите', nights: 'Нощи',
      byFilter: 'По филтри', byType: 'По вид', recentNights: 'Последни нощи', noGoals: 'Няма цели. Добави ги от „Редактирай“.', all: 'Всички', search: 'Търси в плана…',
      addFiles: 'Добави файлове', addFilesHint: 'Внасят се в архива с обекта на плана.', toGroup: 'Към група', removeFromGroup: 'Махни от групата', selected: 'Избрани: {count}',
      more: 'Покажи още', noFiles: 'Няма файлове.', newManual: 'Нова ръчна група', newQuery: 'Нова група по филтър', manual: 'Ръчна', query: 'По филтър',
      groupName: 'Име на групата', category: 'Вид файл', filter: 'Филтър', nightFrom: 'От нощ', nightTo: 'До нощ', text: 'Съдържа текст', openGroup: 'Отвори',
      deleteGroup: 'Изтрий групата', wholePlan: 'Целият план', selection: 'Избраните файлове ({count})', what: 'Какво да се пренесе?', format: 'Формат на изображенията',
      original: 'Оригинален', copyFolder: 'Копирай в папка', copyHint: 'Копира файловете и списък с данните им (CSV) в избрана папка. Материалите отиват в подпапка „Материали“.',
      toProgram: 'Изпрати към програма', programHint: 'Копира файловете в работната папка на програмата (подпапка с името на плана) и я отваря.', noPrograms: 'Няма запазени програми. Добави ги от Настройки → Папки и програми.',
      sent: 'Пренесени са {count} файла в {folder}.', imported: 'Внесени: {imported} · вече ги има: {duplicates} · грешки: {errors}', target: 'Обект за новите файлове',
      exp: 'Експ. [s]', object: 'Обект', night: 'Нощ', type: 'Вид', name_: 'Име', back: 'Целият план', groupFiles: 'Група: {name}',
      automation: 'Автоматизация', 
      choose: 'Избери…', 
      cat_frame: 'Кадри', cat_stack: 'Стакове', cat_photo: 'Снимки', cat_calibration: 'Калибрации', cat_video: 'Видео', cat_raw: 'RAW', cat_xisf: 'XISF', cat_spectrum: 'Спектри', cat_data: 'Данни', cat_chart: 'Графики', cat_document: 'Документи', cat_log: 'Логове', cat_processed: 'Обработени', cat_solve: 'Решения на полето'
    },
    en: {
      progress: 'Progress', tasks: 'Tasks', addTask: 'Add', taskPlaceholder: 'New task…', tasksLeft: 'Tasks left: {count}', noTasks: 'No tasks.',
      charts: 'Charts', newChart: 'New chart', metric: 'Measure', split: 'Split by', chartKind: 'Kind', bar: 'Bars', line: 'Line',
      m_exposure: 'Exposure hours', m_frames: 'Frames', m_files: 'Files', s_filter: 'Filter', s_night: 'Night', s_telescope: 'Telescope', s_category: 'File type', s_object: 'Object',
      chartTitle: 'Title', noCharts: 'No charts. Pick a ready one or make a new one.', presets: 'Ready:', removeChart: 'Remove',
      shown: 'Shown', noShown: 'Mark images and charts with the eye in “Files” to show them here.', show: 'Show in the overview', 
      intake: 'Intake', intakeAuto: 'Automatic: every new frame of the objects', intakeManual: 'Manual: I choose the project when importing', end: 'Project end',
      e_never: 'Never ends', e_goals: 'When the goals are reached', e_date: 'On a date', e_frames: 'After a number of frames', e_hours: 'After exposure hours', endValue: 'Value', ended: 'Finished on {date}',
      template: 'Start from', blank: 'Blank project', blankHint: 'Only a name and a description; options are switched on later.', t_iasc: 'IASC campaign', t_iascHint: 'Campaign data → program → is it ready → archive and report. The project name is the campaign name.',
      t_stacking: 'Stacking with checks', t_stackingHint: 'Telescope → end of night → rating → drop bad frames → Siril → approval → archive.', campaign: 'Campaign name',
      copy: 'Copy', paste: 'Paste', pasted: '{count} files added to the project (nothing copied).', pasteReport: 'Added from the archive: {linked} · imported: {imported} · already there: {duplicates} · errors: {errors}',
      oneArchive: 'Only the files of the first archive were copied.', nothingToPaste: 'Nothing to paste.',
      newProject: 'New project', optional: 'optional', materials: 'Materials group', materialsDefault: 'Materials', materialsHint: 'Everything brought into the project from outside goes here.',
      options: 'Options', optWork: 'Work plan', optWorkHint: 'Goals, tasks, progress and charts for the files you have work with.', optAuto: 'Automation', optAutoHint: 'A plan of blocks the program follows and carries out.',
      title: 'Plans', add: 'New plan', empty: 'No plans yet', emptyHint: 'A plan gathers everything in the archive for its objects: frames, stacks, images and materials. Add goals per filter and your own groups.',
      choose: 'Choose a plan on the left or create a new one.', overview: 'Overview', files: 'Files', groups: 'Groups', transfer: 'Transfer',
      edit: 'Edit', remove: 'Delete plan', removeText: 'The plan, its groups and lists will be deleted. The archive files stay.', removeButton: 'Delete',
      name: 'Name', description: 'Description', targets: 'Objects', targetsHint: 'Separated by commas, e.g. M31, NGC 7000', goals: 'Goals', goalFilter: 'Filter (empty = total)',
      addGoal: 'Add goal', status: 'Status', active: 'Active', paused: 'Paused', done: 'Done', notes: 'Notes', save: 'Save', cancel: 'Cancel',
      newPlan: 'New plan', editPlan: 'Edit plan', filesCount: 'Files', size: 'Size', exposure: 'Frame exposure', nights: 'Nights',
      byFilter: 'By filter', byType: 'By type', recentNights: 'Recent nights', noGoals: 'No goals. Add them with “Edit”.', all: 'All', search: 'Search the plan…',
      addFiles: 'Add files', addFilesHint: 'They are imported into the archive with the plan object.', toGroup: 'To group', removeFromGroup: 'Remove from group', selected: 'Selected: {count}',
      more: 'Show more', noFiles: 'No files.', newManual: 'New manual group', newQuery: 'New filter group', manual: 'Manual', query: 'Filter',
      groupName: 'Group name', category: 'File type', filter: 'Filter', nightFrom: 'From night', nightTo: 'To night', text: 'Contains text', openGroup: 'Open',
      deleteGroup: 'Delete group', wholePlan: 'Whole plan', selection: 'Selected files ({count})', what: 'What should be transferred?', format: 'Image format',
      original: 'Original', copyFolder: 'Copy to a folder', copyHint: 'Copies the files and a list of their data (CSV) to a chosen folder. Materials go to a “Материали” subfolder.',
      toProgram: 'Send to a program', programHint: 'Copies the files to the program working folder (a subfolder named after the plan) and opens it.', noPrograms: 'No saved programs. Add them in Settings → Folders and programs.',
      sent: '{count} files transferred to {folder}.', imported: 'Imported: {imported} · already present: {duplicates} · errors: {errors}', target: 'Object for the new files',
      exp: 'Exp. [s]', object: 'Object', night: 'Night', type: 'Type', name_: 'Name', back: 'Whole plan', groupFiles: 'Group: {name}',
      automation: 'Automation', 
      choose: 'Choose…', 
      cat_frame: 'Frames', cat_stack: 'Stacks', cat_photo: 'Images', cat_calibration: 'Calibration', cat_video: 'Video', cat_raw: 'RAW', cat_xisf: 'XISF', cat_spectrum: 'Spectra', cat_data: 'Data', cat_chart: 'Charts', cat_document: 'Documents', cat_log: 'Logs', cat_processed: 'Processed', cat_solve: 'Plate solutions'
    }
  };
  const L = (key, values = {}) => {
    const table = String(i18n.locale || 'en').toLowerCase().startsWith('bg') ? TEXT.bg : TEXT.en;
    return String(table[key] ?? TEXT.en[key] ?? key).replace(/\{(\w+)\}/g, (m, name) => values[name] ?? m);
  };
  const CATEGORIES = ['frame', 'stack', 'calibration', 'photo', 'video', 'raw', 'xisf', 'spectrum', 'data', 'chart', 'document', 'log'];
  const $ = id => document.getElementById(id);
  const size = bytes => bytes >= 1073741824 ? n(bytes / 1073741824) + ' GB' : n(bytes / 1048576) + ' MB';
  const hours = seconds => n(seconds / 3600) + ' h';
  const fail = error => U.error('plans', error);
  const button = (label, action, cls = 'quiet-button') => {
    const b = node('button', label, cls); b.type = 'button';
    b.onclick = () => Promise.resolve(action()).catch(fail); return b;
  };
  const option = (value, label) => { const o = node('option', label); o.value = value; return o; };
  const field = (label, input) => { const wrap = node('label', null, 'function-field'); wrap.append(node('span', label), input); return wrap; };

  const state = { auto: {}, plans: [], plan: null, tab: 'overview', group: null, rows: [], total: 0, filters: { category: '', text: '' }, selected: new Map(), programs: [] };
  let built = false, list, main, detail, empty, body, tabs, head;

  function build() {
    built = true;
    const host = $('plans-content');
    const layout = node('div', null, 'plans-layout');
    const sidebar = node('aside', null, 'panel plans-sidebar');
    const top = node('div', null, 'plans-sidebar-head');
    top.append(node('h2', L('title')), button('+ ' + L('add'), chooseType, 'primary-button'));
    list = node('nav', null, 'plans-list'); list.setAttribute('aria-label', L('title'));
    sidebar.append(top, list);
    main = node('section', null, 'panel plans-main');
    empty = node('div', null, 'plans-empty');
    detail = node('div', null, 'plans-detail'); detail.hidden = true;
    head = node('header', null, 'plans-head');
    tabs = node('div', null, 'function-segmented plans-tabs'); tabs.setAttribute('role', 'group');
    for (const key of ['overview', 'files', 'groups', 'transfer', 'automation']) {
      const b = node('button', L(key)); b.type = 'button'; b.dataset.planTab = key; b.setAttribute('aria-pressed', String(key === state.tab));
      b.onclick = () => { state.tab = key; for (const other of tabs.querySelectorAll('button')) other.setAttribute('aria-pressed', String(other === b)); renderTab().catch(fail); };
      tabs.append(b);
    }
    body = node('div', null, 'plans-body');
    detail.append(head, tabs, body);
    main.append(empty, detail);
    layout.append(sidebar, main);
    host.replaceChildren(layout);
  }

  async function show() {
    if (!built) build();
    await refresh();
  }

  async function refresh() {
    const [result, settings, auto] = await Promise.all([P.call('plans.list'), P.call('python.settings.get'), P.call('plans.automation.states').catch(() => ({}))]);
    state.plans = result.plans; state.programs = settings.programs || []; state.auto = auto;
    renderList();
    // Beta 1.3 UI: the last project worked on opens by itself; without one, the first.
    const last = state.plan?.id || remembered();
    const id = state.plans.some(p => p.id === last) ? last : state.plans[0]?.id;
    if (id) await open(id, !state.plan);
    else { state.plan = null; renderEmpty(); }
  }

  function renderList() {
    list.replaceChildren(...state.plans.map(plan => {
      const item = node('button', null, 'plans-item'); item.type = 'button';
      item.setAttribute('aria-current', String(state.plan?.id === plan.id));
      const meta = node('small', [plan.targets.join(', '), plan.files + ' · ' + hours(plan.exposure)].filter(Boolean).join(' · '));
      const status = node('span', L(plan.status), 'plans-status'); status.dataset.status = plan.status;
      item.append(node('strong', plan.name), meta, status);
      const auto = state.auto[plan.id];
      if (auto && auto.status !== 'off') {  // Beta 1.3 UI: progress of the automation and "Done"
        const bar = node('div', null, 'plans-bar plans-item-bar'), fill = node('span'); fill.style.width = (auto.ready ? 100 : auto.progress || 0) + '%'; bar.append(fill);
        bar.dataset.ready = String(!!auto.ready);
        item.append(bar, node('small', auto.message || '', 'plans-item-step'));
        if (auto.ready) { status.textContent = window.AstroArchiveFlowEditor?.L('ready') || 'Done'; status.dataset.status = 'done'; }
      }
      item.onclick = () => open(plan.id).catch(fail);
      return item;
    }));
  }

  function renderEmpty() {
    detail.hidden = true; empty.hidden = false;
    empty.replaceChildren(node('div', '◎', 'plans-empty-icon'), node('h2', state.plans.length ? L('choose') : L('empty')), node('p', L('emptyHint')));
    if (!state.plans.length) empty.append(button('+ ' + L('add'), chooseType, 'primary-button'));
  }

  const remembered = () => { try { return localStorage.getItem('astroarchive.plans.last') || ''; } catch { return ''; } };
  async function open(id, reset = true) {
    state.plan = await P.call('plans.get', { id });
    try { localStorage.setItem('astroarchive.plans.last', id); } catch { /* private window */ }
    if (state.auto[id]?.ready) { state.auto[id].ready = false; P.call('plans.automation.seen', { id }).then(() => window.AstroArchiveFlowEditor?.updateDot()).catch(() => {}); }
    if (reset) { state.group = null; state.selected.clear(); selectionChanged(); state.filters = { category: '', text: '' }; }
    renderList(); empty.hidden = true; detail.hidden = false;
    // Beta 1.3 UI: the Automation tab belongs to automated projects only.
    const automation = tabs.querySelector('[data-plan-tab="automation"]');
    automation.hidden = state.plan.type !== 'auto';
    if (automation.hidden && state.tab === 'automation') { state.tab = 'overview'; for (const b of tabs.querySelectorAll('button')) b.setAttribute('aria-pressed', String(b.dataset.planTab === 'overview')); }
    renderHead();
    await renderTab();
  }

  function renderHead() {
    const plan = state.plan, title = node('div', null, 'plans-title');
    const chips = node('div', null, 'plans-chips');
    for (const target of plan.targets) chips.append(node('span', target, 'plans-chip'));
    const status = node('span', L(plan.status), 'plans-status'); status.dataset.status = plan.status; for (const option of plan.type === 'auto' ? ['optWork', 'optAuto'] : plan.type === 'work' ? ['optWork'] : []) chips.append(node('span', L(option), 'plans-chip plans-type'));
    chips.append(status);
    if (plan.endedAt) chips.append(node('span', L('ended', { date: new Date(plan.endedAt * 1000).toLocaleDateString(i18n.locale) }), 'plans-chip'));
    title.append(node('h2', plan.name), chips);
    if (plan.description) title.append(node('p', plan.description, 'function-note'));
    const actions = node('div', null, 'plans-actions');
    actions.append(button(L('edit'), () => edit(plan)), button(L('remove'), async () => {
      if (!await U.confirm(L('remove'), L('removeText'), L('removeButton'))) return;
      await P.call('plans.delete', { id: plan.id, confirmed: true }); state.plan = null; await refresh();
    }));
    head.replaceChildren(title, actions);
  }

  async function renderTab() {
    body.dataset.tab = state.tab;
    if (state.tab === 'overview') return renderOverview();
    if (state.tab === 'files') return renderFiles(true);
    if (state.tab === 'groups') return renderGroups();
    if (state.tab === 'automation') return renderAutomation();
    return renderTransfer();
  }

  // Overview -------------------------------------------------------------------------------
  function renderOverview() {
    const o = state.plan.overview;
    const tiles = node('div', null, 'plans-tiles');
    for (const [label, value] of [[L('filesCount'), n(o.files, 0)], [L('size'), size(o.bytes)], [L('exposure'), time(o.exposure)], [L('nights'), n(o.nights.length, 0)]]) {
      const tile = node('div', null, 'plans-tile'); tile.append(node('span', label), node('strong', value)); tiles.append(tile);
    }
    const goals = node('section', null, 'plans-card');
    goals.append(node('h3', L('goals')));
    if (!o.goals.length) goals.append(node('p', L('noGoals'), 'function-note'));
    for (const goal of o.goals) {
      const row = node('div', null, 'plans-goal'), ratio = Math.min(1, goal.doneHours / goal.hours);
      const bar = node('div', null, 'plans-bar'), fill = node('span'); fill.style.width = (ratio * 100).toFixed(1) + '%'; bar.append(fill);
      row.dataset.complete = String(ratio >= 1);
      row.append(node('strong', goal.filter || L('all')), bar, node('small', `${n(goal.doneHours)} / ${n(goal.hours)} h`));
      goals.append(row);
    }
    const filters = node('section', null, 'plans-card');
    filters.append(node('h3', L('byFilter')));
    for (const g of o.filters) filters.append(line(g.value || '—', `${n(g.count, 0)} · ${time(g.exposure)}`));
    const types = node('section', null, 'plans-card');
    types.append(node('h3', L('byType')));
    for (const g of o.categories) {
      const row = line(L('cat_' + g.value), `${n(g.count, 0)} · ${size(g.bytes)}`);
      row.classList.add('plans-link'); row.onclick = () => { state.filters.category = g.value; switchTab('files'); };
      types.append(row);
    }
    const nights = node('section', null, 'plans-card');
    nights.append(node('h3', L('recentNights')));
    for (const g of o.nights.slice(0, 12)) {
      const row = line(g.value, n(g.count, 0)); row.classList.add('plans-link');
      row.onclick = () => { state.filters.night = g.value; switchTab('files'); }; nights.append(row);
    }
    const grid = node('div', null, 'plans-overview');
    const simple = state.plan.type === 'simple';
    grid.append(...(simple ? [] : [progressCard(), goals]), filters, types, nights);
    const notes = state.plan.notes ? node('section', null, 'plans-card plans-notes') : null;
    if (notes) notes.append(node('h3', L('notes')), node('p', state.plan.notes));
    body.replaceChildren(tiles, galleryCard(), ...(simple ? [] : [chartsCard()]), grid, ...(notes ? [notes] : []));
  }
  // Beta 1.3 UI: progress of goals and tasks; the tasks are ticked off here.
  const savePlan = async changes => { state.plan = await P.call('plans.save', { plan: { id: state.plan.id, ...changes } }); renderOverview(); };
  function progressCard() {
    const o = state.plan.overview, tasks = state.plan.tasks.map(task => ({ ...task }));
    const card = node('section', null, 'plans-card plans-progress');
    const bar = node('div', null, 'plans-bar'), fill = node('span'); fill.style.width = (o.progress ?? 0) + '%'; bar.append(fill);
    card.append(node('h3', L('progress') + (o.progress != null ? ' · ' + o.progress + ' %' : '')), bar, node('h3', L('tasks')));
    if (o.tasksLeft) card.append(node('small', L('tasksLeft', { count: n(o.tasksLeft, 0) }), 'function-note'));
    if (!tasks.length) card.append(node('p', L('noTasks'), 'function-note'));
    for (const [index, task] of tasks.entries()) {
      const row = node('div', null, 'plans-inline plans-task'), box = node('input'); box.type = 'checkbox'; box.checked = task.done;
      box.onchange = () => { task.done = box.checked; savePlan({ tasks }).catch(fail); };
      const label = node('label', null, 'checkbox-field'); label.append(box, node('span', task.text));
      row.append(label, node('span', null, 'plans-spacer'), button('×', () => { tasks.splice(index, 1); return savePlan({ tasks }); }, 'text-button'));
      card.append(row);
    }
    const add = node('div', null, 'plans-inline'), text = node('input'); text.placeholder = L('taskPlaceholder'); text.maxLength = 200;
    const create = button(L('addTask'), () => { if (!text.value.trim()) return; tasks.push({ text: text.value.trim(), done: false }); return savePlan({ tasks }); });
    text.onkeydown = event => { if (event.key === 'Enter') create.click(); };
    add.append(text, create); card.append(add);
    return card;
  }
  // Ready charts and the user's own: measure, split and kind, drawn as simple SVG.
  const PRESETS = [{ metric: 'exposure', split: 'filter', kind: 'bar' }, { metric: 'exposure', split: 'night', kind: 'line' }, { metric: 'frames', split: 'night', kind: 'bar' }, { metric: 'files', split: 'category', kind: 'bar' }];
  const chartName = c => c.title || L('m_' + c.metric) + ' · ' + L('s_' + c.split);
  function chartsCard() {
    const charts = state.plan.charts.map(c => ({ ...c }));
    const card = node('section', null, 'plans-card plans-charts'), head = node('div', null, 'plans-inline');
    head.append(node('h3', L('charts')), node('span', null, 'plans-spacer'), node('small', L('presets')),
      ...PRESETS.map(preset => button(chartName(preset), () => savePlan({ charts: [...charts, preset] }), 'text-button')),
      button('+ ' + L('newChart'), () => editChart(charts)));
    card.append(head);
    if (!state.plan.overview.charts.length) card.append(node('p', L('noCharts'), 'function-note'));
    const grid = node('div', null, 'plans-chart-grid');
    for (const chart of state.plan.overview.charts) {
      const box = node('div', null, 'plans-chart'), top = node('div', null, 'plans-inline');
      top.append(node('strong', chartName(chart)), node('span', null, 'plans-spacer'), button(L('removeChart'), () => savePlan({ charts: charts.filter(c => c.id !== chart.id) }), 'text-button'));
      box.append(top, drawChart(chart)); grid.append(box);
    }
    card.append(grid);
    return card;
  }
  function drawChart(chart) {
    const points = chart.points, max = Math.max(0, ...points.map(p => p.value)) || 1, width = 320, height = 120, step = width / Math.max(1, points.length);
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg'); svg.setAttribute('viewBox', `0 0 ${width} ${height + 14}`); svg.classList.add('plans-chart-svg');
    const add = (tag, attrs, text) => { const el = document.createElementNS(svg.namespaceURI, tag); for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v); if (text) el.textContent = text; svg.append(el); return el; };
    const y = value => height - value / max * (height - 8);
    if (chart.kind === 'line') add('polyline', { points: points.map((p, i) => `${i * step + step / 2},${y(p.value)}`).join(' '), class: 'plans-chart-line' });
    points.forEach((p, i) => {
      const mark = chart.kind === 'line' ? add('circle', { cx: i * step + step / 2, cy: y(p.value), r: 2.5, class: 'plans-chart-dot' })
        : add('rect', { x: i * step + 2, y: y(p.value), width: Math.max(1, step - 4), height: height - y(p.value), class: 'plans-chart-bar' });
      const tip = document.createElementNS(svg.namespaceURI, 'title'); tip.textContent = `${p.label}: ${n(p.value)}`; mark.append(tip);
      if (points.length <= 12) add('text', { x: i * step + step / 2, y: height + 11, class: 'plans-chart-label' }, String(p.label).slice(0, 10));
    });
    return svg;
  }
  function editChart(charts) {
    U.modal(L('newChart'), (content, box) => {
      const pick = (values, prefix) => { const select = node('select'); select.append(...values.map(v => option(v, L(prefix + v)))); return select; };
      const metric = pick(['exposure', 'frames', 'files'], 'm_'), split = pick(['filter', 'night', 'telescope', 'category', 'object'], 's_'), kind = pick(['bar', 'line'], '');
      const title = node('input'); title.maxLength = 60;
      const grid = node('div', null, 'plans-form-grid');
      grid.append(field(L('metric'), metric), field(L('split'), split), field(L('chartKind'), kind), field(L('chartTitle'), title));
      const actions = node('div', null, 'function-actions');
      actions.append(button(L('cancel'), () => box.close()), button(L('save'), async () => {
        await savePlan({ charts: [...charts, { metric: metric.value, split: split.value, kind: kind.value, title: title.value }] }); box.close();
      }, 'primary-button'));
      content.append(grid, actions);
    });
  }
  // Files marked with the eye, in date order, with their thumbnails.
  function galleryCard() {
    const card = node('section', null, 'plans-card plans-gallery');
    card.append(node('h3', L('shown')));
    const rows = state.plan.overview.gallery;
    if (!rows.length) { card.append(node('p', L('noShown'), 'function-note')); return card; }
    const strip = node('div', null, 'plans-gallery-strip');
    for (const row of rows) {
      const item = node('button', null, 'plans-gallery-item'); item.type = 'button'; item.title = row.relative;
      const image = node('img'); image.alt = ''; image.loading = 'lazy';
      if (row.source === 'files') P.call('python.analysis.thumbnail', { id: row.id }).then(r => { if (r?.image) image.src = r.image; }).catch(() => {});
      item.append(image, node('strong', row.name), node('small', [row.night, row.filter].filter(Boolean).join(' · ')));
      if (row.source === 'files') item.onclick = () => P.image(row.id).catch(fail);
      strip.append(item);
    }
    card.append(strip);
    return card;
  }
  const line = (label, value) => { const row = node('div', null, 'plans-line'); row.append(node('span', label), node('strong', value)); return row; };
  function switchTab(key) { state.tab = key; tabs.querySelector(`[data-plan-tab="${key}"]`).click(); }

  // Files --------------------------------------------------------------------------------------
  async function load(reset) {
    const filters = Object.fromEntries(Object.entries(state.filters).filter(([, v]) => v));
    const offset = reset ? 0 : state.rows.length;
    const page = await P.call('plans.files', { id: state.plan.id, groupId: state.group?.id, filters, offset, limit: 200 });
    state.rows = reset ? page.rows : state.rows.concat(page.rows); state.total = page.total;
  }

  async function renderFiles(reset) {
    if (reset) await load(true);
    const toolbar = node('div', null, 'plans-toolbar');
    if (state.group) {
      toolbar.append(button('← ' + L('back'), () => { state.group = null; state.selected.clear(); selectionChanged(); return renderFiles(true); }, 'text-button'),
        node('strong', L('groupFiles', { name: state.group.name })));
    }
    const category = node('select');
    category.append(option('', L('all')), ...CATEGORIES.map(c => option(c, L('cat_' + c))));
    category.value = state.filters.category || ''; category.onchange = () => { state.filters.category = category.value; renderFiles(true).catch(fail); };
    const search = node('input'); search.type = 'search'; search.placeholder = L('search'); search.value = state.filters.text || '';
    let timer; search.oninput = () => { clearTimeout(timer); timer = setTimeout(() => { state.filters.text = search.value; renderFiles(true).catch(fail); }, 280); };
    toolbar.append(field(L('category'), category), search);
    if (state.filters.night) toolbar.append(button(L('night') + ': ' + state.filters.night + ' ×', () => { delete state.filters.night; return renderFiles(true); }));
    const spacer = node('span', null, 'plans-spacer'); toolbar.append(spacer);
    // Beta 1.3 UI: Copy and Paste like in the Archive. Pasted files join the open group (or "Materials")
    // as references to the archive; nothing is copied and there is no Cut in a project.
    const copy = iconButton('copy', L('copy'), copySelected), paste = iconButton('paste', L('paste'), pasteHere);
    copy.disabled = !state.selected.size; paste.id = 'plans-paste'; syncPaste(paste);
    toolbar.append(copy, paste, button('+ ' + L('addFiles'), addFiles, 'primary-button'));
    const selectionBar = node('div', null, 'plans-selection');
    const count = node('span', L('selected', { count: n(state.selected.size, 0) }));
    const manual = state.plan.groups.filter(g => g.kind === 'manual');
    const groupSelect = node('select'); groupSelect.append(option('', L('toGroup') + '…'), ...manual.map(g => option(g.id, g.name)));
    groupSelect.onchange = async () => {
      if (!groupSelect.value) return;
      await P.call('plans.items.add', { id: state.plan.id, groupId: groupSelect.value, items: refs() }).catch(fail);
      groupSelect.value = ''; state.plan = await P.call('plans.get', { id: state.plan.id });
    };
    selectionBar.append(count, groupSelect);
    if (state.group?.kind === 'manual') selectionBar.append(button(L('removeFromGroup'), async () => {
      await P.call('plans.items.remove', { id: state.plan.id, groupId: state.group.id, items: refs() }); state.selected.clear(); selectionChanged(); await renderFiles(true);
    }));
    selectionBar.hidden = !state.selected.size || (!manual.length && state.group?.kind !== 'manual');
    const scroll = node('div', null, 'plans-table');
    const table = node('table'), thead = node('thead'), headRow = node('tr'), tbody = node('tbody');
    const all = node('input'); all.type = 'checkbox'; all.checked = state.rows.length > 0 && state.rows.every(r => state.selected.has(r.id));
    all.onchange = () => { for (const r of state.rows) all.checked ? state.selected.set(r.id, r.source) : state.selected.delete(r.id); selectionChanged(); renderFiles(false).catch(fail); };
    const first = node('th'); first.append(all); headRow.append(first);
    headRow.append(node('th', '👁'));
    for (const key of ['name_', 'object', 'night', 'filter', 'exp', 'type']) headRow.append(node('th', L(key)));
    thead.append(headRow);
    for (const row of state.rows) {
      const tr = node('tr'), box = node('input'); box.type = 'checkbox'; box.checked = state.selected.has(row.id);
      box.onchange = () => { box.checked ? state.selected.set(row.id, row.source) : state.selected.delete(row.id); selectionChanged(); copy.disabled = !state.selected.size; count.textContent = L('selected', { count: n(state.selected.size, 0) }); selectionBar.hidden = !state.selected.size || (!manual.length && state.group?.kind !== 'manual'); };
      const cell = node('td'); cell.append(box);
      // Beta 1.3 UI: the eye shows the file in the overview.
      const shown = state.plan.shown.some(r => r.id === row.id), eye = node('button', shown ? '👁' : '·', 'text-button plans-eye');
      eye.type = 'button'; eye.title = L('show'); eye.setAttribute('aria-pressed', String(shown));
      eye.onclick = async () => {
        const list = state.plan.shown.filter(r => r.id !== row.id);
        if (!shown) list.push({ source: row.source, id: row.id });
        state.plan = await P.call('plans.save', { plan: { id: state.plan.id, shown: list } }).catch(fail) || state.plan;
        renderFiles(false).catch(fail);
      };
      const eyeCell = node('td'); eyeCell.append(eye);
      const name = node('td', row.name, 'plans-name'); name.title = row.relative;
      tr.append(cell, eyeCell, name, node('td', row.object || ''), node('td', row.night || ''), node('td', row.filter || ''),
        node('td', row.exposure != null ? n(row.exposure) : ''), node('td', L('cat_' + row.category)));
      tbody.append(tr);
    }
    table.append(thead, tbody); scroll.append(table);
    if (!state.rows.length) scroll.append(node('p', L('noFiles'), 'function-note plans-none'));
    const footer = node('div', null, 'plans-footer');
    footer.append(node('span', `${n(state.rows.length, 0)} / ${n(state.total, 0)}`));
    if (state.rows.length < state.total) footer.append(button(L('more'), async () => { await load(false); await renderFiles(false); }));
    body.replaceChildren(toolbar, selectionBar, scroll, footer);
  }
  const refs = () => [...state.selected].map(([id, source]) => ({ id, source }));
  // Beta 1.3 UI: the Tools panel takes the chosen archive files of the open project.
  const selectionChanged = () => window.dispatchEvent(new CustomEvent('astroarchive-selection'));
  const selectedFiles = () => [...state.selected].filter(([, source]) => source === 'files').map(([id]) => id);
  const iconButton = (icon, label, action) => {
    const b = node('button', null, 'quiet-button archive-icon-button'); b.type = 'button';
    window.AstroArchiveIcons.mount(b, icon, label); b.onclick = () => Promise.resolve(action()).catch(fail); return b;
  };
  function syncPaste(b = $('plans-paste')) {
    const clip = window.AstroArchiveSelection?.clipboard?.(); if (!b) return;
    b.disabled = !window.AstroArchiveSelection?.canPaste?.();
    if (clip) b.dataset.clip = 'copy'; else delete b.dataset.clip;
  }
  window.addEventListener('astroarchive-clipboard', () => syncPaste());
  async function copySelected() {
    const rows = state.rows.filter(r => state.selected.has(r.id));
    if (!rows.length) return;
    const same = rows.filter(r => r.archive === rows[0].archive);
    await window.AstroArchiveSelection.put(same.map(r => ({ archiveId: r.archive, relativePath: r.relative, kind: 'fits' })), false);
    if (same.length < rows.length) U.log?.(L('oneArchive'));
  }
  async function pasteHere() {
    const plan = state.plan, group = state.group?.kind === 'manual' ? state.group.id : (plan.materials || '');
    const clip = window.AstroArchiveSelection?.clipboard?.();
    if (clip) {
      const result = await P.call('plans.paste', { id: plan.id, groupId: group, archiveId: clip.archiveId, relativePaths: clip.relativePaths });
      U.log?.(L('pasted', { count: n(result.pasted, 0) }));
    } else {
      const outside = await P.call('clipboard.files.get', {}).catch(() => ({ files: [] }));
      if (!outside.files?.length) throw new Error(L('nothingToPaste'));
      const report = await P.task('plans.paste.files', { id: plan.id, groupId: group, paths: outside.files, target: plan.targets[0] || '' });
      if (!report || report.cancelled) return;
      U.modal(L('paste'), content => content.append(node('p', L('pasteReport', { linked: n(report.linked, 0), imported: n(report.imported, 0), duplicates: n(report.duplicates, 0), errors: n(report.errors.length, 0) }))));
    }
    state.plan = await P.call('plans.get', { id: plan.id });
    await renderFiles(true);
  }
  // Ctrl+C / Ctrl+V in the Files tab of a project.
  document.addEventListener('keydown', event => {
    const page = $('page-plans');
    if (!built || !page || page.hidden || state.tab !== 'files' || document.querySelector('dialog[open]') || event.target.closest?.('input,textarea,select,[contenteditable]')) return;
    if (!(event.ctrlKey || event.metaKey) || String(window.getSelection?.() || '')) return;
    const key = event.key.toLowerCase();
    if (key === 'c' && state.selected.size) { event.preventDefault(); copySelected().catch(fail); }
    if (key === 'v') { event.preventDefault(); pasteHere().catch(fail); }
  });

  async function addFiles() {
    const plan = state.plan;
    let target = plan.targets[0] || '';
    if (plan.targets.length > 1) {
      target = await new Promise(resolve => {
        let chosen = null;
        const dialog = U.modal(L('addFiles'), (content, box) => {
          const select = node('select'); select.append(...plan.targets.map(t => option(t, t)));
          const actions = node('div', null, 'function-actions');
          actions.append(button(L('cancel'), () => box.close()), button(L('addFiles'), () => { chosen = select.value; box.close(); }, 'primary-button'));
          content.append(node('p', L('addFilesHint'), 'function-note'), field(L('target'), select), actions);
        });
        dialog.addEventListener('close', () => resolve(chosen));
      });
      if (target === null) return;
    }
    const report = await P.task('plans.import', { id: plan.id, target, groupId: state.group?.kind === 'manual' ? state.group.id : '' });
    if (!report || report.cancelled) return;
    U.modal(L('addFiles'), content => content.append(node('p', L('imported', { imported: n(report.imported, 0), duplicates: n(report.duplicates, 0), errors: n(report.errors.length, 0) }))));
    await open(plan.id, false);
  }

  // Groups ---------------------------------------------------------------------------------------
  function renderGroups() {
    const toolbar = node('div', null, 'plans-toolbar');
    toolbar.append(button('+ ' + L('newManual'), () => editGroup({ kind: 'manual' })), button('+ ' + L('newQuery'), () => editGroup({ kind: 'query', filters: {} })));
    const cards = node('div', null, 'plans-groups');
    for (const group of state.plan.groups) {
      const card = node('div', null, 'plans-group');
      const summary = group.kind === 'manual' ? `${L('manual')} · ${n(group.count, 0)}` : `${L('query')} · ` + Object.entries(group.filters).map(([k, v]) => (k === 'category' ? (Array.isArray(v) ? v : [v]).map(c => L('cat_' + c)).join(', ') : v)).join(' · ');
      const actions = node('div', null, 'plans-group-actions');
      actions.append(button(L('openGroup'), () => { state.group = group; state.selected.clear(); selectionChanged(); switchTab('files'); }, 'primary-button'),
        button(L('edit'), () => editGroup(group)),
        button(L('deleteGroup'), async () => { await P.call('plans.group.delete', { id: state.plan.id, groupId: group.id }); await open(state.plan.id, false); }));
      card.append(node('strong', group.name), node('small', summary), actions);
      cards.append(card);
    }
    body.replaceChildren(toolbar, cards);
  }

  function editGroup(group) {
    U.modal(group.id ? L('edit') : (group.kind === 'manual' ? L('newManual') : L('newQuery')), (content, box) => {
      const name = node('input'); name.value = group.name || '';
      content.append(field(L('groupName'), name));
      const inputs = {};
      if (group.kind === 'query') {
        const category = node('select'); category.append(option('', L('all')), ...CATEGORIES.map(c => option(c, L('cat_' + c))));
        category.value = Array.isArray(group.filters.category) ? group.filters.category[0] : group.filters.category || '';
        inputs.category = category;
        for (const key of ['filter', 'nightFrom', 'nightTo', 'text']) { const input = node('input'); input.value = group.filters[key] || ''; if (key.startsWith('night')) input.type = 'date'; inputs[key] = input; }
        const grid = node('div', null, 'plans-form-grid');
        grid.append(field(L('category'), category), field(L('filter'), inputs.filter), field(L('nightFrom'), inputs.nightFrom), field(L('nightTo'), inputs.nightTo), field(L('text'), inputs.text));
        content.append(grid);
      }
      const actions = node('div', null, 'function-actions');
      actions.append(button(L('cancel'), () => box.close()), button(L('save'), async () => {
        const filters = Object.fromEntries(Object.entries(inputs).map(([k, input]) => [k, input.value.trim()]).filter(([, v]) => v));
        await P.call('plans.group.save', { id: state.plan.id, group: { id: group.id, name: name.value, kind: group.kind, filters } });
        box.close(); await open(state.plan.id, false);
      }, 'primary-button'));
      content.append(actions);
    });
  }

  // Transfer -------------------------------------------------------------------------------------
  function renderTransfer() {
    const scope = node('select');
    scope.append(option('', L('wholePlan')), ...state.plan.groups.map(g => option(g.id, g.name)));
    if (state.selected.size) { scope.append(option('selection', L('selection', { count: n(state.selected.size, 0) }))); scope.value = 'selection'; }
    const format = node('select');
    for (const [value, label] of [['original', L('original')], ['fits', 'FITS'], ['tiff', 'TIFF float32'], ['png', 'PNG']]) format.append(option(value, label));
    const request = extra => ({ id: state.plan.id, format: format.value, ...(scope.value === 'selection' ? { items: refs() } : scope.value ? { groupId: scope.value } : {}), ...extra });
    const done = result => { if (result && !result.cancelled) U.modal(L('transfer'), c => c.append(node('p', L('sent', { count: n(result.files.length, 0), folder: result.folder })))); };
    const fields = node('div', null, 'plans-form-grid');
    fields.append(field(L('what'), scope), field(L('format'), format));
    const copy = node('section', null, 'plans-card');
    copy.append(node('h3', L('copyFolder')), node('p', L('copyHint'), 'function-note'), button(L('copyFolder'), async () => done(await P.task('plans.export', request({}))), 'primary-button'));
    const program = node('section', null, 'plans-card');
    program.append(node('h3', L('toProgram')), node('p', L('programHint'), 'function-note'));
    if (state.programs.length) {
      const select = node('select'); select.append(...state.programs.map(p => option(p.id, p.name)));
      const row = node('div', null, 'plans-inline'); row.append(select, button(L('toProgram'), async () => done(await P.task('plans.export', request({ programId: select.value }))), 'primary-button'));
      program.append(row);
    } else program.append(node('p', L('noPrograms'), 'function-note'));
    const cards = node('div', null, 'plans-overview'); cards.append(copy, program);
    body.replaceChildren(fields, cards);
  }

  // Automation: the scheme of blocks lives in flow-editor.js (Beta 1.3 UI).
  const renderAutomation = () => window.AstroArchiveFlowEditor.render(body, state.plan);

  // Plan editor ------------------------------------------------------------------------------------
  // Beta 1.3 UI: a new project needs only a name; the description is optional.
  // Work plan and automation are options switched on later in "Edit".
  function chooseType() {
    U.modal(L('newProject'), (content, box) => {
      box.classList.add('plans-dialog');
      const name = node('input'); name.maxLength = 80;
      const description = node('textarea'); description.rows = 4; description.maxLength = 600;
      const materials = node('input'); materials.maxLength = 60; materials.value = L('materialsDefault');
      // A ready scheme of blocks (template) or a blank project.
      let template = '';
      const nameField = field(L('name'), name);
      const cards = node('div', null, 'flow-cards plans-templates');
      for (const [key, icon, title, hint] of [['', '◎', 'blank', 'blankHint'], ['iasc', '⇄', 't_iasc', 't_iascHint'], ['stacking', '⟳', 't_stacking', 't_stackingHint']]) {
        const card = node('button', null, 'flow-card'); card.type = 'button'; card.setAttribute('aria-pressed', String(key === template));
        card.append(node('span', icon), node('strong', L(title)), node('small', L(hint)));
        card.onclick = () => { template = key; for (const c of cards.children) c.setAttribute('aria-pressed', String(c === card)); nameField.firstChild.textContent = L(key === 'iasc' ? 'campaign' : 'name'); };
        cards.append(card);
      }
      const actions = node('div', null, 'function-actions');
      actions.append(button(L('cancel'), () => box.close()), button(L('save'), async () => {
        if (template) {
          const plan = await P.call('plans.template', { template, name: name.value, description: description.value, materials: materials.value });
          box.close(); state.plan = plan; state.tab = 'automation'; await refresh(); switchTab('automation'); return;
        }
        const plan = await P.call('plans.save', { plan: { type: 'simple', name: name.value, description: description.value } });
        if (materials.value.trim()) {
          const group = await P.call('plans.group.save', { id: plan.id, group: { name: materials.value, kind: 'manual' } });
          await P.call('plans.save', { plan: { id: plan.id, materials: group.id } });
        }
        box.close(); state.plan = plan; await refresh();
      }, 'primary-button'));
      name.addEventListener('keydown', event => { if (event.key === 'Enter') actions.lastChild.click(); });
      content.append(node('small', L('template'), 'function-note'), cards, nameField, field(L('description') + ' (' + L('optional') + ')', description),
        field(L('materials'), materials), node('p', L('materialsHint'), 'function-note'), actions);
      setTimeout(() => name.focus());
    });
  }

  async function edit(plan) {
    // Options: automation always comes with the work plan.
    const opts = { work: plan.type !== 'simple', auto: plan.type === 'auto' };
    const facets = await P.call('archive.search.facets', {}).catch(() => ({ object: [], filter: [] }));
    U.modal(plan ? L('editPlan') : L('newPlan'), (content, box) => {
      box.classList.add('plans-dialog');
      const name = node('input'); name.value = plan?.name || '';
      const description = node('textarea'); description.rows = 3; description.value = plan?.description || '';
      const targets = node('input'); targets.value = (plan?.targets || []).join(', '); targets.placeholder = L('targetsHint');
      targets.setAttribute('list', 'plans-objects');
      const objects = node('datalist'); objects.id = 'plans-objects'; objects.append(...(facets.object || []).map(o => option(o, o)));
      const status = node('select'); for (const s of ['active', 'paused', 'done']) status.append(option(s, L(s))); status.value = plan?.status || 'active';
      const notes = node('textarea'); notes.rows = 3; notes.value = plan?.notes || '';
      const goals = (plan?.goals || []).map(g => ({ ...g }));
      const goalList = node('div', null, 'plans-goal-editor');
      const filterList = node('datalist'); filterList.id = 'plans-filters'; filterList.append(...(facets.filter || []).map(f => option(f, f)));
      const drawGoals = () => goalList.replaceChildren(...goals.map((goal, index) => {
        const row = node('div', null, 'plans-inline'), filter = node('input'), value = node('input');
        filter.value = goal.filter || ''; filter.placeholder = L('goalFilter'); filter.setAttribute('list', 'plans-filters'); filter.oninput = () => { goal.filter = filter.value; };
        value.type = 'number'; value.min = '0.1'; value.step = '0.5'; value.value = goal.hours ?? 1; value.oninput = () => { goal.hours = Number(value.value); };
        row.append(filter, value, node('span', 'h'), button('×', () => { goals.splice(index, 1); drawGoals(); }));
        return row;
      }));
      drawGoals();
      const grid = node('div', null, 'plans-form-grid');
      grid.append(field(L('name'), name), field(L('status'), status), field(L('targets'), targets), field(L('description'), description));
      const goalsBlock = node('div'); goalsBlock.append(node('h3', L('goals')), goalList, button('+ ' + L('addGoal'), () => { goals.push({ filter: '', hours: 1 }); drawGoals(); }));
      // Automated projects: how files join and when the project ends.
      const intake = node('select'); intake.append(option('auto', L('intakeAuto')), option('manual', L('intakeManual'))); intake.value = plan?.intake || 'auto';
      const endKind = node('select'); endKind.append(...['never', 'goals', 'date', 'frames', 'hours'].map(k => option(k, L('e_' + k)))); endKind.value = plan?.end?.kind || 'never';
      const endValue = node('input'); endValue.value = plan?.end?.value ?? '';
      const endField = field(L('endValue'), endValue);
      const syncEnd = () => { endField.hidden = !['date', 'frames', 'hours'].includes(endKind.value); endValue.type = endKind.value === 'date' ? 'date' : 'number'; };
      endKind.onchange = syncEnd; syncEnd();
      const autoBlock = node('div', null, 'plans-form-grid'); autoBlock.append(field(L('intake'), intake), field(L('end'), endKind), endField);
      const optionBox = (label, hint, key) => {
        const wrap = node('label', null, 'checkbox-field'), box = node('input'); box.type = 'checkbox';
        box.onchange = () => { opts[key] = box.checked; if (key === 'work' && !box.checked) opts.auto = false; if (key === 'auto' && box.checked) opts.work = true; sync(); };
        wrap.append(box, node('span', label)); wrap.title = hint; return [wrap, box];
      };
      const [workField, workBox] = optionBox(L('optWork'), L('optWorkHint'), 'work'), [autoField, autoBox] = optionBox(L('optAuto'), L('optAutoHint'), 'auto');
      const optionsBlock = node('div'); optionsBlock.append(node('h3', L('options')), workField, node('small', L('optWorkHint'), 'function-note'), autoField, node('small', L('optAutoHint'), 'function-note'));
      const sync = () => { workBox.checked = opts.work; autoBox.checked = opts.auto; goalsBlock.hidden = !opts.work; autoBlock.hidden = !opts.auto; };
      sync();
      const actions = node('div', null, 'function-actions');
      actions.append(button(L('cancel'), () => box.close()), button(L('save'), async () => {
        const type = opts.auto ? 'auto' : opts.work ? 'work' : 'simple';
        const saved = await P.call('plans.save', { plan: { id: plan.id, type, name: name.value, description: description.value, status: status.value, notes: notes.value,
          targets: targets.value.split(',').map(v => v.trim()).filter(Boolean), goals: goals.filter(g => g.hours > 0),
          ...(type === 'auto' ? { intake: intake.value, end: { kind: endKind.value, value: endValue.value || null } } : {}) } });
        box.close(); state.plan = saved; await refresh();
      }, 'primary-button'));
      content.append(objects, filterList, grid, optionsBlock, goalsBlock, autoBlock, field(L('notes'), notes), actions);
    });
  }

  window.addEventListener('astroarchive-python-event', event => {
    const name = event.detail?.name;
    if (built && (name === 'plans.changed' || name === 'archive.changed') && !$('page-plans').hidden && state.tab !== 'automation') refresh().catch(() => {});
    if (built && name === 'plans.automation' && state.plan?.id === event.detail.id && state.tab === 'automation' && !$('page-plans').hidden && !document.querySelector('dialog[open]')) window.AstroArchiveFlowEditor.refresh().catch(() => {});
  });

  // From a notice: a clean start in that project (no group or filters left from another one).
  async function openProject(id) { if (!built) build(); await refresh(); await open(id); }
  const states = map => { state.auto = map || {}; if (built) renderList(); };
  window.AstroArchivePlans = { show, refresh, L, openProject, states, selectedFiles, currentPlan: () => state.plan?.id || '' };
})();
