"""Връзка на прозореца на Beta 2 с локалната Core.dll."""
import ctypes
import functools
import hashlib
import json
import os
from contextlib import contextmanager
from pathlib import Path


class CoreError(RuntimeError):
    """Грешка при зареждане или управление на ядрото."""


CORE_ABI = 1


class Cursor(ctypes.Structure):
    _fields_ = [('position', ctypes.c_uint32), ('length', ctypes.c_uint32)]


class Resources(ctypes.Structure):
    _fields_ = [(key, ctypes.c_uint32) for key in
                ('workers', 'memory_mb', 'used_workers', 'used_mb', 'archive_busy', 'system_cpu', 'available_mb')]


class Request(ctypes.Structure):
    _fields_ = [(key, ctypes.c_uint32) for key in ('priority', 'kind', 'waited_ms')]


class Grant(ctypes.Structure):
    _fields_ = [(key, ctypes.c_uint32) for key in ('index', 'workers', 'memory_mb')]


def _check_file(path):
    """Проверка за повредено копие. Контролната сума не е цифров подпис."""
    checksum = path.with_suffix('.dll.sha256')
    try:
        with path.open('rb') as stream:
            actual = hashlib.file_digest(stream, 'sha256').hexdigest()
        expected = checksum.read_text(encoding='ascii').strip().lower()
    except FileNotFoundError as error:
        raise CoreError(f'Липсва необходим файл: {error.filename}') from error
    except (OSError, UnicodeError) as error:
        raise CoreError(f'Неуспешна проверка на {path.name}.\n{error}') from error
    if actual != expected:
        raise CoreError(f'{path.name} не съвпада с {checksum.name}. Възстанови двата файла от една компилация.')


def _bind(core, name, args, result):
    try:
        function = getattr(core, name)
    except AttributeError as error:
        raise CoreError(f'В Core.dll липсва задължителната функция {name}.') from error
    function.argtypes = args
    function.restype = result
    return function


def load_core():
    path = Path(__file__).resolve().parents[1] / 'Rust' / 'Core.dll'
    _check_file(path)
    try:
        core = ctypes.CDLL(str(path))
    except OSError as error:
        raise CoreError(f'Windows не успя да зареди {path}.\n{error}') from error

    version = _bind(core, 'astro_core_abi_version', [], ctypes.c_uint32)()
    if version != CORE_ABI:
        raise CoreError(f'Несъвместима Core.dll. Очаквана версия на интерфейса {CORE_ABI}, намерена {version}.')

    # Проверяваме целия интерфейс, включително затварянето, преди първия старт.
    session = ctypes.c_uint64
    _bind(core, 'astro_core_start', [], session)
    _bind(core, 'astro_core_history_next', [Cursor,ctypes.c_int32,ctypes.c_uint32,ctypes.c_bool],Cursor)
    _bind(core, 'astro_core_groups', [ctypes.c_char_p,ctypes.c_size_t,ctypes.c_void_p,ctypes.c_size_t],ctypes.c_int64)
    _bind(core, 'astro_core_projects', [ctypes.c_char_p,ctypes.c_size_t,ctypes.c_void_p,ctypes.c_size_t],ctypes.c_int64)
    _bind(core, 'astro_core_contract', [ctypes.c_char_p,ctypes.c_size_t,ctypes.c_void_p,ctypes.c_size_t],ctypes.c_int64)
    ptr = ctypes.c_void_p
    _bind(core, 'astro_core_events_new', [], ptr)
    _bind(core, 'astro_core_events_free', [ptr], None)
    _bind(core, 'astro_core_emit', [ptr, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_uint64], ctypes.c_uint64)
    _bind(core, 'astro_core_notices', [ptr, ptr, ctypes.c_size_t], ctypes.c_int64)
    _bind(core, 'astro_core_acknowledge', [ptr, ctypes.c_uint64, ctypes.c_bool], None)
    _bind(core, 'astro_core_recovery_kind', [ctypes.c_char_p, ctypes.c_size_t], ctypes.c_uint8)
    _bind(core, 'astro_core_disk_sample', [ctypes.c_uint8], ctypes.c_uint64)
    _bind(core, 'astro_core_parallelism', [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint64], ctypes.c_uint32)
    _bind(core, 'astro_core_analysis_workers', [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint64], ctypes.c_uint32)
    _bind(core, 'astro_core_schedule', [Resources, ctypes.POINTER(Request), ctypes.c_size_t,
          ctypes.POINTER(Grant)], ctypes.c_int32)
    _bind(core, 'astro_core_settings', [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_uint32,
          ctypes.c_uint8, ctypes.c_void_p, ctypes.c_size_t], ctypes.c_int64)
    _bind(core, 'astro_core_profile_file', [ctypes.c_wchar_p, ctypes.c_size_t, ctypes.c_uint8,
          ctypes.c_char_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_size_t], ctypes.c_int64)
    _bind(core, 'astro_core_user_profile', [ctypes.c_wchar_p, ctypes.c_size_t, ctypes.c_uint8,
          ctypes.c_char_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t], ctypes.c_int64)
    _bind(core, 'astro_core_claim_catalog', [session, ctypes.c_wchar_p, ctypes.c_size_t], ctypes.c_int64)
    _bind(core, 'astro_core_begin_exit', [session, ctypes.c_uint8], ctypes.c_uint8)
    for name in ('is_running', 'restart_requested', 'mark_clean', 'stop'):
        _bind(core, 'astro_core_' + name, [session], ctypes.c_uint8)
    return core


