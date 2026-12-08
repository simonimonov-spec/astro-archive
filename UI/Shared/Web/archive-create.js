/* Beta 1.3 UI (в разработка, не е издание) · виж docs/BETA-1.3-UI.md */
"use strict";
// "Създай архив" (layout B): templates on the left, settings in the middle,
// a live example tree on the right and a bottom bar with the database folder
// and the main action. The same editor changes an existing archive.
// API: window.AstroArchiveCreate.open({archive, onSaved}).
(() => {
  const U = window.AstroArchiveFunctions, { node } = U;
  const t = (key, params) => window.AstroArchiveI18n.t(key, params);
  const call = (method, params = {}) => window.AstroArchivePython.call(method, params);
  const clone = value => value == null ? value : structuredClone(value);
  const message = error => error?.message || String(error);
  const ICONS = { frames: '▦', stacks: '◫', photos: '▣', smart: '✦', planetary: '◐', photometry: '⌁', spectroscopy: '≋', mixed: '⧉', documents: '▤' };
  const FIELDS = ['object', 'night', 'year', 'telescope', 'camera', 'filter', 'imagetype', 'exposure', 'gain', 'binning', 'kind', 'tag', 'otype', 'constellation', 'plan'];
  const LEVEL_ICONS = { telescope: 'telescope', object: 'object', night: 'day' };
  const STORAGE = [['folder', '▤'], ['program', '⌂'], ['reference', '⇢']];
  const STYLES = ['tree', 'type', 'flat'];
  // Stored names of the base archives (backend defaults); shown text goes through i18n (archive.frames …).
  const BASE_NAMES = { frames: 'Архив на кадри', stacks: 'Архив на стакове', photos: 'Архив на снимки' };
  const KINDS = Object.keys(BASE_NAMES);
  const LATIN = { а: 'a', б: 'b', в: 'v', г: 'g', д: 'd', е: 'e', ж: 'zh', з: 'z', и: 'i', й: 'y', к: 'k', л: 'l', м: 'm', н: 'n', о: 'o', п: 'p', р: 'r', с: 's', т: 't', у: 'u', ф: 'f', х: 'h', ц: 'ts', ч: 'ch', ш: 'sh', щ: 'sht', ъ: 'a', ь: 'y', ю: 'yu', я: 'ya' };
  const FIRST_RUN_KEY = 'astroarchive.createArchive.shown';
  let formatsCache = null, firstRunDone = false;

  const styleOf = structure => structure?.style || 'tree';
  const makeLevel = (field, columns) => ({ field, formula: '{' + field + '}', icon: LEVEL_ICONS[field] || 'folder', columns: clone(columns) || ['frames', 'totalExposure', 'size'] });
  const fieldLabel = id => FIELDS.includes(id) ? t('create.field.' + id) : (window.AstroArchiveArchiveSchema?.fieldTitle?.(id, id) || id);
  const formatLabel = group => { const key = 'create.format.' + group.id, text = t(key); return text === key ? group.label : text; };
  const templateName = tpl => tpl.builtIn ? t('create.tpl.' + tpl.id) : tpl.name;
  const templateHint = tpl => tpl.builtIn ? t('create.tplHint.' + tpl.id)
    : styleOf(tpl.structure) === 'tree' ? (tpl.structure.levels || []).map(level => fieldLabel(level.field)).join(' › ') : t('create.style.' + styleOf(tpl.structure));

  // A new id from the name: Latin letters, digits and dashes, never a reserved or taken id.
  function slug(name, taken) {
    let base = [...String(name).toLowerCase()].map(c => LATIN[c] ?? c).join('').normalize('NFKD').replace(/[̀-ͯ]/g, '')
      .replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40).replace(/-+$/, '') || 'archive';
    if (Object.hasOwn(BASE_NAMES, base) || /^(shared|plugin|user)(-|$)/.test(base)) base = 'archive-' + base;
    let id = base, count = 2;
    while (taken.has(id)) id = `${base}-${count++}`;
    return id;
  }
  async function loadFormats() {
    if (!formatsCache) formatsCache = await call('archive.formats.list');
    return formatsCache;
  }
  function segmented(options, current, onPick, label) {
    const group = node('div', null, 'function-segmented ac-seg'); group.setAttribute('role', 'group');
    if (label) group.setAttribute('aria-label', label);
    const set = value => { for (const b of group.querySelectorAll('button')) b.setAttribute('aria-pressed', String(b.dataset.value === value)); };
    for (const [value, text] of options) {
      const b = node('button', text); b.type = 'button'; b.dataset.value = value;
      b.onclick = () => { set(value); onPick(value); }; group.append(b);
    }
    set(current); group.set = set; return group;
  }
  function card(icon, title, hint, tip) {
    const b = node('button', null, 'flow-card ac-card'); b.type = 'button'; b.setAttribute('aria-pressed', 'false');
    b.append(node('span', icon), node('strong', title), node('small', hint));
    if (tip) b.title = tip;
    return b;
  }
  function section(title, ...content) {
    const details = node('details', null, 'ac-section'); details.open = true;
    const body = node('div', null, 'ac-section-body'); body.append(...content);
    details.append(node('summary', title), body); return details;
  }
  function askName() {
    return new Promise(resolve => {
      let result = null;
      const dialog = U.modal(t('create.saveTemplate'), (body, box) => {
        box.classList.add('ac-small-dialog');
        const field = node('label', null, 'settings-field'), input = node('input');
        input.type = 'text'; input.maxLength = 80; field.append(node('span', t('create.templateName')), input);
        const actions = node('div', null, 'function-actions ac-small-actions');
        const cancel = node('button', t('settings.cancel'), 'quiet-button'), accept = node('button', t('create.save'), 'primary-button');
        cancel.type = accept.type = 'button'; cancel.onclick = () => box.close();
        accept.onclick = () => { result = input.value.trim() || null; box.close(); };
        input.addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); accept.click(); } });
        actions.append(cancel, accept); body.append(field, actions); setTimeout(() => input.focus());
      });
      dialog.addEventListener('close', () => resolve(result));
    });
  }

  async function open({ archive = null, onSaved } = {}) {
    const editing = !!archive;
    const [list, formats, location] = await Promise.all([call('archive.templates.list'), loadFormats(),
      call('data.location.get').catch(() => null)]);
    let templates = list;
    const groupIds = formats.map(group => group.id);
    const builtIn = templates.filter(tpl => tpl.builtIn);
    const state = {
      name: archive?.name || '', nameTouched: editing, template: archive?.template || null, templateApplied: false,
      type: archive?.type || 'frames', storage: archive?.storage || 'folder', path: archive?.path || '',
      importDefault: archive?.importDefault === 'move' ? 'move' : 'copy',
      accepts: archive ? clone(archive.accepts ?? null) : null, structure: clone(archive?.structure) || null,
      treeLevels: null, acceptsTouched: false, structureTouched: false, typeChanged: false
    };
    // The kind the backend sorts by today (structure.schema: type, else id; unknown → frames).
    const storedKind = KINDS.includes(archive?.type ?? archive?.id) ? (archive?.type ?? archive?.id) : 'frames';
    const isBase = editing && KINDS.includes(archive.id);
    let unsupported = {}, exampleTimer = 0, exampleSeq = 0;

    // In edit mode the type is kept; it changes only through confirmType below.
    function applyTemplate(tpl) {
      Object.assign(state, { template: tpl.id, templateApplied: true, accepts: clone(tpl.accepts ?? null),
        structure: clone(tpl.structure), acceptsTouched: true, structureTouched: true });
      if (!editing) state.type = tpl.type;
      if (!state.nameTouched) state.name = templateName(tpl);
      resetTreeLevels();
    }
    function resetTreeLevels() {
      state.treeLevels = styleOf(state.structure) === 'tree' && state.structure.levels?.length ? state.structure.levels : [makeLevel('object')];
    }
    if (!editing) applyTemplate(builtIn.find(tpl => tpl.id === 'frames') || builtIn[0]);
    else {
      state.type = storedKind;
      // No stored structure: the backend sorts by the legacy preset of its kind, so show that (no style), not a template.
      if (!state.structure) {
        const { style, ...rest } = clone((builtIn.find(tpl => tpl.id === storedKind) || builtIn[0]).structure);
        state.structure = { version: 1, preset: storedKind, ...rest };
      }
      resetTreeLevels();
    }
    const touchStructure = () => { state.structureTouched = true; state.structure.style ||= 'tree'; };
    // A legacy structure (no style) is sent as it is until the user changes it, so the example matches the real sorting.
    const currentStructure = () => clone(state.structure);

    const dialog = U.modal(t(editing ? 'create.editTitle' : 'create.title'), (body, box) => {
      box.classList.add('archive-create-dialog'); box.dataset.pane = 'settings';
      box.addEventListener('close', () => { clearTimeout(exampleTimer); exampleSeq++; });
      body.classList.add('ac-body');
      const grid = node('div', null, 'ac-grid'), bar = node('footer', null, 'ac-bar');
      body.append(grid, bar);

      // Left: templates.
      const left = node('section', null, 'ac-col ac-templates'); left.setAttribute('aria-label', t('create.templates'));
      const builtInHost = node('div', null, 'ac-card-list'), ownHost = node('div', null, 'ac-card-list');
      const saveTemplate = node('button', t('create.saveTemplate'), 'quiet-button'); saveTemplate.type = 'button';
      left.append(node('h3', t('create.templates')), builtInHost, node('h3', t('create.myTemplates')), ownHost, saveTemplate);
      const shared = sharedCard(); if (shared) left.append(shared);

      // Middle: settings. Narrow windows switch between settings and tree with tabs.
      const tabs = segmented([['settings', t('create.settingsTab')], ['tree', t('create.treeTab')]], 'settings', pane => { box.dataset.pane = pane; }, t('create.title'));
      tabs.classList.add('ac-pane-tabs');
      const middle = node('section', null, 'ac-col ac-settings'); middle.setAttribute('aria-label', t('create.settingsTab'));
      const nameInput = node('input'); nameInput.type = 'text'; nameInput.maxLength = 80; nameInput.value = state.name;
      nameInput.placeholder = t('create.namePlaceholder'); nameInput.setAttribute('aria-label', t('create.name'));
      nameInput.oninput = () => { state.name = nameInput.value; state.nameTouched = true; };
      const storageHost = node('div', null, 'ac-card-list ac-storage');
      const folderRow = node('div', null, 'ac-folder'), folderPath = node('span', null, 'ac-path');
      const chooseFolder = node('button', t('create.chooseFolder'), 'quiet-button'); chooseFolder.type = 'button';
      folderRow.append(chooseFolder, folderPath);
      const folderSection = section(t('create.folder'), folderRow);
      const chips = node('div', null, 'ac-chips'), acceptsNote = node('p', t('create.acceptsNone'), 'ac-note ac-warning');
      const styleTabs = segmented(STYLES.map(style => [style, t('create.style.' + style)]), styleOf(state.structure), setStyle, t('create.style'));
      const levelsHost = node('div', null, 'ac-levels'), levelButtons = node('div', null, 'ac-level-buttons');
      const addLevel = node('button', t('create.addLevel'), 'quiet-button'), removeLevel = node('button', t('create.removeLevel'), 'quiet-button');
      addLevel.type = removeLevel.type = 'button'; levelButtons.append(addLevel, removeLevel);
      const levelsSection = section(t('create.levels'), levelsHost, levelButtons);
      const importTabs = segmented([['copy', t('create.copy')], ['move', t('create.move')]], state.importDefault, value => { state.importDefault = value; }, t('create.importDefault'));
      const importSection = section(t('create.importDefault'), importTabs);
      middle.append(section(t('create.name'), nameInput), section(t('create.storage'), storageHost), folderSection,
        section(t('create.accepts'), chips, acceptsNote), section(t('create.style'), styleTabs), levelsSection, importSection);

      // Right: the live example tree.
      const right = node('section', null, 'ac-col ac-tree'); right.setAttribute('aria-label', t('create.treeTab'));
      const treeBody = node('div', null, 'ac-tree-body');
      right.append(node('h3', t('create.example')), treeBody);
      grid.append(left, tabs, middle, right);

      // Bottom bar: database on the left, the main action on the right.
      const db = node('div', null, 'ac-db'), dbText = node('span', null, 'ac-db-text');
      const changeDb = node('button', t('create.changeDatabase'), 'quiet-button'); changeDb.type = 'button';
      db.append(dbText, changeDb);
      const problemLine = node('p', null, 'ac-problem'); problemLine.setAttribute('role', 'alert'); problemLine.hidden = true;
      const actions = node('div', null, 'ac-actions');
      const cancel = node('button', t('settings.cancel'), 'quiet-button'), action = node('button', t(editing ? 'create.save' : 'create.create'), 'primary-button');
      cancel.type = action.type = 'button'; cancel.onclick = () => box.close(); action.onclick = () => save();
      actions.append(cancel, action); bar.append(db, problemLine, actions);

      function problem(text) { problemLine.textContent = text || ''; problemLine.hidden = !text; problemLine.title = text || ''; }

      function renderTemplates() {
        const selectedCard = tpl => {
          const b = card(tpl.builtIn ? ICONS[tpl.id] || '▦' : '☆', templateName(tpl), templateHint(tpl));
          b.classList.add('ac-template'); b.dataset.template = tpl.id; b.title = templateHint(tpl);
          b.setAttribute('aria-pressed', String(state.template === tpl.id));
          b.onclick = () => pickTemplate(tpl);
          return b;
        };
        builtInHost.replaceChildren(...templates.filter(tpl => tpl.builtIn).map(selectedCard));
        const own = templates.filter(tpl => !tpl.builtIn);
        ownHost.replaceChildren(...(own.length ? own.map(tpl => {
          const row = node('div', null, 'ac-own'), remove = node('button', null, 'icon-button ac-own-remove');
          remove.type = 'button'; window.AstroArchiveIcons.mount(remove, 'close', t('create.deleteTemplate', { name: tpl.name }));
          remove.onclick = async () => {
            if (!(await U.confirm(t('create.deleteTemplate', { name: tpl.name }), t('create.deleteTemplateQuestion', { name: tpl.name }), t('create.delete')))) return;
            try { await call('archive.templates.delete', { id: tpl.id }); templates = await call('archive.templates.list'); if (state.template === tpl.id) state.template = null; renderTemplates(); }
            catch (error) { problem(message(error)); }
          };
          row.append(selectedCard(tpl), remove); return row;
        }) : [node('p', t('create.noMyTemplates'), 'ac-note')]));
      }
      async function pickTemplate(tpl) {
        if (editing) {
          // An existing archive: the layout changes only after a question; the type stays unless confirmed separately.
          if (!(await U.confirm(t('create.applyTemplate', { name: templateName(tpl) }), t('create.applyTemplateBody'), t('create.applyTemplateAction')))) return;
          applyTemplate(tpl);
          if (!isBase && tpl.type !== state.type && KINDS.includes(tpl.type)) await confirmType(tpl.type);
        } else applyTemplate(tpl);
        nameInput.value = state.name; problem(''); renderAll();
      }
      // Base slots (frames/stacks/photos) never change type: FITS routing depends on them.
      async function confirmType(kind) {
        const from = t('create.kind.' + state.type), to = t('create.kind.' + kind);
        if (!(await U.confirm(t('create.changeType'), t('create.changeTypeBody', { from, to }), t('create.changeTypeAction', { to })))) return;
        state.type = kind; state.typeChanged = kind !== storedKind;
      }
      saveTemplate.onclick = async () => {
        const name = await askName(); if (!name) return;
        try {
          const saved = await call('archive.templates.save', { name, archive: { type: state.type, accepts: clone(state.accepts), structure: currentStructure() } });
          templates = await call('archive.templates.list'); state.template = saved?.id || state.template; renderTemplates(); problem('');
        } catch (error) { problem(message(error)); }
      };

      function renderStorage() {
        storageHost.replaceChildren(...STORAGE.map(([value, icon]) => {
          const b = card(icon, t('create.storage.' + value), t('create.storage.' + value + 'Hint'), t('create.storage.' + value + 'Tip'));
          b.dataset.storage = value; b.setAttribute('aria-pressed', String(state.storage === value));
          // Changing the storage of an existing archive does not move its files, so it stays fixed here.
          b.disabled = editing && state.storage !== value;
          if (editing) b.title += ' ' + t('create.storageLocked');
          b.onclick = () => { if (editing) return; state.storage = value; renderAll(); };
          return b;
        }));
        folderSection.hidden = state.storage !== 'folder';
        folderPath.textContent = state.path || t('create.noFolder'); folderPath.title = state.path || '';
        importSection.hidden = state.storage === 'reference';
      }
      chooseFolder.onclick = async () => {
        try { const chosen = await call('customization.folder.choose'); if (chosen?.path) { state.path = chosen.path; problem(''); renderStorage(); } }
        catch (error) { if (!error?.cancelled) problem(message(error)); }
      };

      function renderChips() {
        chips.replaceChildren(...formats.map(group => {
          const b = node('button', formatLabel(group), 'quiet-button ac-chip'); b.type = 'button';
          b.setAttribute('aria-pressed', String(state.accepts == null || state.accepts.includes(group.id)));
          b.onclick = () => {
            const chosen = new Set(state.accepts ?? groupIds);
            if (chosen.has(group.id)) chosen.delete(group.id); else chosen.add(group.id);
            state.accepts = groupIds.filter(id => chosen.has(id)); state.acceptsTouched = true;
            renderChips(); changed();
          };
          return b;
        }));
        acceptsNote.hidden = !(state.accepts && !state.accepts.length);
      }

      function setStyle(style) {
        if (style === styleOf(state.structure)) return;
        touchStructure();
        if (styleOf(state.structure) === 'tree') state.treeLevels = state.structure.levels;
        state.structure.style = style;
        state.structure.levels = style === 'tree' ? (state.treeLevels?.length ? state.treeLevels : [makeLevel('object')]) : [];
        renderLevels(); changed();
      }
      function renderLevels() {
        styleTabs.set(styleOf(state.structure));
        const tree = styleOf(state.structure) === 'tree';
        levelsSection.hidden = !tree;
        if (!tree) return;
        const levels = state.structure.levels;
        levelsHost.replaceChildren(...levels.map((level, index) => {
          const box_ = node('div', null, 'ac-level-box'), row = node('div', null, 'ac-level');
          const select = node('select'); select.setAttribute('aria-label', t('create.level', { level: index + 1 }));
          for (const id of FIELDS.includes(level.field) ? FIELDS : [level.field, ...FIELDS]) select.append(new Option(fieldLabel(id), id));
          select.value = level.field;
          select.onchange = () => { touchStructure(); levels[index] = makeLevel(select.value, level.columns); renderLevels(); changed(); };
          const warn = node('button', '!', 'icon-button ac-warn'); warn.type = 'button'; warn.dataset.field = level.field;
          warn.setAttribute('aria-expanded', 'false'); warn.hidden = true;
          const note = node('p', null, 'ac-level-note'); note.hidden = true;
          warn.onclick = () => { note.hidden = !note.hidden; warn.setAttribute('aria-expanded', String(!note.hidden)); };
          row.append(node('span', String(index + 1), 'ac-level-num'), select, warn); box_.append(row, note);
          return box_;
        }));
        addLevel.disabled = levels.length >= 8; removeLevel.disabled = levels.length <= 1;
        applyUnsupported();
      }
      addLevel.onclick = () => {
        const levels = state.structure.levels; if (levels.length >= 8) return;
        touchStructure(); levels.push(makeLevel(FIELDS.find(id => !levels.some(level => level.field === id)) || 'object'));
        renderLevels(); changed();
      };
      removeLevel.onclick = () => {
        const levels = state.structure.levels; if (levels.length <= 1) return;
        touchStructure(); levels.pop(); renderLevels(); changed();
      };
      // "!" next to a level: some accepted formats cannot fill this field by themselves.
      function applyUnsupported() {
        for (const warn of levelsHost.querySelectorAll('.ac-warn')) {
          const items = unsupported[warn.dataset.field] || [], note = warn.closest('.ac-level-box').querySelector('.ac-level-note');
          warn.hidden = !items.length; warn.title = t('create.unsupportedTip');
          warn.setAttribute('aria-label', t('create.unsupportedTip'));
          note.textContent = t('create.unsupported', { field: fieldLabel(warn.dataset.field), formats: items.map(item => formatLabel(item)).join(', ') });
          if (!items.length) { note.hidden = true; warn.setAttribute('aria-expanded', 'false'); }
        }
      }

      function changed() { clearTimeout(exampleTimer); exampleTimer = setTimeout(loadExample, 250); }
      async function loadExample() {
        const seq = ++exampleSeq;
        if (state.accepts && !state.accepts.length) { unsupported = {}; applyUnsupported(); drawTree([], t('create.acceptsNone')); return; }
        treeBody.setAttribute('aria-busy', 'true');
        try {
          const result = await call('archive.structure.example', { structure: currentStructure(), accepts: clone(state.accepts) });
          if (seq !== exampleSeq) return;
          unsupported = result?.unsupported || {}; applyUnsupported(); drawTree(result?.paths || []);
        } catch (error) {
          if (seq !== exampleSeq) return;
          unsupported = {}; applyUnsupported(); drawTree([], message(error));
        } finally { if (seq === exampleSeq) treeBody.removeAttribute('aria-busy'); }
      }
      function drawTree(paths, text) {
        if (!paths.length) { treeBody.replaceChildren(node('p', text || t('create.treeEmpty'), 'ac-note')); return; }
        const root = new Map();
        for (const path of paths) {
          let level = root; const parts = String(path).split('/').filter(Boolean);
          parts.forEach((part, index) => {
            if (index === parts.length - 1) { if (!level.has(part)) level.set(part, null); return; }
            let next = level.get(part);
            if (!(next instanceof Map)) { next = new Map(); level.set(part, next); }
            level = next;
          });
        }
        const draw = map => {
          const ul = node('ul', null, 'ac-tree-list');
          for (const [name, children] of map) {
            const li = node('li'), label = node('span', name, children ? 'ac-node ac-dir' : 'ac-node ac-file');
            label.title = name; li.append(label); if (children) li.append(draw(children)); ul.append(li);
          }
          return ul;
        };
        treeBody.replaceChildren(draw(root));
      }

      function renderDb(value) {
        dbText.textContent = t('create.database', { folder: value?.folder || '—' }) + (value?.pending ? ' ' + t('create.databasePending') : '');
        dbText.title = value?.folder || '';
      }
      changeDb.onclick = async () => {
        const settingsDialog = document.getElementById('settings-dialog');
        settingsDialog?.addEventListener('close', async () => renderDb(await call('data.location.get').catch(() => null)), { once: true });
        await window.AstroArchivePreferences?.open('archives');
      };
      // Opened from Settings → Архиви: the database row is right there, under this dialog.
      changeDb.hidden = !!document.getElementById('settings-dialog')?.open;

      function sharedCard() {
        if (editing || !window.AstroArchiveExtensions?.hasCapability?.('archives.sharing.source')) return null;
        const b = card('⇄', t('create.sharedCard'), t('create.sharedHint'), t('create.sharedTip'));
        b.classList.add('ac-template', 'ac-shared');
        b.onclick = () => window.AstroArchiveArchiveSchema.chooseShared({ id: state.type }, bindShared, { confirm: true }).catch(error => problem(message(error)));
        return b;
      }
      // Binds one of the three base archives (the type of the chosen template) to a shared source.
      async function bindShared(source) {
        try {
          const kind = state.type, settings = await call('python.settings.get');
          const archives = clone(Array.isArray(settings?.archives) ? settings.archives : []), existing = archives.find(item => item?.id === kind);
          const shown = existing ? window.AstroArchiveI18n.archiveName(existing) : t('archive.' + kind);
          if (existing?.path && !(await U.confirm(t('create.sharedCard'), t('create.sharedReplace', { name: shown }), t('create.sharedConnect')))) return;
          if (!existing) {
            archives.push({ id: kind, name: BASE_NAMES[kind], type: kind, storage: 'folder', path: '', importDefault: 'copy', accepts: null });
            await call('customization.locations.save', { archives });
          }
          const result = await call('archive.shared.bind', { archiveId: kind, sourceId: source.id });
          window.AstroArchiveCustomization?.locationsSaved?.(result.archives);
          box.close(); onSaved?.((result?.archives || []).find(item => item.id === kind) || null);
        } catch (error) { problem(message(error)); }
      }

      async function save() {
        const name = state.name.trim();
        if (!name) { problem(t('create.needName')); nameInput.focus(); return; }
        if (state.storage === 'folder' && !state.path) { problem(t('create.needFolder')); return; }
        if (state.accepts && !state.accepts.length) { problem(t('create.acceptsNone')); return; }
        problem(''); action.disabled = true;
        try {
          // Every stored archive is sent back untouched (hidden and plugin ones too); only the edited one changes.
          const settings = await call('python.settings.get');
          const archives = clone(Array.isArray(settings?.archives) ? settings.archives : []);
          const fields = { name, importDefault: state.storage === 'reference' ? 'copy' : state.importDefault };
          if (!editing) Object.assign(fields, { storage: state.storage, type: state.type, path: '' });
          else if (state.typeChanged && !isBase) fields.type = state.type;
          if (state.storage === 'folder') fields.path = state.path;
          if (state.template) fields.template = state.template;
          if (!editing || state.acceptsTouched) fields.accepts = clone(state.accepts);
          if (!editing || state.structureTouched) fields.structure = currentStructure();
          let id;
          if (editing) {
            const index = archives.findIndex(item => item?.id === archive.id);
            if (index < 0) throw new Error(t('create.missingArchive'));
            archives[index] = { ...archives[index], ...fields }; id = archive.id;
          } else {
            id = slug(name, new Set(archives.map(item => item?.id)));
            archives.push({ id, ...fields });
          }
          const result = await call('customization.locations.save', { archives });
          window.AstroArchiveCustomization?.locationsSaved?.(result.archives);
          box.close();
          onSaved?.((result?.archives || []).find(item => item.id === id) || null);
        } catch (error) { problem(message(error)); }
        finally { action.disabled = false; }
      }

      function renderAll() { renderTemplates(); renderStorage(); renderChips(); renderLevels(); changed(); }
      renderAll(); renderDb(location);
    });
    return dialog;
  }

  // First start = no usable archive. Hidden, plugin and shared archives are ignored;
  // the rest must all be empty slots (no path, storage not 'program'/'reference').
  // Same rule as Backend/Archive/archives.py needs_first_archive (bootstrap.firstArchive).
  function needsFirstArchive(archives) {
    return !(archives || []).some(a => {
      if (!a || typeof a !== 'object') return false;
      const id = String(a.id || '');
      if (a.hidden || a.ownerPlugin || a.sharedSource || id.startsWith('plugin-') || id.startsWith('shared-')) return false;
      return !!a.path || a.storage === 'program' || a.storage === 'reference';
    });
  }
  // Opens the screen once per session. The empty default slots are kept; nothing is deleted.
  async function firstRun() {
    if (firstRunDone) return;
    firstRunDone = true;
    try { if (sessionStorage.getItem(FIRST_RUN_KEY)) return; } catch { /* storage unavailable: the module flag still limits it */ }
    const settings = await call('python.settings.get').catch(() => null);
    if (!settings || !Array.isArray(settings.archives) || !needsFirstArchive(settings.archives)) return;
    try { sessionStorage.setItem(FIRST_RUN_KEY, '1'); } catch { /* ignore */ }
    await open({});
  }

  window.AstroArchiveCreate = { open, firstRun, needsFirstArchive };
})();
