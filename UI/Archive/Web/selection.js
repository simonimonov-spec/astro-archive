// Beta 1.3 UI
// The Archive file list works like Explorer: click, Ctrl+click and Shift+click select;
// Copy, Cut, Paste and New folder work on the selection, also with Windows programs.
"use strict";
(() => {
  const U = () => window.AstroArchiveFunctions, P = () => window.AstroArchivePython;
  const t = (key, values) => window.AstroArchiveI18n.t(key, values);
  const view = () => window.AstroArchiveArchiveView.current();
  let rows = [], selected = new Set(), anchor = -1, folderKey = '', internal = null;
  const key = entry => (entry.archiveId || '') + '|' + (entry.relativePath || '');
  const movable = entry => ['folder', 'fits', 'image'].includes(entry.kind) && !entry.isLink;

  function paint() {
    for (const { tr, entry } of rows) {
      const on = selected.has(key(entry));
      tr.classList.toggle('is-selected', on); tr.setAttribute('aria-selected', String(on));
    }
    buttons();
  }
  function reset(archiveId, path) {
    const next = archiveId + '|' + (path || '');
    if (next !== folderKey) { selected.clear(); anchor = -1; folderKey = next; }
    rows = [];
  }
  function row(tr, entry, archiveId) {
    const index = rows.length; rows.push({ tr, entry: { ...entry, archiveId: entry.archiveId || archiveId } });
    tr.addEventListener('click', event => {
      if (event.target.closest('button,a,input')) return;
      const item = key(rows[index].entry);
      if (event.shiftKey && anchor >= 0) {
        if (!event.ctrlKey) selected.clear();
        const [from, to] = [Math.min(anchor, index), Math.max(anchor, index)];
        for (let i = from; i <= to; i++) selected.add(key(rows[i].entry));
      } else if (event.ctrlKey || event.metaKey) {
        selected.has(item) ? selected.delete(item) : selected.add(item); anchor = index;
      } else { selected.clear(); selected.add(item); anchor = index; }
      paint();
    });
    tr.addEventListener('contextmenu', () => {
      // A right click outside the selection selects that row only, as in Explorer.
      if (!selected.has(key(rows[index].entry))) { selected.clear(); selected.add(key(rows[index].entry)); anchor = index; paint(); }
    });
    if (selected.has(key(rows[index].entry))) { tr.classList.add('is-selected'); tr.setAttribute('aria-selected', 'true'); }
    if (entry.kind === 'archive') dropTarget(tr, () => ({ archiveId: entry.archiveId, path: '' }));
    else if (entry.kind === 'folder' && !entry.isLink) dropTarget(tr, () => ({ archiveId, path: entry.relativePath }));
  }
  const items = () => rows.map(r => r.entry).filter(e => selected.has(key(e)));
  // The menu acts on the whole selection when the clicked row is part of it.
  const forMenu = entry => selected.has(key(entry)) && selected.size > 1 ? items() : [entry];

  async function put(list, cut) {
    list = list.filter(movable);
    if (!list.length) throw new Error(t('archive.nothingSelected'));
    const archiveId = list[0].archiveId, relativePaths = list.map(e => e.relativePath);
    internal = { archiveId, relativePaths, cut };
    try { internal.paths = (await P().call('clipboard.files.put', { archiveId, relativePaths, cut })).paths; } catch { /* only inside the program */ }
    U().log?.(t(cut ? 'archive.cutDone' : 'archive.copied', { count: list.length }));
    buttons();
  }
  const same = (a, b) => a.length === b.length && a.every(x => b.some(y => x.toLowerCase() === y.toLowerCase()));

  function chooseArchive() {
    return new Promise(async resolve => {
      const settings = await P().call('python.settings.get').catch(() => null);
      const list = (settings?.archives || []).filter(a => a.path && !a.sharedSource && !a.ownerPlugin && !a.hidden);
      let result = null;
      const dialog = U().modal(t('archive.chooseArchive'), (body, box) => {
        body.append(Object.assign(document.createElement('p'), { textContent: t('archive.chooseArchiveHint'), className: 'function-note' }));
        for (const archive of list) {
          const button = Object.assign(document.createElement('button'), { type: 'button', className: 'quiet-button', textContent: window.AstroArchiveI18n.archiveName(archive) });
          button.onclick = () => { result = archive.id; box.close(); };
          body.append(button);
        }
      });
      dialog.addEventListener('close', () => resolve(result));
    });
  }
  async function where(archiveId, path) {
    if (archiveId) return { archiveId, path: path || '' };
    const chosen = await chooseArchive();
    return chosen ? { archiveId: chosen, path: '' } : null;
  }
  // Files from Explorer (or dropped) go through the usual import, aimed at the folder.
  async function bringIn(paths, archiveId, path, mode) {
    const place = await where(archiveId, path);
    if (!place) return;
    await window.AstroArchiveTags.importWithTags({ paths, archiveId: place.archiveId, targetRelativePath: place.path, mode });
  }

  async function paste(archiveId = view().entered ? view().archiveId : null, path = view().path) {
    let outside = { files: [] };
    try { outside = await P().call('clipboard.files.get', {}); } catch { /* not on Windows */ }
    const files = outside.files || [];
    if (internal && (files.length ? internal.paths && same(files, internal.paths) : !internal.paths)) {
      const place = await where(archiveId, path); if (!place) return;
      const source = internal;
      const data = await P().call('archive.entries.movePreview', { archiveId: source.archiveId, relativePaths: source.relativePaths,
        targetArchiveId: place.archiveId, targetRelativePath: place.path, copy: !source.cut });
      window.AstroArchiveArchiveSchema.showPreview(data, {
        title: t(source.cut ? 'archive.context.previewMove' : 'archive.previewCopy'),
        action: t(source.cut ? 'archive.context.moveFiles' : 'archive.copyFiles'),
        onSaved: () => { if (source.cut && internal === source) internal = null; buttons(); }
      });
      return;
    }
    if (internal?.paths && !files.length) internal = null; // already pasted elsewhere
    if (!files.length) throw new Error(t('archive.nothingToPaste'));
    await bringIn(files, archiveId, path, outside.cut ? 'move' : 'copy');
  }

  async function newFolder() {
    const { archiveId, path, entered } = view();
    if (!entered) return;
    U().modal(t('archive.newFolder'), (body, box) => {
      const label = Object.assign(document.createElement('label'), { className: 'function-field' });
      const field = document.createElement('input'); field.maxLength = 110;
      label.append(Object.assign(document.createElement('span'), { textContent: t('archive.newFolderName') }), field);
      const note = Object.assign(document.createElement('p'), { textContent: t('archive.newFolderHint'), className: 'function-note' });
      const problem = Object.assign(document.createElement('p'), { className: 'function-note' }); problem.setAttribute('role', 'alert');
      const create = Object.assign(document.createElement('button'), { type: 'button', className: 'primary-button', textContent: t('archive.create') });
      create.onclick = async () => {
        create.disabled = true;
        try { await P().call('archive.folder.create', { archiveId, relativePath: path, name: field.value }); box.close(); window.AstroArchiveArchiveView.navigate(archiveId, path); }
        catch (error) { problem.textContent = error.message; }
        finally { create.disabled = false; }
      };
      field.addEventListener('keydown', event => { if (event.key === 'Enter') create.click(); });
      body.append(label, note, problem, create); setTimeout(() => field.focus());
    });
  }

  async function remove(list) {
    list = list.filter(movable);
    if (!list.length) return;
    const title = t('archive.context.moveTrash');
    if (!await U().confirm(title, t('archive.trashSelected', { count: list.length }), title)) return;
    for (const entry of list) await P().task('archive.entries.delete', { archiveId: entry.archiveId, relativePath: entry.relativePath, confirmed: true });
    selected.clear(); internal = null;
    window.AstroArchiveArchiveView.navigate(view().archiveId, view().path);
  }

  // Dropped files and folders: a browser hides their real paths, so they are sent to the
  // program first and imported from there as copies.
  async function walk(entry, prefix, out) {
    if (entry.isFile) { out.push({ name: prefix + entry.name, file: await new Promise((ok, fail) => entry.file(ok, fail)) }); return; }
    const reader = entry.createReader();
    for (;;) {
      const batch = await new Promise((ok, fail) => reader.readEntries(ok, fail));
      if (!batch.length) break;
      for (const child of batch) await walk(child, prefix + entry.name + '/', out);
    }
  }
  async function drop(event, archiveId, path) {
    const entries = [...event.dataTransfer.items].map(item => item.webkitGetAsEntry?.()).filter(Boolean);
    if (!entries.length) return;
    const files = []; for (const entry of entries) await walk(entry, '', files);
    const session = crypto.randomUUID().replaceAll('-', '');
    let folder = '';
    for (const [index, item] of files.entries()) {
      U().log?.(t('archive.uploading', { done: index + 1, total: files.length }));
      folder = (await P().upload(session, item.name, item.file)).folder;
    }
    if (folder) await bringIn([folder], archiveId, path, 'copy');
  }
  function dropTarget(element, resolve) {
    element.addEventListener('dragover', event => {
      if (!event.dataTransfer?.types.includes('Files') || !resolve(event)) return;
      event.preventDefault(); event.dataTransfer.dropEffect = 'copy'; element.classList.add('is-drop-target');
    });
    element.addEventListener('dragleave', () => element.classList.remove('is-drop-target'));
    element.addEventListener('drop', event => {
      element.classList.remove('is-drop-target');
      const place = resolve(event); if (!place || !event.dataTransfer?.types.includes('Files')) return;
      event.preventDefault(); event.stopPropagation();
      drop(event, place.archiveId, place.path).catch(error => U().error('archive', error));
    });
  }

  function buttons() {
    const current = window.AstroArchiveArchiveView?.current(); if (!current) return;
    const any = items().some(movable), writable = !current.shared && window.AstroArchivePython;
    const set = (id, enabled) => { const b = document.getElementById(id); if (b) b.disabled = !enabled; };
    set('archive-copy', any && writable); set('archive-cut', any && writable);
    set('archive-paste', writable); set('archive-new-folder', writable && current.entered);
  }
  const run = action => async () => { try { await action(); } catch (error) { U().error('archive', error); } };
  function connect() {
    for (const [id, icon, label, action] of [
      ['archive-copy', 'copy', 'archive.context.copy', () => put(items(), false)],
      ['archive-cut', 'cut', 'archive.context.cut', () => put(items(), true)],
      ['archive-paste', 'paste', 'archive.context.paste', () => paste()],
      ['archive-new-folder', 'newFolder', 'archive.newFolder', newFolder]]) {
      const button = document.getElementById(id); if (!button) continue;
      window.AstroArchiveIcons.mount(button, icon, t(label)); button.onclick = run(action);
    }
    // Settings → Archives: ask about pasted files that do not match the folder (off = always sort).
    const ask = document.getElementById('paste-ask');
    if (ask && window.AstroArchivePython) {
      const load = () => P().call('archive.paste.setting', {}).then(value => { ask.checked = value.ask !== false; }).catch(() => {});
      document.getElementById('settings-tab-archives')?.addEventListener('click', load);
      ask.onchange = () => P().call('archive.paste.setting', { ask: ask.checked }).catch(error => U().error('archive', error));
    }
    const panel = document.querySelector('#page-archive .content-panel');
    if (panel && window.AstroArchivePython) dropTarget(panel, () => view().shared ? null : view().entered ? { archiveId: view().archiveId, path: view().path } : { archiveId: null, path: '' });
    document.addEventListener('keydown', event => {
      const page = document.getElementById('page-archive');
      if (!page || page.hidden || document.querySelector('dialog[open]') || event.target.closest?.('input,textarea,select,[contenteditable]')) return;
      const ctrl = event.ctrlKey || event.metaKey, letter = event.key.toLowerCase();
      // Without selected files Ctrl+C / Ctrl+X stay ordinary text copying.
      if (ctrl && (letter === 'c' || letter === 'x') && (!items().length || String(window.getSelection?.() || ''))) return;
      const action = ctrl && letter === 'a' ? () => { for (const r of rows) selected.add(key(r.entry)); paint(); }
        : ctrl && letter === 'c' ? () => put(items(), false)
        : ctrl && letter === 'x' ? () => put(items(), true)
        : ctrl && letter === 'v' ? () => paste()
        : event.key === 'Delete' ? () => remove(items())
        : event.key === 'F2' && items().length === 1 ? () => window.AstroArchiveArchiveMenu.rename(items()[0].archiveId, items()[0])
        : null;
      if (!action) return;
      event.preventDefault(); run(action)();
    });
    buttons();
  }
  document.addEventListener('DOMContentLoaded', connect);
  window.AstroArchiveSelection = { reset, row, items, forMenu, put, paste, remove, newFolder, dropTarget, buttons, hasClipboard: () => Boolean(internal) };
})();
