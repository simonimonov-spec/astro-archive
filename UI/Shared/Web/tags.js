/* Beta 1.3 UI (в разработка, не е издание) · виж docs/BETA-1.3-UI.md */
"use strict";
// Data tag (astrophotography / photometry with type): labels, badges and the
// dialogs used at import, in the Archive and before photometry.
(() => {
  const U = window.AstroArchiveFunctions, { node } = U;
  const t = window.AstroArchiveI18n.t;
  const tagLabel = key => t('tag.' + key);
  const OPTIONS = [
    ['astro', { kind: 'astro' }],
    ['variable', { kind: 'photometry', type: 'variable' }],
    ['exoplanet', { kind: 'photometry', type: 'exoplanet' }],
    ['other', { kind: 'photometry', type: 'other' }]];
  const STACK_OPTIONS = [['astro', { kind: 'astro' }], ['photometry', { kind: 'photometry' }]];
  const key = tag => !tag ? '' : tag.kind === 'astro' ? 'astro' : (tag.type || 'photometry');
  const text = tag => !tag ? '' : tag.type === 'other' && tag.label ? tag.label : tagLabel(key(tag));
  const make = (option, label) => option ? { ...option[1], ...(option[0] === 'other' && label ? { label } : {}) } : null;

  function badge(tag) {
    if (!tag) return null;
    const b = node('span', text(tag), 'data-tag'); b.dataset.tag = key(tag); b.title = tag.kind === 'astro' ? tagLabel('astroHint') : t('tag.photometryHint', {tag:text(tag)});
    return b;
  }
  function mixedBadge() { const b = node('span', tagLabel('mixed'), 'data-tag'); b.dataset.tag = 'mixed'; b.title = tagLabel('mixedHint'); return b; }

  // Underlined segmented control (same look as the app's tabs).
  function segmented(options, value, onChange, compact = false) {
    const group = node('div', null, 'tag-seg' + (compact ? ' tag-seg-compact' : '')); group.setAttribute('role', 'radiogroup');
    const render = current => { for (const b of group.children) b.setAttribute('aria-checked', String(b.dataset.value === current)); };
    for (const [value_] of options) {
      const name = tagLabel(value_);
      const b = node('button', compact ? name.split(' ')[0] : name);
      if (compact) b.title = name; b.type = 'button'; b.dataset.value = value_; b.setAttribute('role', 'radio');
      b.onclick = event => { event.stopPropagation(); render(value_); onChange(value_); }; group.append(b);
    }
    render(value); group.set = render; return group;
  }
  function labelField(value, onInput) {
    const input = node('input'); input.type = 'text'; input.maxLength = 40; input.placeholder = tagLabel('customLabel'); input.value = value || ''; input.className = 'tag-label';
    input.oninput = () => onInput(input.value.trim()); return input;
  }

  // The archives the import reaches come from the preview (`targets`: id -> {move}),
  // routed by the backend exactly like the import. "Копие / Премести" shows only when every one
  // of them can move files (not reference, shared, plugin or tied to a shared source).
  // Explicit mode only: an untouched "Копие" is sent as nothing (always a copy, the default stays as it is).
  function modeRow(targets, archives) {
    const ids = Object.keys(targets || {});
    if (!ids.length || ids.some(id => !targets[id]?.move)) return null;
    let value = ids.every(id => archives.find(a => a?.id === id)?.importDefault === 'move') ? 'move' : 'copy', touched = false;
    const row = node('div', null, 'tag-import-mode'), note = node('span', tagLabel('moveNote'), 'tag-import-mode-note');
    const group = node('div', null, 'function-segmented tag-mode-seg'); group.setAttribute('role', 'group'); group.setAttribute('aria-label', tagLabel('importMode'));
    const set = v => { value = v; note.hidden = v !== 'move'; for (const b of group.querySelectorAll('button')) b.setAttribute('aria-pressed', String(b.dataset.value === v)); };
    for (const [v, label] of [['copy', t('create.copy')], ['move', t('create.move')]]) {
      const b = node('button', label); b.type = 'button'; b.dataset.value = v; b.onclick = () => { touched = true; set(v); }; group.append(b);
    }
    row.append(node('span', tagLabel('importMode')), group, note); set(value);
    return { row, mode: () => touched || value === 'move' ? value : undefined };
  }

  // "What are you importing?" — one choice per night/object group, per-file overrides.
  function chooseImport(preview, { archives = [], next = false, projects = [] } = {}) {
    return new Promise(resolve => {
      let result = null;
      const mode = modeRow(preview.targets, archives);
      const choice = new Map(), labels = new Map(); // file index -> option key; group key -> label
      for (const g of preview.groups) for (const f of g.files) choice.set(f.index, 'astro');
      const optionsFor = g => g.stack ? STACK_OPTIONS : OPTIONS;
      const dialog = U.modal(tagLabel('importQuestion'), (body, box) => {
        box.classList.add('tag-import-dialog');
        const nights = new Set(preview.groups.map(g => g.night)).size, objects = new Set(preview.groups.map(g => g.object)).size;
        body.append(node('p', [preview.source,t('tag.importSummary',{frames:U.number(preview.count),nights:U.number(nights),objects:U.number(objects)})].filter(Boolean).join(' · '), 'tag-import-sub'));
        const all = node('div', null, 'tag-import-all'); all.append(node('span', tagLabel('applyAll')));
        const groupsHost = node('div', null, 'tag-import-groups'), controls = [];
        all.append(segmented(OPTIONS, '', value => { for (const c of controls) c.apply(value); }));
        if (mode) body.append(mode.row);
        // Beta 1.3 UI: automated projects that take files by hand.
        let project = null;
        if (projects.length) {
          const row = node('label', null, 'tag-import-mode'); project = node('select');
          const none = node('option', t('plans.noProject')); none.value = ''; project.append(none);
          for (const plan of projects) { const o = node('option', plan.name); o.value = plan.id; project.append(o); }
          row.append(node('span', t('plans.project')), project); body.append(row);
        }
        body.append(all, groupsHost);
        for (const g of preview.groups) {
          const options = optionsFor(g), box_ = node('div', null, 'tag-group'), head = node('div', null, 'tag-group-head');
          const chevron = node('button', '▸', 'tag-chevron'); chevron.type = 'button'; chevron.setAttribute('aria-label', tagLabel('showFrames')); chevron.setAttribute('aria-expanded', 'false');
          const title = node('div', null, 'tag-group-title'); title.append(node('strong', g.night), node('span', g.object + (g.telescope ? ' · ' + g.telescope : '')));
          const mixed = node('span', tagLabel('mixed'), 'tag-mixed'); mixed.hidden = true;
          const count = node('span', t('analysis.historyFrames',{count:U.number(g.files.length)}), 'tag-count');
          const files = node('div', null, 'tag-files'); files.hidden = true;
          const label = labelField('', value => labels.set(g.key, value)); label.hidden = true;
          const refresh = () => {
            const values = new Set(g.files.map(f => choice.get(f.index)));
            seg.set(values.size === 1 ? [...values][0] : ''); mixed.hidden = values.size < 2; label.hidden = !values.has('other');
            for (const row of files.querySelectorAll('[data-index]')) row.seg.set(choice.get(Number(row.dataset.index)));
          };
          const apply = value => { const v = options.some(o => o[0] === value) ? value : 'photometry'; for (const f of g.files) choice.set(f.index, v); refresh(); };
          const seg = segmented(options, 'astro', apply);
          controls.push({ apply });
          chevron.onclick = () => {
            const open = files.hidden; files.hidden = !open; chevron.textContent = open ? '▾' : '▸'; chevron.setAttribute('aria-expanded', String(open));chevron.setAttribute('aria-label',tagLabel(open?'hideFrames':'showFrames'));
            if (open && !files.childElementCount) {
              for (const f of g.files) {
                const row = node('label', null, 'tag-file'); row.dataset.index = f.index;
                const pick = node('input'); pick.type = 'checkbox'; pick.className = 'tag-file-pick';
                const name = node('span', f.name, 'tag-file-name'), exposure = node('span', Number.isFinite(f.exposure) ? U.number(f.exposure, 1) + ' s' : '', 'tag-file-exposure');
                row.seg = segmented(options, choice.get(f.index), value => {
                  const targets = pick.checked ? [...files.querySelectorAll('[data-index]')].filter(r => r.querySelector('.tag-file-pick').checked).map(r => Number(r.dataset.index)) : [f.index];
                  for (const index of targets) choice.set(index, value); refresh();
                }, true);
                row.append(pick, name, exposure, row.seg); files.append(row);
              }
              files.append(node('p', tagLabel('bulkHint'), 'tag-files-hint'));
            }
          };
          head.append(chevron, title, mixed, count, seg); box_.append(head, label, files); groupsHost.append(box_);
        }
        const actions = node('div', null, 'function-actions tag-actions');
        const cancel = node('button', t('settings.cancel'), 'quiet-button'), accept = node('button', next ? tagLabel('next') : t('tag.importFrames',{count:U.number(preview.count)}), 'primary-button');
        cancel.type = accept.type = 'button'; cancel.onclick = () => box.close();
        accept.onclick = () => {
          const tags = {};
          for (const g of preview.groups) for (const f of g.files) { const options = optionsFor(g), option = options.find(o => o[0] === choice.get(f.index)); tags[f.index] = make(option, labels.get(g.key)); }
          result = { tags, mode: mode?.mode(), planId: project?.value || undefined }; box.close();
        };
        actions.append(node('span', tagLabel('stackHint'), 'tag-actions-note'), cancel, accept); body.append(actions);
      });
      dialog.addEventListener('close', () => resolve(result));
    });
  }

  // Choose a tag for already archived data. Resolves to a tag, or undefined when cancelled.
  function chooseTag({ stack = false, current = null, title = tagLabel('title'), allowClear = false } = {}) {
    return new Promise(resolve => {
      let result; const options = stack ? STACK_OPTIONS : OPTIONS;
      let value = key(current) && options.some(o => o[0] === key(current)) ? key(current) : 'astro', label = current?.label || '';
      const dialog = U.modal(title, (body, box) => {
        box.classList.add('tag-small-dialog');
        const field = labelField(label, v => { label = v; }); field.hidden = value !== 'other';
        body.append(segmented(options, value, v => { value = v; field.hidden = v !== 'other'; }), field);
        const actions = node('div', null, 'function-actions tag-actions'), cancel = node('button', t('settings.cancel'), 'quiet-button'), accept = node('button', tagLabel('save'), 'primary-button');
        cancel.type = accept.type = 'button'; cancel.onclick = () => box.close(); accept.onclick = () => { result = make(options.find(o => o[0] === value), label); box.close(); };
        if(allowClear){
          const clear=node('button',tagLabel('remove'),'quiet-button');
          clear.type='button';clear.onclick=()=>{result=null;box.close();};
          actions.append(clear);
        }
        actions.append(cancel, accept); body.append(actions);
      });
      dialog.addEventListener('close', () => resolve(result));
    });
  }

  // Before photometry on untagged data. Resolves to a photometry tag, or null for "Не сега".
  function ask(count, objects) {
    return new Promise(resolve => {
      let result = null, value = 'variable', label = '';
      const options = OPTIONS.filter(o => o[0] !== 'astro');
      const dialog = U.modal(tagLabel('askPhotometry'), (body, box) => {
        box.classList.add('tag-small-dialog');
        body.append(node('p', t('tag.untagged',{count:U.number(count),objects})));
        const field = labelField('', v => { label = v; }); field.hidden = true;
        body.append(segmented(options, value, v => { value = v; field.hidden = v !== 'other'; }), field);
        const actions = node('div', null, 'function-actions tag-actions'), later = node('button', tagLabel('later'), 'quiet-button'), accept = node('button', tagLabel('add'), 'primary-button');
        later.type = accept.type = 'button'; later.onclick = () => box.close(); accept.onclick = () => { result = make(options.find(o => o[0] === value), label); box.close(); };
        actions.append(later, accept); body.append(actions);
      });
      dialog.addEventListener('close', () => resolve(result));
    });
  }

  // "Къде да отиде?" — files whose tree fields cannot be read from the files themselves.
  // One choice per missing field (an existing folder of that level or a new name), optional
  // per-file overrides. Files going to different archives get separate groups, each with the
  // levels of its own archive. Resolves to placements by file index, or null when cancelled.
  const NEW = '\u0000new';
  const fieldName = field => { const k = 'create.field.' + field, v = t(k); return v !== k ? v : (window.AstroArchiveArchiveSchema?.fieldTitle?.(field, field) || field); };
  function choosePlacement(preview, archives, fallbackId) {
    return new Promise(resolve => {
      let result = null, lists = 0;
      const files = preview.groups.flatMap(g => g.files).filter(f => f.missing?.length);
      const target = f => f.archiveId ?? fallbackId ?? '';
      const slot = (f, field) => target(f) + '|' + field;
      const slots = [...new Map(files.flatMap(f => f.missing.map(field => [slot(f, field), [target(f), field]]))).values()];
      const several = new Set(files.map(target)).size > 1;
      const groupValue = new Map(), overrides = new Map();
      const dialog = U.modal(tagLabel('placeTitle'), (body, box) => {
        box.classList.add('tag-import-dialog', 'tag-place-dialog');
        body.append(node('p', t('tag.placeSummary', { count: U.number(files.length) }), 'tag-import-sub'));
        const host = node('div', null, 'tag-import-groups');
        for (const [archiveId, field] of slots) {
          const archive = archives.find(a => a?.id === archiveId), key = archiveId + '|' + field;
          const levels = Array.isArray(archive?.structure?.levels) ? archive.structure.levels : [];
          const members = files.filter(f => target(f) === archiveId && f.missing.includes(field)), level = levels.findIndex(l => l?.field === field);
          const listId = 'tag-place-list-' + (++lists), datalist = node('datalist'); datalist.id = listId;
          const group = node('div', null, 'tag-group'), head = node('div', null, 'tag-group-head');
          const chevron = node('button', '▸', 'tag-chevron'); chevron.type = 'button'; chevron.setAttribute('aria-expanded', 'false'); chevron.setAttribute('aria-label', tagLabel('placeShowFiles'));
          const title = node('div', null, 'tag-group-title'); title.append(node('strong', fieldName(field)), node('span', [several && archive ? window.AstroArchiveI18n.archiveName(archive) : '', t('tag.placeCount', { count: U.number(members.length) })].filter(Boolean).join(' · ')));
          const pick = node('div', null, 'tag-place-pick'), input = node('input');
          input.type = 'text'; input.maxLength = 120; input.placeholder = tagLabel('placeNewName'); input.setAttribute('list', listId); input.setAttribute('aria-label', fieldName(field));
          let select = null;
          const files_ = node('div', null, 'tag-files'); files_.hidden = true;
          const update = () => { groupValue.set(key, (select && select.value !== NEW ? select.value : input.value).trim()); for (const row of files_.querySelectorAll('input')) row.placeholder = groupValue.get(key) || tagLabel('placeUnknown'); };
          if (level >= 0) {
            // Existing folders of the level this field builds; a new name is always possible.
            select = node('select'); select.setAttribute('aria-label', fieldName(field));
            const unknown = node('option', tagLabel('placeUnknown')); unknown.value = '';
            const fresh = node('option', tagLabel('placeNew')); fresh.value = NEW;
            select.append(unknown, fresh); input.hidden = true;
            select.onchange = () => { input.hidden = select.value !== NEW; if (!input.hidden) input.focus(); update(); };
            pick.append(select);
            window.AstroArchivePython.call('archive.structure.values', { archiveId, level }).then(names => {
              for (const name of Array.isArray(names) ? names : []) {
                const option = node('option', name); option.value = name; select.insertBefore(option, fresh);
                const item = node('option'); item.value = name; datalist.append(item);
              }
            }).catch(() => {});
          }
          input.oninput = update; pick.append(input, datalist);
          chevron.onclick = () => {
            const open = files_.hidden; files_.hidden = !open; chevron.textContent = open ? '▾' : '▸'; chevron.setAttribute('aria-expanded', String(open)); chevron.setAttribute('aria-label', tagLabel(open ? 'placeHideFiles' : 'placeShowFiles'));
            if (open && !files_.childElementCount) {
              for (const f of members) {
                const row = node('label', null, 'tag-file tag-place-file'), own = node('input');
                own.type = 'text'; own.maxLength = 120; own.setAttribute('list', listId); own.placeholder = groupValue.get(key) || tagLabel('placeUnknown');
                own.value = overrides.get(f.index + '|' + field) || ''; own.oninput = () => overrides.set(f.index + '|' + field, own.value.trim());
                row.append(node('span', f.name, 'tag-file-name'), own); files_.append(row);
              }
              files_.append(node('p', tagLabel('placeFilesHint'), 'tag-files-hint'));
            }
          };
          head.append(chevron, title, pick); group.append(head, files_); host.append(group); update();
        }
        body.append(host);
        const actions = node('div', null, 'function-actions tag-actions');
        const cancel = node('button', t('settings.cancel'), 'quiet-button'), accept = node('button', t('tag.importFrames', { count: U.number(preview.count) }), 'primary-button');
        cancel.type = accept.type = 'button'; cancel.onclick = () => box.close();
        accept.onclick = () => {
          const placements = {};
          for (const f of files) {
            const values = {};
            for (const field of f.missing) { const v = (overrides.get(f.index + '|' + field) || groupValue.get(slot(f, field)) || '').slice(0, 120); if (v) values[field] = v; }
            if (Object.keys(values).length) placements[f.index] = values;
          }
          result = placements; box.close();
        };
        actions.append(node('span', tagLabel('placeNote'), 'tag-actions-note'), cancel, accept); body.append(actions);
      });
      dialog.addEventListener('close', () => resolve(result));
    });
  }

  // Import through preview -> "Какво внасяш?" (tags, copy or move) -> "Къде да отиде?" when
  // some file cannot fill a tree level itself -> import. Cancelling any step imports nothing.
  // Pasted or dropped into a folder whose level does not match some files: say what would
  // change from what to what and where. Resolves to 'sort', 'here', 'always' or null.
  function chooseMismatch(preview) {
    return new Promise(resolve => {
      let result = null;
      const dialog = U.modal(t('paste.mismatchTitle'), (body, box) => {
        box.classList.add('tag-import-dialog');
        body.append(node('p', t('paste.mismatchSummary', { count: U.number(preview.mismatchCount), folder: preview.target }), 'tag-import-sub'));
        const list = node('ul', null, 'paste-mismatch-list');
        for (const item of preview.mismatches) {
          const row = node('li'); row.append(node('strong', item.name));
          row.append(node('span', item.problem || item.fields.map(f => t('paste.change', { field: f.name, before: f.before ?? '—', after: f.after ?? '—' })).join(' · ')));
          list.append(row);
        }
        body.append(list, node('p', t('paste.mismatchHere'), 'function-note'));
        const actions = node('div', null, 'function-actions tag-actions');
        const button = (label, value, kind = 'quiet-button') => { const b = node('button', label, kind); b.type = 'button'; b.onclick = () => { result = value; box.close(); }; return b; };
        actions.append(button(t('settings.cancel'), null), button(t('paste.always'), 'always'), button(t('paste.keepHere'), 'here'), button(t('paste.sort'), 'sort', 'primary-button'));
        body.append(actions);
      });
      dialog.addEventListener('close', () => resolve(result));
    });
  }

  async function importWithTags(params) {
    const P = window.AstroArchivePython, preview = await P.task('archive.import.preview', params);
    if (!preview || preview.cancelled) return null;
    let keepHere = false;
    if (preview.mismatchCount) {
      const setting = await P.call('archive.paste.setting', {}).catch(() => ({ ask: true }));
      const answer = setting.ask === false ? 'sort' : await chooseMismatch(preview);
      if (!answer) return null;
      if (answer === 'always') await P.call('archive.paste.setting', { ask: false });
      keepHere = answer === 'here';
    }
    const settings = await P.call('python.settings.get').catch(() => null);
    const archives = Array.isArray(settings?.archives) ? settings.archives : [];
    // The backend reports `missing` only for archives that take manual placement.
    const place = preview.groups.some(g => g.files.some(f => f.missing?.length));
    const projects = ((await P.call('plans.list').catch(() => null))?.plans || []).filter(plan => plan.type === 'auto' && plan.intake === 'manual' && plan.status !== 'done');
    // A fixed mode (dropped files, a cut in Explorer) hides the "Копие / Премести" row.
    const choice = await chooseImport(params?.mode ? { ...preview, targets: {} } : preview, { archives, next: place, projects });
    if (!choice) return null;
    let placements;
    if (place) { placements = await choosePlacement(preview, archives, params?.archiveId); if (!placements) return null; }
    const mode = params?.mode || choice.mode;
    const result = await P.task('archive.import', { token: preview.token, tags: choice.tags, ...(mode ? { mode } : {}), ...(keepHere ? { keepHere } : {}), ...(choice.planId ? { planId: choice.planId } : {}), ...(placements && Object.keys(placements).length ? { placements } : {}) });
    // Imported and sorted, but the folder could not take them: say why.
    if (result?.placeProblem) U.modal(t('paste.mismatchTitle'), body => body.append(node('p', result.placeProblem)));
    return result;
  }

  window.AstroArchiveTags = { OPTIONS, STACK_OPTIONS, key, text, badge, mixedBadge, chooseImport, chooseTag, ask, importWithTags };
})();
