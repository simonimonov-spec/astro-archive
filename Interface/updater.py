"""New versions: the installer looks for them, shows what is new and does everything. The program only starts it."""
import subprocess

from Backend.Foundation.home import ROOT

SETUP = ROOT / 'Tools' / 'AstroArchiveSetup.exe'


def check(quiet=True):
    """quiet: at start; the installer shows itself only when there is a new version."""
    try:
        subprocess.Popen([str(SETUP), '--check' if quiet else '--update'], cwd=SETUP.parent)
    except OSError:
        return False
    return True