@functools.lru_cache(maxsize=1)
def _contract_core():
    return load_core()


def contract(kind, value, **more):
    """Проверка на данни от плъгин в Core.dll (contracts.rs); грешката е ValueError с текста за потребителя."""
    raw = json.dumps(dict(kind=kind, value=value, **more), ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
    core, size = _contract_core(), max(4096, len(raw) + 1024)
    while True:
        output = ctypes.create_string_buffer(size)
        used = core.astro_core_contract(raw, len(raw), output, size)
        if used < 0:
            raise ValueError('Невалидни данни от плъгин.')
        if used <= size:
            break
        size = used
    reply = json.loads(output.raw[:used])
    if 'error' in reply:
        raise ValueError(reply['error'])
    return reply['ok']


def schedule(core, resources, requests):
    queue = (Request * len(requests))(*requests)
    grant = Grant()
    status = core.astro_core_schedule(resources, queue, len(queue), ctypes.byref(grant))
    if status < 0:
        raise CoreError('Невалидни данни за разпределяне на задачите.')
    return grant if status else None


def group_request(core, **request):
    project = 'project' in request
    raw = json.dumps(request['project'] if project else request,ensure_ascii=False,separators=(',',':')).encode()
    call = core.astro_core_projects if project else core.astro_core_groups
    buf = ctypes.create_string_buffer(max(4096,len(raw) if project else 0))
    while True:
        used = call(raw,len(raw),buf,len(buf))
        if used < 0:
            raise ValueError({
                -2:'Провери името на групата и дължината му.',
                -3:'Най-много 40 подгрупи в група.',
                -4:'Непознат вид група.',
                -5:'Подгрупата или родителят не е намерен в тази група.',
                -6:'На това ниво вече има подгрупа с такова име.',
                -7:'Допускат се до 8 нива на подгрупи.',
                -8:'Подгрупа не може да бъде преместена в себе си или в свой наследник.',
                -9:'Непознато състояние на групата.',
                -10:'Невалидни условия за приемане на файлове.',
                -11:'Невалидни данни за диаграмата.',
                -12:'Въведи заглавие до 120 знака, текст до 16 000 знака и до 100 материала.',
                -13:'Провери задачите за липсващи връзки, повторени номера, цикъл или повече от 8 нива.',
                -14:'Задача с подзадачи се изпълнява чрез тях. Премахни отделното автоматично условие.',
                -15:'Операцията изисква отделно потвърждение.',
                -16:'Изборът съдържа заключен запис. Първо го отключи.',
                -17:'Първо приключи или спри текущата автоматизация.',
                -18:'Копието е незавършено и не може да бъде премахнато.',
                -19:'Мястото е заето. Няма да заменя съществуващ запис.',
                -20:'Невалиден или неподдържан преносим проект.',
                -21:'Проектът надхвърля 20 000 файла.',
                -22:'Провери стрелките на схемата за цикъл, повторен изход или връзка към входен блок.',
            }.get(used,'Невалидни данни за групите.'))
        if used <= len(buf):
            return json.loads(buf.raw[:used])
        buf = ctypes.create_string_buffer(used)


class InvalidProfile(ValueError):
    """Профилът е повреден. Може да се предложи проверено копие."""


def _profile_result(function, args, size):
    while True:
        output = ctypes.create_string_buffer(size) if size else None
        used = function(*args, output, size)
        if used == -2:
            raise CoreError('Неподдържана версия на профила. Файлът е запазен без промени.')
        if used == -7:
            raise InvalidProfile('Липсва profile.json.')
        if used in (-1, -3):
            raise InvalidProfile('Невалиден JSON.' if used == -1 else 'Невалидни полета в профила.')
        if used <= -1000:
            code = -1000 - used
            raise OSError(code, ctypes.FormatError(code) if code else 'Грешка при достъп до профила.')
        if used < 0:
            raise CoreError({
                -4: 'Папката или файлът на профила не са разрешени.',
                -5: 'Историята на настройките е повредена.',
                -6: 'Няма валидно резервно копие на профила.',
                -8: 'Файловете са променени. Започни възстановяването отново.',
                -9: 'Невалиден потребителски профил. Избери файл .astroprofile от Beta 2.',
            }.get(used, 'Грешка при обработка на профила.'))
        if used == 0:
            return None
        if used <= size:
            return output[:used]
        size = used


def normalize_profile(core, raw, *, restore=False):
    args = (raw, len(raw), os.cpu_count() or 1, restore)
    return json.loads(_profile_result(core.astro_core_settings, args, len(raw) + 1024))


def profile_file(core, folder, operation, raw=b''):
    path = str(folder.absolute())
    units = len(path.encode('utf-16-le', errors='surrogatepass')) // 2
    mode = {'load': 0, 'save': 1, 'preview': 2, 'restore': 3}[operation]
    args = (path, units, mode, raw, len(raw), os.cpu_count() or 1)
    return _profile_result(core.astro_core_profile_file, args, 16384 if mode in (0, 2) else 0)


def user_profile(core, operation, value=None, path=''):
    mode = {'check': 0, 'export': 1, 'import': 2}[operation]
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False).encode() if value is not None else b''
    units = len(path.encode('utf-16-le', errors='surrogatepass')) // 2
    result = _profile_result(core.astro_core_user_profile, (path, units, mode, raw, len(raw)),
                             65536 if mode == 2 else 0)
    if result:
        return json.loads(result)


def claim_catalog(core, session_id, folder):
    """Дължината е в UTF-16 единици, включително за имена извън BMP."""
    path = str(folder)
    units = len(path.encode('utf-16-le', errors='surrogatepass')) // 2
    status = core.astro_core_claim_catalog(session_id, path, units)
    if status > 2:
        detail = ctypes.FormatError(status - 3) if status > 3 else 'Невалиден запис или сесия.'
        raise CoreError(f'Неуспешно заключване на папката {path}\n{detail}')
    return status


@contextmanager
def core_session(core=None):
    """Сесията обхваща създаването на App и целия цикъл на Qt."""
    if core is None:
        core = load_core()
    session_id = core.astro_core_start()
    if not session_id:
        raise CoreError('Core.dll отказа стартиране на нова сесия.')
    try:
        yield session_id
    finally:
        if not core.astro_core_stop(session_id):
            raise CoreError('Core.dll не потвърди затварянето на сесията.')
