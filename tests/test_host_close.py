# Beta 1.3 UI
"""The Python part stops soon after the window closes, but not on a reload or while work runs. No real server."""
import unittest
from types import SimpleNamespace

from Bridge.Desktop.host import should_stop


def server(last_seen, bye, running=False, owners=()):
    jobs = SimpleNamespace(snapshot=lambda: dict(tasks=[dict(state='running')] if running else []))
    return SimpleNamespace(last_seen=last_seen, bye=bye, service=SimpleNamespace(jobs=jobs, host_services=SimpleNamespace(owners=list(owners))))


class HostCloseTests(unittest.TestCase):
    def test_window_closed(self):
        self.assertFalse(should_stop(server(100, 101), 104))   # 3 s after closing: a reload could still come
        self.assertTrue(should_stop(server(100, 101), 107))    # nobody came back
        self.assertFalse(should_stop(server(103, 101), 107))   # reloaded: the page asked again

    def test_running_work_keeps_it_alive(self):
        self.assertFalse(should_stop(server(100, 101, running=True), 107))
        self.assertFalse(should_stop(server(100, 101, owners=['plugin']), 107))

    def test_no_window_for_long(self):
        self.assertFalse(should_stop(server(100, 0), 150))
        self.assertTrue(should_stop(server(100, 0), 191))


if __name__ == '__main__':
    unittest.main()
