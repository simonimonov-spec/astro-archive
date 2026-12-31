"""The windows of the tools, the plugins and the pictures in the work area: size, edges and snapping, off screen.

    python Tools/check_windows.py

Works only in temporary folders, with its own settings and the plugins of this folder. The mouse goes through the
window system, as from the hand. Checks:
  - a window dragged wider is wider inside too: no empty strip beside the settings;
  - at most half of a window hides behind the edges of the work area, its top row never does, and an edge is not
    pulled out of the area;
  - let go at a side it takes half of the area, in a corner a quarter, at the top everything, as in Windows; the
    place is shown before that; pulled away it has its own size again, under the mouse;
  - snapped windows follow the work area and share their edge; results that come meanwhile do not change them;
  - what a plugin sends does not move or resize a window that the user has placed;
  - the mouse resting on ☐ opens the layouts, as in Windows 11: a click on a part puts the window there, and only
    layouts with room for a tool are offered; a click on ☐ itself still fills the area;
  - a picture snaps too, and its rows float over it only when it fills the area."""
from __future__ import annotations
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ.setdefault('QT_QPA_FONTDIR', r'C:\Windows\Fonts')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(1, str(ROOT / 'Tools'))
from check_explorer import Desk, answers, check, failures  # noqa: E402
from PySide6.QtCore import QEvent, QPoint, Qt, QThreadPool  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QToolButton, QWidget  # noqa: E402

PLUGINS = ('siril-auto', 'frame-inspector-ai')
COLUMN = ('Качество на кадрите', 'Покритие', 'Plate solver', 'Създаване на GIF', 'Пусни програма',
          ('siril-auto', 'automatic-stacking'), ('frame-inspector-ai', 'inspect'))  # only their settings, until there are results
WIDE = ('Бърз преглед', 'Отчет за обект', 'Памет')
FRAME = 2  # both 1 px borders of a window


