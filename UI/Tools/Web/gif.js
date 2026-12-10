// Beta 1.3 UI
// Make a GIF: the chosen frames in time order. Preview with play and a slider, settings on
// the right, the frames below (a click leaves a frame out or takes it back). The dashed
// box is the crop. Nothing in the archive changes; the GIF is a new file.
"use strict";
(() => {
  const P = () => window.AstroArchivePython;
  const t = (key, values) => window.AstroArchiveI18n.t('tools.' + key, values);
  const fail = error => window.AstroArchiveFunctions.error('tools', error);
  const SIZES = [320, 480, 640, 800, 1024];
  let root = null, frames = [], view = null, timer = 0, position = 0, serial = 0;
  let settings = {};

  function node(tag, text, className) {
    const element = document.createElement(tag);
    if (text != null) element.textContent = text;
    if (className) element.className = className;
    return element;
  }
  function check(key, onchange) {
    const input = node('input'); input.type = 'checkbox'; input.checked = settings[key];
    input.onchange = () => { settings[key] = input.checked; onchange?.(); show(); };
    const field = node('label', null, 'checkbox-field'); field.append(input, node('span', t('gif_' + key)));
    return field;
  }
  const included = () => frames.filter(frame => !settings.excluded.includes(frame.id));
  // The played order: the kept frames, and back again for "ping-pong".
  function sequence() {
    const kept = included();
    return settings.pingpong && kept.length > 2 ? [...kept, ...kept.slice(1, -1).reverse()] : kept;
  }

  function build(host) {
    root = node('div', null, 'tool-gif'); root.id = 'tool-gif';
    const stage = node('div', null, 'gif-stage');
    const frame = node('div', null, 'gif-frame');
    const image = node('img'); image.alt = '';
    const crop = node('div', null, 'gif-crop'); crop.append(node('span', null, 'gif-crop-handle'));
    const time = node('span', '', 'gif-time');
    const busy = node('p', '', 'gif-busy');
    frame.append(image, crop, time);
    stage.append(frame, busy);
    const play = node('button', '▶', 'quiet-button gif-play'); play.type = 'button'; play.setAttribute('aria-label', t('gif_play'));
    play.onclick = () => timer ? stop() : start();
    const slider = node('input'); slider.type = 'range'; slider.min = 0; slider.value = 0; slider.className = 'gif-slider';
    slider.setAttribute('aria-label', t('gif_position'));
    slider.oninput = () => { stop(); position = Number(slider.value); show(); };
    const count = node('span', '', 'gif-count');
    const player = node('div', null, 'gif-player'); player.append(play, slider, count);
    const main = node('div', null, 'gif-view'); main.append(stage, player);

    const side = node('aside', null, 'gif-settings');
    const speed = node('input'); speed.type = 'range'; speed.min = 1; speed.max = 30; speed.value = settings.fps;
    const speedText = node('span', t('gif_fps', { count: settings.fps }));
    speed.oninput = () => { settings.fps = Number(speed.value); speedText.textContent = t('gif_fps', { count: settings.fps }); if (timer) { stop(); start(); } };
    const speedField = node('label', null, 'gif-field'); speedField.append(node('span', t('gif_speed')), speed, speedText);
    const size = node('select');
    for (const value of SIZES) { const option = node('option', value + ' px'); option.value = value; size.append(option); }
    size.value = settings.edge; size.onchange = () => { settings.edge = Number(size.value); };
    const sizeField = node('label', null, 'gif-field'); sizeField.append(node('span', t('gif_size')), size);
    const target = node('fieldset', null, 'gif-target'); target.append(node('legend', t('gif_saveIn')));
    const plan = window.AstroArchiveTools.from?.() === 'plans' && window.AstroArchivePlans?.currentPlan?.();
    for (const key of ['frames', 'project', 'folder']) {
      const input = node('input'); input.type = 'radio'; input.name = 'gif-target'; input.value = key;
      input.checked = settings.target === key; input.disabled = key === 'project' && !plan;
      input.onchange = () => { settings.target = key; };
      const label = node('label', null, 'checkbox-field'); label.append(input, node('span', t('gif_to_' + key)));
      if (input.disabled) label.title = t('gif_noProject');
      target.append(label);
    }
    if (settings.target === 'project' && !plan) { settings.target = 'frames'; target.querySelector('input').checked = true; }
    const create = node('button', t('gif_create'), 'primary-button gif-create'); create.type = 'button';
    create.onclick = () => save(plan).catch(fail);
    const status = node('p', '', 'function-note gif-status');
    const options = node('div', null, 'gif-options');
    options.append(speedField, sizeField,
      check('crop'), check('align', reload), check('same', reload), check('timestamp'), check('pingpong', () => { position = 0; }), target);
    side.append(node('h3', t('gif_settings')), options, create, status);   // "Make the GIF" stays in sight

    const strip = node('div', null, 'gif-strip');
    const stripHead = node('div', null, 'gif-strip-head'); stripHead.append(node('strong', t('gif_frames')), node('span', t('gif_stripHint'), 'function-note'));
    const thumbs = node('div', null, 'gif-thumbs');
    strip.append(stripHead, thumbs);

    const top = node('div', null, 'gif-top'); top.append(main, side);
    root.append(top, strip);
    host.append(root);
    view = { stage, frame, image, crop, time, busy, play, slider, count, thumbs, status, create };
    new ResizeObserver(fit).observe(stage);
    image.onload = fit;
    cropping();
  }

  // The picture keeps its shape inside the stage; the crop box is drawn in its fractions.
  function fit() {
    const { stage, frame, image } = view;
    if (!image.naturalWidth) return;
    const scale = Math.min(stage.clientWidth / image.naturalWidth, stage.clientHeight / image.naturalHeight);
    frame.style.width = Math.floor(image.naturalWidth * scale) + 'px';
    frame.style.height = Math.floor(image.naturalHeight * scale) + 'px';
  }
  function cropping() {
    const { crop, frame } = view;
    const place = () => Object.assign(crop.style, { left: settings.box.x * 100 + '%', top: settings.box.y * 100 + '%', width: settings.box.w * 100 + '%', height: settings.box.h * 100 + '%' });
    place();
    crop.addEventListener('pointerdown', event => {
      event.preventDefault(); crop.setPointerCapture(event.pointerId);
      const resize = event.target.classList.contains('gif-crop-handle');
      const start = { x: event.clientX, y: event.clientY, box: { ...settings.box } }, width = frame.clientWidth, height = frame.clientHeight;
      const move = e => {
        const dx = (e.clientX - start.x) / width, dy = (e.clientY - start.y) / height, box = { ...start.box };
        if (resize) { box.w = Math.min(1 - box.x, Math.max(.05, box.w + dx)); box.h = Math.min(1 - box.y, Math.max(.05, box.h + dy)); }
        else { box.x = Math.min(1 - box.w, Math.max(0, box.x + dx)); box.y = Math.min(1 - box.h, Math.max(0, box.y + dy)); }
        settings.box = box; place();
      };
      crop.addEventListener('pointermove', move);
      crop.addEventListener('lostpointercapture', () => crop.removeEventListener('pointermove', move), { once: true });
    });
  }

  function show() {
    if (!view) return;
    const played = sequence();
    position = Math.min(position, Math.max(0, played.length - 1));
    const current = played[position];
    view.image.src = current?.image || '';
    view.time.textContent = current?.time || '';
    view.time.hidden = !settings.timestamp || !current?.time;
    view.crop.hidden = !settings.crop || !current;
    view.slider.max = Math.max(0, played.length - 1); view.slider.value = position;
    view.count.textContent = played.length ? `${position + 1} / ${played.length}` : '';
    view.create.disabled = !included().length;
    for (const thumb of view.thumbs.children) {
      thumb.classList.toggle('is-excluded', settings.excluded.includes(thumb.dataset.id));
      thumb.classList.toggle('is-current', thumb.dataset.id === current?.id);
    }
  }
  function start() {
    if (sequence().length < 2) return;
    view.play.textContent = '❚❚';
    timer = setInterval(() => { position = (position + 1) % sequence().length; show(); }, 1000 / settings.fps);
  }
  function stop() { clearInterval(timer); timer = 0; if (view) view.play.textContent = '▶'; }

  function thumbs() {
    view.thumbs.replaceChildren(...frames.map(frame => {
      const thumb = node('button', null, 'gif-thumb'); thumb.type = 'button'; thumb.dataset.id = frame.id;
      thumb.title = frame.name + (frame.time ? ' · ' + frame.time : '');
      const image = node('img'); image.src = frame.image; image.alt = frame.name; thumb.append(image);
      thumb.onclick = () => {
        settings.excluded = settings.excluded.includes(frame.id) ? settings.excluded.filter(id => id !== frame.id) : [...settings.excluded, frame.id];
        show();
      };
      return thumb;
    }));
  }
  // Align and same stretch change the pixels, so the frames are made again.
  async function reload() {
    const request = ++serial;
    stop();
    if (!settings.ids.length) return;
    view.busy.textContent = t('gif_preparing'); view.busy.hidden = false;
    try {
      const result = await P().task('tools.gif.preview', { ids: settings.ids, align: settings.align, same: settings.same },
        task => { if (request === serial && view) view.busy.textContent = t('gif_preparing') + ' ' + Math.round((task.progress || 0) * 100) + '%'; });
      if (request !== serial || !view) return;
      frames = result.frames;
      thumbs(); show();
      view.busy.hidden = true;
    } catch (error) {
      if (request === serial && view) { view.busy.textContent = error.message || String(error); }
    }
  }
  async function save(plan) {
    stop();
    view.create.disabled = true; view.status.textContent = t('gif_saving');
    try {
      const result = await P().task('tools.gif.save', {
        ids: included().map(frame => frame.id), edge: settings.edge, fps: settings.fps, align: settings.align, same: settings.same,
        crop: settings.crop ? settings.box : null, timestamp: settings.timestamp, pingpong: settings.pingpong,
        target: settings.target, plan: plan || ''
      }, task => { if (view) view.status.textContent = t('gif_saving') + ' ' + Math.round((task.progress || 0) * 100) + '%'; });
      if (!view) return;
      view.status.textContent = result.cancelled ? '' : result.project ? t('gif_savedProject') : t('gif_saved', { path: result.path.split(/[\\/]/).pop() });
      view.status.title = result.path || '';
    } catch (error) { if (view) view.status.textContent = ''; throw error; }
    finally { if (view) view.create.disabled = !included().length; }
  }

  function leave() { stop(); serial++; root?.remove(); root = view = null; frames = []; }

  window.AstroArchiveTools.register({
    id: 'gif', icon: 'gif', get name() { return t('gif'); },
    accepts: rows => rows.length < 2 ? t('needsTwo') : '',
    open(host, rows, saved) {
      leave();
      settings = { fps: 8, edge: 640, crop: false, align: true, same: true, timestamp: true, pingpong: false, target: 'frames',
        box: { x: .1, y: .1, w: .8, h: .8 }, excluded: [], ...(saved || {}), ids: rows.map(row => row.id) };
      position = 0;
      build(host); show();
      return reload();
    },
    state: () => { const { ids, ...kept } = settings; return kept; },
    leave
  });
})();
