@echo off
setlocal DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
if not exist ".runtime\python\python.exe" (
    echo Place this file next to "Astro Archive Beta 2.cmd" and run it again.
    popd
    pause
    exit /b 1
)
".runtime\python\python.exe" -I -S -B -X utf8 -c "import pathlib,sys;exec(pathlib.Path(sys.argv[1]).read_text(encoding='utf-8').split('\n# Python\n',1)[1])" "%~f0"
set "rc=%errorlevel%"
popd
pause
exit /b %rc%
# Python
import hashlib
import json
import os
from pathlib import Path
import tempfile

OLD = '051538786301d31b755265241f8600e470dcb3c18d664745904b45fe4d32cd99'
FIXED = 'a9b888602f0d5cfe2f6298f842cb9023b96d4ec825a1cd21c6152f31fdb683c0'
INSTALLER = '110e83774b891c40e1bace0391f2a2dddc57d6cc2e64f478b2e8f1feb80d21a8'
PACKAGE = '253adfcb560e9ac88437e17f157de55592b4b2d39e18e1047743a79acc8d4ed3'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(name):
    path = Path(name)
    if path.is_symlink() or path.parent.is_symlink() or path.parent.is_junction():
        raise ValueError(f'Връзка вместо програмен файл или папка — {name}')
    return path.read_bytes()


def replace(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        out.write(data)
        out.flush()
        os.fsync(out.fileno())
    os.replace(out.name, path)


def repair():
    tag = json.loads(read('release.json'))['tag']
    if tag not in ('beta2', 'beta2.0.1') or Path('.git').exists() or not Path('start.pyw').is_file():
        raise ValueError('Използвайте само с разархивиран официален пакет Beta 2 или Beta 2.0.1.')
    ui = Path('Interface/updater.py')
    original = read(ui)
    fixed = original.replace(b"app.call('app.updates.install', {})",
                             b"app.updates.install()  # Shutdown has already stopped accepting bridge calls.")
    if digest(original) not in (OLD, FIXED) or digest(fixed) != FIXED:
        raise ValueError('Непознат файл Interface/updater.py. Няма направени промени.')
    changes = []
    if tag == 'beta2':
        # The immutable 2.0.1 ZIP ships the same broken UI. Keep only the known
        # corrected file during this specific upgrade. Later packages install normally.
        installer = Path('Tools/apply_update.py')
        data = read(installer)
        marker = b'                existed = target.exists()'
        guard = (f"                if (name == 'Interface/updater.py' and expected == '{PACKAGE}'\n"
                 f"                        and target.is_file() and digest(target) == '{FIXED}'):\n"
                 "                    continue\n").encode()
        clean = data.replace(guard + marker, marker, 1)
        if digest(clean) != INSTALLER or clean.count(marker) != 1:
            raise ValueError('Непознат инсталатор. Няма направени промени.')
        if data == clean:
            changes.append((installer, data, clean.replace(marker, guard + marker)))
    if original != fixed:
        changes.append((ui, original, fixed))
    if not changes:
        print('Поправката вече е приложена.')
        return
    print('Затворете Astro Archive. Ще бъдат поправени само програмни файлове в', Path.cwd())
    if input('За продължаване въведете Y и натиснете Enter: ').strip().lower() != 'y':
        raise SystemExit('Отказано.')
    backup = Path(tempfile.mkdtemp(prefix='UpdateBackup-', dir='.'))
    print('Резервно копие на променените файлове —', backup)
    for path, before, after in changes:
        compile(after, str(path), 'exec')
        (backup / path.name).write_bytes(before)
    done = []
    try:
        for path, before, after in changes:
            if read(path) != before:
                raise ValueError(f'Файлът се промени по време на поправката — {path}')
            replace(path, after)
            done.append((path, before))
            if read(path) != after:
                raise ValueError(f'Неуспешна проверка — {path}')
    except BaseException:
        for path, before in reversed(done):
            replace(path, before)
        raise
    print('Готово. Стартирайте Astro Archive. При предложена версия изберете „Изтегли и обнови“.')


try:
    repair()
except (OSError, ValueError, KeyError, TypeError, SyntaxError) as error:
    raise SystemExit(f'Поправката не завърши. {error}')