class Hand:
    """The mouse, by places in the work area."""
    def __init__(self, desk):
        self.window, self.qt = desk.window, desk.qt
        self.area = desk.window.workspace.viewport()

    def pump(self, seconds=.02):
        end = time.time() + seconds
        while time.time() < end:
            self.qt.processEvents()
            time.sleep(.002)

    def _at(self, pos):
        return self.area.mapTo(self.window, pos)

    def go(self, pos):
        QTest.mouseMove(self.window.windowHandle(), self._at(pos))
        self.pump(.004)

    def drag(self, start, *ends, let_go=True):
        self.go(start)
        QTest.mousePress(self.window.windowHandle(), Qt.LeftButton, Qt.NoModifier, self._at(start))
        at = start
        for end in ends:
            for i in range(1, 7):
                self.go(at + (end - at) * (i / 6))
            at = end
        if let_go:
            self.let_go(at)

    def let_go(self, at):
        QTest.mouseRelease(self.window.windowHandle(), Qt.LeftButton, Qt.NoModifier, self._at(at))
        self.pump()

    def header(self, holder):
        """A place on the top row where nothing but the row is."""
        row = holder.widget().header
        spot = next(x for x in range(row.width() // 2, 0, -3) if row.childAt(x, 12) in (None, row.title))
        return row.mapTo(self.area, QPoint(spot, 12))

    def edge(self, holder, side):
        r = holder.geometry()
        return {'left': QPoint(r.left() + 2, r.center().y()), 'right': QPoint(r.right() - 2, r.center().y()),
                'bottom': QPoint(r.center().x(), r.bottom() - 2), 'corner': r.bottomRight() - QPoint(2, 2)}[side]


def opened(desk, hand, key, x=20, y=10):
    desk.window.open_plugin_tool(*key) if isinstance(key, tuple) else desk.window.open_tool(key)
    hand.pump(.9)
    holder = desk.window.tools[key].parentWidget()
    holder.move(x, y)
    hand.pump()
    return holder


def rect(holder):
    return holder.geometry().getRect()


def close(hand, *holders):
    for holder in holders:
        holder.close()
    for _ in range(2):  # the window, then what goes with it; nothing is deleted without a running event loop, and the tool would open in its old window
        hand.qt.sendPostedEvents(None, QEvent.DeferredDelete.value)
    hand.pump(.05)


def widening(desk, hand):
    for key in COLUMN:
        name, holder = key if isinstance(key, str) else key[0], opened(desk, hand, key)
        tool, before = holder.widget(), holder.width()
        hand.drag(hand.edge(holder, 'right'), hand.edge(holder, 'right') + QPoint(220, 0))
        page = tool.findChild(QWidget, 'fields')
        right = page.mapTo(holder, QPoint(page.width(), 0)).x()
        check(f'{name}: прозорецът се разширява', holder.width() == before + 220, f'{before} → {holder.width()}')
        check(f'{name}: настройките заемат цялата ширина', holder.width() - right <= 10, f'празни {holder.width() - right} px')  # 10: a scroll bar
        close(hand, holder)
    for key in WIDE:
        holder = opened(desk, hand, key)
        before = holder.width()
        hand.drag(hand.edge(holder, 'right'), hand.edge(holder, 'right') - QPoint(100, 0))
        check(f'{key}: прозорецът се стеснява', holder.width() == max(before - 100, holder.minimumSizeHint().width()), f'{before} → {holder.width()}')
        close(hand, holder)


def borders(desk, hand):
    area = hand.area
    holder = opened(desk, hand, 'Пусни програма', 300, 200)
    w, h, spot = holder.width(), holder.height(), hand.header(holder)
    hand.drag(spot, QPoint(area.width() - 25, area.height() + 300))
    hidden = holder.x() + w - area.width(), holder.y() + h - area.height()
    check('надясно и надолу се скрива най-много половината', 0 < hidden[0] <= (w + 1) // 2 and hidden[1] == h // 2, f'{hidden} от {w}×{h}')
    spot = hand.header(holder)
    hand.drag(spot, QPoint(spot.x(), -200), QPoint(spot.x(), 40))
    hand.drag(hand.header(holder), QPoint(300, 40), QPoint(300, 8))
    check('горният ред не се скрива', holder.y() == 0, str(rect(holder)))
    spot = hand.header(holder)
    hand.drag(spot, QPoint(22, spot.y() + 40))
    check('наляво се скрива най-много половината', -((w + 1) // 2) <= holder.x() < 0, str(rect(holder)))
    holder.move(300, 100)
    hand.drag(hand.edge(holder, 'right'), QPoint(area.width() + 200, 300))
    check('ръбът не излиза от полето', holder.geometry().right() == area.width() - 1, str(rect(holder)))
    hand.drag(hand.edge(holder, 'left'), QPoint(-150, 300))
    check('и левият', holder.x() == 0 and holder.geometry().right() == area.width() - 1, str(rect(holder)))
    hand.drag(hand.edge(holder, 'corner'), QPoint(40, 130))
    check('не става по-малък от съдържанието си', holder.width() >= holder.minimumSizeHint().width() and holder.height() == 200, str(rect(holder)))
    close(hand, holder)


def snapping(desk, hand):
    area = hand.area
    w, h = area.width(), area.height()
    half = w // 2
    places = {'лява половина': (QPoint(3, h // 2), (0, 0, half, h)), 'дясна половина': (QPoint(w - 3, h // 2), (w - half, 0, half, h)),
              'горе вляво': (QPoint(3, 30), (0, 0, half, h // 2)), 'долу вдясно': (QPoint(w - 3, h - 30), (w - half, h - h // 2, half, h // 2)),
              'цялото поле': (QPoint(half, 2), (0, 0, w, h))}
    holder = opened(desk, hand, 'Пусни програма', 200, 150)
    own = rect(holder)
    for name, (at, wanted) in places.items():
        hand.drag(hand.header(holder), at, let_go=False)
        sign = area.findChild(QWidget, 'snapsign')
        shown = sign is not None and sign.isVisible() and sign.geometry().getRect()
        during = holder.width(), holder.height()
        hand.let_go(at)
        near = lambda one, two: one and all(abs(a - b) <= 1 for a, b in zip(one, two))  # noqa: E731  (an odd width has no exact half)
        check(f'прилепва: {name}', near(rect(holder), wanted), f'{rect(holder)} вместо {wanted}')
        check(f'мястото се вижда преди пускането: {name}', near(shown, wanted), str(shown))
        check(f'дотогава прозорецът е със своя размер: {name}', during == own[2:], str(during))
        check('после знакът го няма', area.findChild(QWidget, 'snapsign') is None)
        spot = hand.header(holder)
        hand.drag(spot, spot + QPoint(2, 1))
        check('леко натискане не го отлепва', near(rect(holder), wanted), str(rect(holder)))
        away = QPoint(half + 60, 160)
        hand.drag(spot, away)
        check('издърпан, пак е със своя размер', rect(holder)[2:] == own[2:], str(rect(holder)))
        check('и е под мишката', holder.geometry().contains(away), f'{rect(holder)} {away}')
        holder.move(200, 150)
    hand.drag(hand.header(holder), places['лява половина'][0])
    holder.widget().header.maximize.emit()
    check('бутонът пълни полето и от половина', rect(holder) == (0, 0, w, h), str(rect(holder)))
    holder.widget().header.maximize.emit()
    check('и връща размера отпреди', rect(holder) == own, str(rect(holder)))

    other = opened(desk, hand, 'Създаване на GIF', 520, 100)
    hand.drag(hand.header(holder), places['лява половина'][0])
    hand.drag(hand.header(other), places['дясна половина'][0])
    hand.drag(QPoint(half - 3, 500), QPoint(half + 57, 500))
    check('общият ръб мести и двата прозореца', holder.geometry().right() + 1 == other.x() and abs(other.x() - half - 60) <= 1 and other.geometry().right() == w - 1,
          f'{rect(holder)} {rect(other)}')
    share = holder.width() / w
    desk.window.resize(desk.window.width() + 200, desk.window.height() + 60)
    hand.pump(.4)
    check('работното поле расте и те с него', holder.geometry().right() + 1 == other.x() and other.geometry().right() == area.width() - 1
          and holder.height() == area.height() and abs(holder.width() / area.width() - share) < .01, f'{rect(holder)} {rect(other)}')
    third = opened(desk, hand, 'Plate solver', area.width() - 340, 100)
    third.widget().header.maximize.emit()
    desk.window.workspace.setActiveSubWindow(holder)
    hand.drag(hand.edge(holder, 'left'), QPoint(60, 300))
    check('външният ръб мести само своя прозорец', holder.x() > 40 and rect(third) == (0, 0, area.width(), area.height()), f'{rect(holder)} {rect(third)}')
    third.widget().header.maximize.emit()
    desk.window.resize(desk.window.width() - 200, desk.window.height() - 60)
    hand.pump(.4)
    check('полето намаля: свободният прозорец остава поне наполовина видим', area.width() - third.x() >= third.width() // 2, f'{rect(third)} {area.width()}')
    close(hand, holder, other, third)


def results(desk, hand):
    """The chart of a tool and the fields of a plugin come while the window is snapped, hidden or half outside."""
    area = hand.area
    w, h = area.width(), area.height()
    holder = opened(desk, hand, 'Plate solver', 100, 50)
    tool = holder.widget()
    hand.drag(hand.header(holder), QPoint(3, h // 2))
    snapped = rect(holder)
    tool._open_chart(True)
    hand.pump(.5)
    check('резултатите не сменят размера на прилепен прозорец', rect(holder) == snapped, f'{snapped} → {rect(holder)}')
    hand.drag(hand.header(holder), QPoint(150, 200))
    check('отлепен, той има място и за тях', holder.width() >= holder.minimumSizeHint().width() and tool.right_part.width() >= 280, f'{rect(holder)} {tool.right_part.width()}')
    close(hand, holder)

    holder = opened(desk, hand, ('siril-auto', 'automatic-stacking'), 100, 20)
    tool = holder.widget()
    table = [*tool.elements, dict(type='table', id='check-table', columns=[dict(id='a', label='A')], rows=[])]
    tool.draw(table)
    hand.pump(1)
    holder.resize(700, holder.height())
    holder.hide()
    tool.draw(table)
    hand.pump(.9)
    holder.show()
    check('смален прозорец на плъгин пази размера си', holder.width() == 700, str(rect(holder)))
    holder.move(w - 360, h - 300)
    placed = rect(holder)
    tool.draw(table)
    hand.pump(.6)
    check('поставен наполовина навън, той не мърда и не се свива', rect(holder) == placed, f'{placed} → {rect(holder)}')
    close(hand, holder)


def layouts(desk, hand):
    area, window = hand.area, desk.window
    holder = opened(desk, hand, 'Пусни програма', 200, 150)
    own = rect(holder)
    button = next(b for b in holder.widget().header.findChildren(QToolButton) if b.text() == '☐')

    def at(widget, pos):
        return area.mapFromGlobal(widget.mapToGlobal(pos))

    def menu():
        return window.findChild(QWidget, 'snaplayouts')

    def click(pos):
        hand.go(pos)
        QTest.mouseClick(window.windowHandle(), Qt.LeftButton, Qt.NoModifier, area.mapTo(window, pos))
        hand.pump(.03)

    def rest():
        hand.go(QPoint(5, area.height() - 5))
        hand.go(at(button, button.rect().center()))
        hand.pump(.12)
        early = menu()
        hand.pump(.4)
        return early
    early = rest()
    check('менюто не се отваря при минаване през бутона', early is None)
    check('отваря се, когато мишката постои', menu() is not None and menu().isVisible())
    if menu() is None:
        return close(hand, holder)
    place = menu().geometry()
    check('то е под бутона и в прозореца', window.rect().contains(place) and place.top() > button.mapTo(window, QPoint(0, button.height())).y(), str(place))
    check('в тясно поле няма тесни части', min(p[2] - p[0] for p, _ in menu().zones) * area.width() >= 320 and len(menu().zones) == 9, str(len(menu().zones)))
    hand.go(QPoint(5, area.height() - 5))
    hand.pump(.5)
    check('затваря се, щом мишката се махне', menu() is None and rect(holder) == own)
    window.resize(2000, 900)
    hand.pump(.4)
    w, h = area.width(), area.height()
    rest()
    parts = [part for part, _ in menu().zones]
    check('в широко поле са шестте подредби на Windows 11', len(parts) == 17 and (1 / 3, 0, 2 / 3, 1) in parts and (.25, 0, .75, 1) in parts, str(len(parts)))
    wrong = []
    for n, part in enumerate(parts):
        if menu() is None:
            rest()
        click(at(menu(), menu().zones[n][1].center().toPoint()))
        edges = holder.x(), holder.y(), holder.geometry().right() + 1, holder.geometry().bottom() + 1
        if any(abs(e - share * side) > 1 for e, share, side in zip(edges, part, (w, h, w, h))) or menu() is not None:
            wrong.append((part, rect(holder)))
    check('всяка част поставя прозореца точно на мястото си', not wrong, str(wrong[:3]))
    check('и прозорецът е отпред', window.workspace.activeSubWindow() is holder)
    rest()
    click(at(button, button.rect().center()))
    check('натискане на ☐ пълни полето и затваря менюто', rect(holder) == (0, 0, w, h) and menu() is None, str(rect(holder)))
    hand.pump(.5)
    check('и то не се отваря пак само', menu() is None)
    hand.drag(hand.header(holder), QPoint(500, 300))
    check('издърпан, прозорецът е със своя размер', rect(holder)[2:] == own[2:], str(rect(holder)))
    holder.move(20, h - 60)
    rest()
    check('до долния ръб менюто се отваря нагоре', menu() is not None and window.rect().contains(menu().geometry()) and menu().geometry().bottom() < button.mapTo(window, QPoint(0, 0)).y())
    close(hand, holder)
    check('затвореният прозорец си взима и менюто', menu() is None)
    window.resize(1500, 900)
    hand.pump(.4)


def pictures(desk, hand):
    from check_tools import frame
    area = hand.area
    w, h = area.width(), area.height()
    picture = desk.window.open_image(str(frame(desk.root / 'picture.fit')), 'Снимка')
    hand.pump(.3)
    holder = picture.parentWidget()
    holder.move(150, 60)
    own = rect(holder)
    hand.drag(hand.header(holder), QPoint(w - 3, h // 2))
    check('снимката прилепва на половина', rect(holder)[1:] == (0, w - w // 2, h) or rect(holder)[1:] == (0, w // 2, h), str(rect(holder)))
    check('и редовете ѝ не лежат върху нея', not picture.floating)
    hand.drag(hand.header(holder), QPoint(w // 2, 2))
    check('горе пълни полето и редовете ѝ са върху нея', rect(holder) == (0, 0, w, h) and picture.floating, str(rect(holder)))
    hand.drag(hand.header(holder), QPoint(w // 2, 200))
    check('издърпана, е със своя размер', rect(holder)[2:] == own[2:] and not picture.floating, f'{own} {rect(holder)}')
    holder.setGeometry(100, 60, 500, 420)
    hand.pump()
    corner = picture.grip.mapTo(area, QPoint(6, 6))
    hand.drag(corner, QPoint(w + 200, h + 200))
    check('триъгълникът в ъгъла спира на ръба на полето', holder.geometry().bottomRight() == QPoint(w - 1, h - 1), str(rect(holder)))
    close(hand, holder)


def main():
    base = Path(tempfile.mkdtemp(prefix='astro-windows-check-'))
    answers()
    desk = Desk(base, ['M42'] * 2, window=True)
    from Interface import theme
    desk.qt.setStyleSheet(theme.STYLE)
    for name in PLUGINS:
        shutil.copytree(ROOT / 'Plugins' / name, base / 'Plugins' / name, ignore=shutil.ignore_patterns('__pycache__', 'tests'))
    plugins = desk.app.plugins
    plugins.scan()
    for name in PLUGINS:
        plugins.toggle(name, True, confirmed=True)
        plugins.allow_ui(name, plugins.records[name]['uiRevision'], True)
    desk.window.resize(1500, 900)
    hand = Hand(desk)
    hand.pump(.4)
    parts = dict(widening=widening, borders=borders, snapping=snapping, results=results, layouts=layouts, pictures=pictures)
    try:
        for name in sys.argv[1:] or parts:
            parts[name](desk, hand)
    finally:
        desk.window.prepare_exit = None
        desk.window.close()
        QThreadPool.globalInstance().waitForDone()
        desk.app.close()
        QApplication.processEvents()
        shutil.rmtree(base, ignore_errors=True)
    print('Готово.' if not failures else f'Грешки: {len(failures)}')
    return bool(failures)


if __name__ == '__main__':
    sys.exit(main())
