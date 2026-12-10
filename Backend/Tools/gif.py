# Beta 1.3 UI
"""Make a GIF: the chosen frames in time order, optionally aligned and stretched alike.

The archive files are only read. The GIF goes to the frames' folder, a folder the user
picks, or the project (as a material in its "Резултати" group).
"""
from __future__ import annotations
import base64, io, math, tempfile, threading
from pathlib import Path

LIMIT = 300  # frames in one GIF


def _offset(reference, image):
    """Shift (dy, dx) that moves image onto reference, by phase correlation."""
    import numpy as np
    a = np.fft.fft2(np.nan_to_num(reference - np.nanmean(reference)))
    b = np.fft.fft2(np.nan_to_num(image - np.nanmean(image)))
    cross = a * np.conj(b)
    peak = np.fft.ifft2(cross / (np.abs(cross) + 1e-12)).real
    dy, dx = np.unravel_index(int(np.argmax(peak)), peak.shape)
    height, width = peak.shape
    return (dy - height if dy > height // 2 else dy), (dx - width if dx > width // 2 else dx)


def _time(header):
    return str(header.get('DATE-OBS') or header.get('DATE') or '')[:19]


def render(items, edge=640, align=True, same=True, crop=None, cancel=None, progress=None):
    """[(key, path)] -> [(key, image, time)] in time order, as 8-bit PIL images."""
    import numpy as np
    from PIL import Image
    from scipy.ndimage import shift
    from Backend.Fits.images import pixels, gray
    from Backend.Imaging.display import bayer_info, demosaic, stretch
    if not items:
        raise ValueError('Няма кадри за GIF.')
    if len(items) > LIMIT:
        raise ValueError(f'Най-много {LIMIT} кадъра в един GIF.')
    x, y, w, h = (crop or {}).get('x', 0), (crop or {}).get('y', 0), (crop or {}).get('w', 1), (crop or {}).get('h', 1)
    if not (0 <= x < 1 and 0 <= y < 1 and 0 < w <= 1 - x + 1e-9 and 0 < h <= 1 - y + 1e-9):
        raise ValueError('Невалидно изрязване.')
    edge = max(64, min(2000, int(edge)))
    frames = []
    for index, (key, path) in enumerate(items):
        if progress:
            progress(index, len(items), 'Четене на кадрите')
        if cancel is not None and cancel.is_set():
            raise InterruptedError()
        data, header, _ = pixels(path)
        step = max(1, math.ceil(max(data.shape[1] * w, data.shape[0] * h) / edge))
        info = bayer_info(header, data.shape) if data.ndim == 2 else None
        data = demosaic(data, info) if info else data
        frames.append((_time(header), key, data[::step, ::step].astype(np.float32)))
    frames.sort(key=lambda item: item[0])
    reference = frames[0][2]
    levels, result = None, []
    for when, key, data in frames:
        if data.shape[:2] != reference.shape[:2]:
            data = np.asarray(Image.fromarray(np.nan_to_num(gray(data) if data.ndim == 3 else data)).resize(reference.shape[1::-1]))
        if data.ndim != reference.ndim:  # mono and colour mixed: show all as mono
            data = gray(data) if data.ndim == 3 else data
        elif align and data is not reference:
            dy, dx = _offset(gray(reference) if reference.ndim == 3 else reference, gray(data) if data.ndim == 3 else data)
            data = shift(np.nan_to_num(data), (dy, dx) + ((0,) if data.ndim == 3 else ()), order=1, mode='constant')
        rows, columns = data.shape[:2]
        data = data[int(y * rows):int((y + h) * rows) or 1, int(x * columns):int((x + w) * columns) or 1]
        shown, used = stretch(data, dict(mode=0, fixed=levels) if levels else dict(mode=0))
        if same and levels is None:
            levels = used
        image = Image.fromarray((np.clip(shown, 0, 1) * 255).astype(np.uint8))
        if max(image.size) > edge:
            image.thumbnail((edge, edge))
        result.append((key, image, when))
    if progress:
        progress(len(items), len(items), 'Готово')
    return result


def stamp(image, text):
    from PIL import ImageDraw, ImageFont
    image = image.convert('RGB')
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=max(11, image.height // 28))
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    margin = max(4, image.height // 60)
    box = (margin, image.height - margin - (bottom - top) - 6, margin + right - left + 10, image.height - margin)
    draw.rectangle(box, fill=(0, 0, 0))
    draw.text((box[0] + 5, box[1] + 3 - top), text, fill=(235, 235, 235), font=font)
    return image


def label(when):
    return when.replace('T', ' ')[:16] + ' UT' if when else ''


class Gif:
    def __init__(self, catalog, plans):
        self.catalog, self.plans = catalog, plans

    def _items(self, ids):
        ids = [str(i) for i in ids or []]
        rows = {r['id']: r for r in self.catalog.query(dict(ids=ids), slim=True)} if ids else {}
        if any(i not in rows for i in ids):
            raise ValueError('Някои кадри вече ги няма в архива.')
        return [(rows[i], self.catalog.path(i)) for i in ids]

    def preview(self, ids, align, same, cancel, progress):
        """Small frames for the timeline and the player, in time order."""
        result = []
        items = self._items(ids)
        names = {row['id']: path.name for row, path in items}
        for row, image, when in render(items, 480, align, same, None, cancel, progress):
            stream = io.BytesIO(); image.convert('RGB').save(stream, format='JPEG', quality=85)
            result.append(dict(id=row['id'], name=names[row['id']], time=label(when),
                               image='data:image/jpeg;base64,' + base64.b64encode(stream.getvalue()).decode()))
        return dict(frames=result)

    def save(self, ids, edge=640, fps=8, align=True, same=True, crop=None, timestamp=True,
             pingpong=False, target='frames', plan='', folder=None, cancel=None, progress=None):
        items = self._items(ids)
        fps = max(.5, min(30, float(fps)))
        frames = render(items, edge, align, same, crop, cancel, progress)
        images = [stamp(image, label(when)) if timestamp and when else image.convert('RGB') for _, image, when in frames]
        if pingpong and len(images) > 2:
            images += images[-2:0:-1]
        first = frames[0][0]
        from Backend.Fits.images import component
        name = component(str(first['meta'].get('object') or 'GIF')) + '_' + (frames[0][2][:10] or 'кадри') + '.gif'
        if target == 'project':
            if not plan:
                raise ValueError('Отвори проекта, в който да се запише GIF-ът.')
            with tempfile.TemporaryDirectory() as folder:
                path = _write(images, Path(folder) / name, fps)
                report = self.plans.import_files(plan, [str(path)], '', threading.Event(), lambda *a: None,
                                                 self.plans.results_group(plan))
            if report['errors']:
                raise ValueError('GIF-ът не беше добавен към проекта: ' + str(report['errors'][0]))
            return dict(saved=True, project=True)
        if target == 'folder':
            if not folder or not Path(folder).is_dir():
                raise ValueError('Избери папка за GIF-а.')
        elif target == 'frames':
            folder = self.catalog.path(first['id']).parent
        else:
            raise ValueError('Непознато място за запис.')
        return dict(saved=True, path=str(_write(images, _free(Path(folder) / name), fps)))


def _free(path):
    candidate, number = path, 2
    while candidate.exists():
        candidate = path.with_name(f'{path.stem}_{number}{path.suffix}'); number += 1
    return candidate


def _write(images, path, fps):
    first, *rest = [image.convert('P', palette=1, colors=256) for image in images]  # 1 = Image.Palette.ADAPTIVE
    first.save(path, save_all=True, append_images=rest, duration=round(1000 / fps), loop=0)
    return path
