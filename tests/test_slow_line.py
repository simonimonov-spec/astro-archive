"""The same two programs over a line like the one through a tunnel: 5 MB/s, 40 ms there and back, and it breaks once."""
import socket, tempfile, threading, time, unittest
from collections import deque
from pathlib import Path
from tests.support import Program, join

SPEED, DELAY = 5e6, .02


class Line:
    """Between the programs: every connection passes here, all together at SPEED each way and DELAY late."""
    def __init__(self, target):
        self.target, self.moved, self.free, self.lock, self.open = target, [0, 0], [0., 0.], threading.Lock(), []
        self.door = socket.create_server(('127.0.0.1', 0))
        self.address = '127.0.0.1:%d' % self.door.getsockname()[1]
        threading.Thread(target=self.accept, daemon=True).start()

    def accept(self):
        while True:
            try:
                near = self.door.accept()[0]
                far = socket.create_connection(self.target)
            except OSError:
                return
            self.open += [near, far]
            for way, (a, b) in enumerate(((near, far), (far, near))):
                a.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                waiting, wake = deque(), threading.Semaphore(0)
                threading.Thread(target=self.read, args=(way, a, waiting, wake), daemon=True).start()
                threading.Thread(target=self.write, args=(b, waiting, wake), daemon=True).start()

    def read(self, way, a, waiting, wake):
        while True:
            try:
                data = a.recv(65536)
            except OSError:
                data = b''
            with self.lock:  # one line for all: the next piece starts when the one before it has passed
                now = time.perf_counter()
                self.free[way] = max(self.free[way], now) + len(data) / SPEED
                due = self.free[way]
                self.moved[way] += len(data)
            waiting.append((due + DELAY, data)), wake.release()
            if not data:
                return
            time.sleep(max(0, due - time.perf_counter()))

    def write(self, b, waiting, wake):
        while True:
            wake.acquire()
            due, data = waiting.popleft()
            time.sleep(max(0, due - time.perf_counter()))
            try:
                b.sendall(data) if data else b.shutdown(socket.SHUT_WR)
            except OSError:
                pass
            if not data:
                return

    def cut(self):
        for s in self.open:
            s.close()
        self.open.clear()


class Slow(unittest.TestCase):
    def test_the_line_is_full_and_a_break_costs_little(self):
        with tempfile.TemporaryDirectory(prefix='sharing-', ignore_cleanup_errors=True) as folder:
            work = Path(folder).resolve()
            host, guest = Program(work / 'host', archive=True), Program(work / 'guest')
            try:
                host.add(*range(4), side=(2000, 3000))
                join(host, guest)
                ip, _, port = host.plugin.hosting.partition(':')
                line = Line((ip, int(port)))
                next(iter(guest.plugin.sources.values()))['address'] = line.address
                rows = guest.catalog.query(dict(archive=guest.foreign()[0]['id']))
                ids, size = [r['id'] for r in rows], rows[0]['size']
                begun = time.perf_counter()
                guest.catalog.bring(ids[:2], whole=True)
                took, moved = time.perf_counter() - begun, line.moved[1]
                print(f'\n{2 * size / 1e6:.0f} MB in {took:.1f} s: {moved / 1e6:.1f} MB over the line at {moved / took / 1e6:.1f} of {SPEED / 1e6:.0f} MB/s')
                self.assertGreater(moved / took, .75 * SPEED)
                self.assertLess(moved, 1.7 * size)  # it was made smaller

                threading.Timer(took / 2, line.cut).start()
                begun, before = time.perf_counter(), line.moved[1]
                guest.catalog.bring(ids[2:], whole=True)
                again = line.moved[1] - before
                print(f'with a break: {time.perf_counter() - begun:.1f} s, {again / moved:.2f} of the bytes')
                self.assertLess(again, 1.6 * moved)
                there = {r['id']: r for r in host.catalog.query()}
                keys = {r['relative']: i for i, r in there.items()}
                for r in rows:
                    self.assertEqual(guest.catalog.path(r['id']).read_bytes(), host.catalog.path(keys[r['relative']]).read_bytes())
            finally:
                guest.close(), host.close()


if __name__ == '__main__':
    unittest.main()
