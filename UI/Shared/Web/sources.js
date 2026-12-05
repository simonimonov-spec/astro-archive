// Beta 1.3 UI (в разработка, не е издание) · виж docs/BETA-1.3-UI.md
// Import from smart telescopes, capture programs and Siril; notices for newly
// connected telescopes; database view (sorting) and source settings.
"use strict";
(() => {
  const U = window.AstroArchiveFunctions, P = window.AstroArchivePython, i18n = window.AstroArchiveI18n;
  const { node, number: n } = U;
  const TEXT = {
    bg: {
      menu: 'От телескоп или програма', menuHint: 'Seestar, Dwarf, Vespera, ASIAIR, N.I.N.A., Siril',
      title: 'Внасяне от източник', pick: 'Откъде внасяш?', settings: 'Настройки на източниците',
      auto: 'Разпознай сам', autoHint: 'Програмата търси познатата подредба в папката.',
      seestar: 'Папката MyWorks: кадри от *_sub, стакове, JPG копия.', dwarf: 'Папки DWARF_RAW_*: кадри, stacked, shotsInfo.json.',
      vaonis: 'Vespera / Stellina: FITS кадри и готови снимки.', asiair: 'Autorun и Plan: Light, Dark, Flat, Bias.',
      nina: 'Папката с кадрите от N.I.N.A.', siril: 'Работна папка на Siril: входни кадри, process/, резултати.',
      folder: 'Обикновена папка', folderHint: 'Всяка подпапка е отделен обект.',
      found: 'Открито: {label}', groups: 'Обекти: {count}', what: 'Какво да се внесе?',
      presetFrames: 'Само кадрите', presetFramesHint: 'Суровите и калибрационните кадри. Всичко друго остава.',
      presetMaterials: 'Кадри и материали', presetMaterialsHint: 'Кадри, стакове, снимки, графики, логове и таблици.',
      presetClean: 'Всичко и почисти', presetCleanHint: 'Като горното, после папката на обекта отива в кошчето (може да се върне).',
      role_frame: 'кадри', role_result: 'стакове/снимки', role_material: 'материали', role_copy: 'копия/миниатюри',
      role_intermediate: 'междинни (Siril)', role_other: 'други',
      start: 'Внеси', cancel: 'Откажи', confirmTitle: 'Почистване на източника',
      confirmText: 'След внасянето файловете в папките на избраните обекти (и копията, и междинните) се местят в кошчето на програмата. Почиства се само папка, чиито кадри са проверени в архива. Продължаваш ли?',
      confirmButton: 'Внеси и почисти', done: 'Внасянето приключи',
      doneText: 'Внесени: {imported} · вече ги има: {duplicates} · материали: {materials} · грешки: {errors}',
      cleaned: 'Почистени папки (в кошчето): {count}', kept: 'Не са почистени:', notice: 'Открит е {label}',
      noticeImport: 'Внеси', noticeLater: 'По-късно', profiles: 'Профил на астронома', profilesHint: 'Определя кои файлове се внасят и какво се показва. Може няколко.',
      watch: 'Наблюдавани папки', watchHint: 'Нови кадри от N.I.N.A., ASIAIR или друга програма се внасят сами, когато файлът е готов.',
      watchAdd: 'Добави папка', watchOn: 'Автоматично внасяне', remove: 'Премахни', shares: 'Мрежови пътища на телескопи',
      sharesHint: 'Например \\\\seestar.local\\EMMC Images. Когато пътят стане достъпен, програмата предлага внасяне.',
      shareAdd: 'Добави път', save: 'Запази', saved: 'Запазено.', sort: 'Подреди', sortFolders: 'По папки'
    },
    en: {
      menu: 'From a telescope or program', menuHint: 'Seestar, Dwarf, Vespera, ASIAIR, N.I.N.A., Siril',
      title: 'Import from a source', pick: 'Where are you importing from?', settings: 'Source settings',
      auto: 'Detect automatically', autoHint: 'The program looks for a known layout in the folder.',
      seestar: 'The MyWorks folder: *_sub frames, stacks, JPG copies.', dwarf: 'DWARF_RAW_* folders: frames, stacked, shotsInfo.json.',
      vaonis: 'Vespera / Stellina: FITS frames and finished images.', asiair: 'Autorun and Plan: Light, Dark, Flat, Bias.',
      nina: 'The folder with N.I.N.A. frames.', siril: 'A Siril work folder: input frames, process/, results.',
      folder: 'Plain folder', folderHint: 'Each subfolder is a separate object.',
      found: 'Found: {label}', groups: 'Objects: {count}', what: 'What should be imported?',
      presetFrames: 'Frames only', presetFramesHint: 'Raw and calibration frames. Everything else stays.',
      presetMaterials: 'Frames and materials', presetMaterialsHint: 'Frames, stacks, images, charts, logs and tables.',
      presetClean: 'Everything and clean up', presetCleanHint: 'As above, then the object folder goes to the trash (recoverable).',
      role_frame: 'frames', role_result: 'stacks/images', role_material: 'materials', role_copy: 'copies/thumbnails',
      role_intermediate: 'intermediate (Siril)', role_other: 'other',
      start: 'Import', cancel: 'Cancel', confirmTitle: 'Clean up the source',
      confirmText: 'After the import, the files in the chosen object folders (copies and intermediates too) move to the program trash. A folder is cleaned only when its frames are verified in the archive. Continue?',
      confirmButton: 'Import and clean up', done: 'Import finished',
      doneText: 'Imported: {imported} · already present: {duplicates} · materials: {materials} · errors: {errors}',
      cleaned: 'Cleaned folders (in the trash): {count}', kept: 'Not cleaned:', notice: '{label} detected',
      noticeImport: 'Import', noticeLater: 'Later', profiles: 'Astronomer profile', profilesHint: 'Sets which files are imported and shown. Several are allowed.',
      watch: 'Watched folders', watchHint: 'New frames from N.I.N.A., ASIAIR or another program are imported once the file is complete.',
      watchAdd: 'Add folder', watchOn: 'Automatic import', remove: 'Remove', shares: 'Telescope network paths',
      sharesHint: 'For example \\\\seestar.local\\EMMC Images. When the path becomes reachable, the program offers an import.',
      shareAdd: 'Add path', save: 'Save', saved: 'Saved.', sort: 'Sort', sortFolders: 'By folders'
    }
  };
  const L = (key, values = {}) => {
    const table = String(i18n.locale || 'en').toLowerCase().startsWith('bg') ? TEXT.bg : TEXT.en;
    return String(table[key] ?? TEXT.en[key] ?? key).replace(/\{(\w+)\}/g, (m, name) => values[name] ?? m);
  };
  const KINDS = [['auto', '◎', 'auto', 'autoHint'], ['seestar', '◉', 'ZWO Seestar', 'seestar'], ['dwarf', '◉', 'DWARFLAB Dwarf', 'dwarf'],
    ['vaonis', '◉', 'Vespera / Stellina', 'vaonis'], ['asiair', '▣', 'ZWO ASIAIR', 'asiair'], ['nina', '▣', 'N.I.N.A.', 'nina'],
    ['siril', '⇄', 'Siril', 'siril'], ['folder', '▤', 'folder', 'folderHint']];
  const PRESETS = [['frames', 'presetFrames', 'presetFramesHint'], ['materials', 'presetMaterials', 'presetMaterialsHint'], ['all-clean', 'presetClean', 'presetCleanHint']];
  const size = bytes => bytes >= 1073741824 ? n(bytes / 1073741824) + ' GB' : n(bytes / 1048576) + ' MB';
  const button = (label, action, cls = 'quiet-button') => {
    const b = node('button', label, cls); b.type = 'button';
    b.onclick = () => Promise.resolve(action()).catch(error => U.error('archive', error)); return b;
  };
  const card = (icon, title, hint) => {
    const b = node('button', null, 'flow-card'); b.type = 'button'; b.setAttribute('aria-pressed', 'false');
    b.append(node('span', icon), node('strong', title), node('small', hint)); return b;
  };

  async function open(kind, path) {
    const summary = await P.task('archive.sources.open', { kind, path });
    if (!summary || summary.cancelled) return null;
    return review(summary);
  }

  function choose() {
    U.modal(L('title'), (body, dialog) => {
      dialog.classList.add('source-dialog');
      const cards = node('div', null, 'flow-cards source-kinds');
      for (const [kind, icon, title, hint] of KINDS) {
        const item = card(icon, TEXT.en[title] || TEXT.bg[title] ? L(title) : title, L(hint));
        item.onclick = () => { dialog.close(); open(kind).catch(error => U.error('archive', error)); };
        cards.append(item);
      }
      const actions = node('div', null, 'function-actions');
      actions.append(button(L('settings'), () => { dialog.close(); return settings(); }));
      body.append(node('p', L('pick'), 'function-note'), cards, actions);
    });
  }

  function review(summary) {
    return new Promise(resolve => {
      let outcome = null;
      const dialog = U.modal(L('title'), (body, box) => {
        box.classList.add('source-dialog');
        const chosen = new Set(summary.groups.map(g => g.index));
        let preset = 'materials';
        body.append(node('p', L('found', { label: summary.label }) + ' · ' + summary.root, 'function-note source-root'));
        const list = node('div', null, 'source-groups');
        for (const group of summary.groups) {
          const row = node('label', null, 'source-group'), check = node('input'); check.type = 'checkbox'; check.checked = true;
          check.onchange = () => { check.checked ? chosen.add(group.index) : chosen.delete(group.index); start.disabled = !chosen.size; };
          const text = node('div', null, 'source-group-text');
          text.append(node('strong', group.object), node('small', [group.telescope, group.nights.slice(0, 3).join(', ') + (group.nights.length > 3 ? ' …' : '')].filter(Boolean).join(' · ')));
          const roles = node('div', null, 'source-roles');
          for (const [role, value] of Object.entries(group.roles)) {
            const chip = node('span', `${n(value.files, 0)} ${L('role_' + role)} · ${size(value.bytes)}`, 'source-role'); chip.dataset.role = role; roles.append(chip);
          }
          text.append(roles); row.append(check, text); list.append(row);
        }
        const presets = node('div', null, 'flow-cards source-presets');
        const presetCards = PRESETS.map(([value, title, hint]) => {
          const item = card(value === 'all-clean' ? '⌫' : value === 'frames' ? '▦' : '▤', L(title), L(hint));
          item.setAttribute('aria-pressed', String(value === preset));
          item.onclick = () => { preset = value; for (const other of presetCards) other.setAttribute('aria-pressed', String(other === item)); };
          presets.append(item); return item;
        });
        const actions = node('div', null, 'function-actions');
        const start = button(L('start'), async () => {
          const clean = preset === 'all-clean';
          if (clean && !await U.confirm(L('confirmTitle'), L('confirmText'), L('confirmButton'))) return;
          outcome = { token: summary.token, options: { preset, groups: [...chosen] }, confirmed: clean };
          box.close();
        }, 'primary-button');
        actions.append(button(L('cancel'), () => box.close()), start);
        body.append(node('p', L('groups', { count: n(summary.groups.length, 0) }), 'source-subtitle'), list, node('h3', L('what')), presets, actions);
      });
      dialog.addEventListener('close', async () => {
        if (!outcome) return resolve(null);
        try { const report = await P.task('archive.sources.import', outcome); show(report); resolve(report); }
        catch (error) { U.error('archive', error); resolve(null); }
      });
    });
  }

  function show(report) {
    U.modal(L('done'), body => {
      body.append(node('p', L('doneText', { imported: n(report.imported, 0), duplicates: n(report.duplicates, 0), materials: n(report.materials, 0), errors: n(report.errors.length, 0) })));
      if (report.cleaned.length) body.append(node('p', L('cleaned', { count: n(report.cleaned.length, 0) }), 'function-note'));
      if (report.kept.length) {
        body.append(node('p', L('kept'), 'function-note'));
        const ul = node('ul', null, 'source-problems'); for (const item of report.kept) ul.append(node('li', item.path + ' — ' + item.reason)); body.append(ul);
      }
      if (report.errors.length) {
        const ul = node('ul', null, 'source-problems'); for (const item of report.errors.slice(0, 20)) ul.append(node('li', item.path + ' — ' + item.problem)); body.append(ul);
      }
    });
    window.dispatchEvent(new CustomEvent('astroarchive-python-index-changed'));
  }

  // Settings: profiles, watched folders and network paths ---------------------------
  async function settings() {
    const [profiles, sources] = await Promise.all([P.call('archive.profiles.get'), P.call('archive.sources.list')]);
    const active = new Set(profiles.active), watch = structuredClone(sources.watch || []), shares = [...(sources.network || [])];
    U.modal(L('settings'), (body, dialog) => {
      dialog.classList.add('source-dialog');
      const status = node('p', '', 'function-note');
      body.append(node('h3', L('profiles')), node('p', L('profilesHint'), 'function-note'));
      const cards = node('div', null, 'flow-cards source-profiles');
      for (const profile of profiles.profiles) {
        const bg = String(i18n.locale || 'en').toLowerCase().startsWith('bg');
        const item = card('✦', bg ? profile.name : profile.nameEn, bg ? profile.description : profile.descriptionEn); item.setAttribute('aria-pressed', String(active.has(profile.id)));
        item.onclick = () => { if (active.has(profile.id) && active.size > 1) active.delete(profile.id); else active.add(profile.id); item.setAttribute('aria-pressed', String(active.has(profile.id))); };
        cards.append(item);
      }
      const watchList = node('div', null, 'source-watch');
      const renderWatch = () => {
        watchList.replaceChildren(...watch.map((item, index) => {
          const row = node('div', null, 'source-watch-row'), on = node('input'); on.type = 'checkbox'; on.checked = !!item.enabled;
          on.onchange = () => { item.enabled = on.checked; };
          const select = node('select'); for (const kind of ['nina', 'asiair', 'siril', 'folder']) { const o = node('option', kind === 'folder' ? L('folder') : KINDS.find(k => k[0] === kind)[2]); o.value = kind; select.append(o); }
          select.value = item.kind; select.onchange = () => { item.kind = select.value; };
          const toggle = node('label', null, 'checkbox-field'); toggle.append(on, node('span', L('watchOn')));
          row.append(node('code', item.path), select, toggle, button(L('remove'), () => { watch.splice(index, 1); renderWatch(); }));
          return row;
        }));
      };
      const shareList = node('div', null, 'source-watch');
      const renderShares = () => {
        shareList.replaceChildren(...shares.map((value, index) => {
          const row = node('div', null, 'source-watch-row'), input = node('input'); input.value = value; input.oninput = () => { shares[index] = input.value; };
          row.append(input, button(L('remove'), () => { shares.splice(index, 1); renderShares(); })); return row;
        }));
      };
      renderWatch(); renderShares();
      const addWatch = button(L('watchAdd'), async () => {
        const chosen = await P.call('archive.sources.choose', { title: L('watch') });
        if (chosen?.path) { watch.push({ path: chosen.path, kind: 'nina', enabled: true }); renderWatch(); }
      });
      const addShare = button(L('shareAdd'), () => { shares.push(''); renderShares(); });
      const actions = node('div', null, 'function-actions');
      actions.append(status, button(L('save'), async () => {
        await P.call('archive.profiles.save', { active: [...active] });
        await P.call('archive.sources.settings', { watchFolders: watch, telescopeShares: shares.filter(v => v.trim()) });
        status.textContent = L('saved');
      }, 'primary-button'));
      body.append(cards, node('h3', L('watch')), node('p', L('watchHint'), 'function-note'), watchList, addWatch,
        node('h3', L('shares')), node('p', L('sharesHint'), 'function-note'), shareList, addShare, actions);
    });
  }

  // Notice for a newly connected telescope ---------------------------------------------
  const shown = new Set();
  function notice(item) {
    if (!item?.path || shown.has(item.path) || item.dismissed) return;
    shown.add(item.path);
    const box = node('div', null, 'source-notice'); box.setAttribute('role', 'status');
    const close = () => { box.classList.add('closing'); setTimeout(() => box.remove(), 260); };
    box.append(node('strong', L('notice', { label: item.label })), node('small', item.path),
      button(L('noticeImport'), () => { close(); P.call('archive.sources.dismiss', { path: item.path }).catch(() => {}); return open(item.kind, item.path); }, 'primary-button'),
      button(L('noticeLater'), () => { close(); return P.call('archive.sources.dismiss', { path: item.path }); }));
    document.body.append(box);
  }
  window.addEventListener('astroarchive-python-event', event => {
    const detail = event.detail || {};
    if (detail.name === 'source.detected') notice(detail);
    if (detail.name === 'source.imported') window.dispatchEvent(new CustomEvent('astroarchive-python-index-changed'));
  });
  P.call('archive.sources.list').then(state => { for (const item of state.detected || []) notice(item); }).catch(() => {});

  // Import menu item -----------------------------------------------------------------------
  const menu = document.getElementById('archive-import-menu');
  if (menu) {
    const item = button('', () => {
      menu.hidden = true; document.getElementById('archive-import')?.setAttribute('aria-expanded', 'false'); choose();
    });
    item.setAttribute('role', 'menuitem');
    item.append(window.AstroArchiveArchiveIcons.create('telescope'), node('span', L('menu')), node('small', L('menuHint')));
    menu.append(item);
  }

  window.AstroArchiveSources = { choose, open, settings, L };
})();
