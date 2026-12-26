"""The MPC report of a set: what it holds, and the report for a set without moving objects.

The eighty columns are those of the Minor Planet Center, with the extra digit that the settings of IASC ask for:
number 1-5, designation 6-12, discovery mark 13, note 14, kind 15, time from 16, observatory 78-80.
"""
from __future__ import annotations
import re
from datetime import datetime

NOTHING = 'No moving objects detected'
PLACEHOLDER = 'xxx0000'   # the name that IASC gives to a star measured only to get the heading
ENOUGH = 3                # measurements of one object that IASC accepts
_LINE = re.compile(r'^(.{5})(.{7})[ *].[CBSsPeNn ]\d{4} \d\d \d\d\.\d+')


def objects(text):
    """How many times each object was measured: {designation: count}."""
    result = {}
    for line in text.splitlines():
        match = _LINE.match(line)
        if match:
            name = match[2].strip() or match[1].strip()
            result[name] = result.get(name, 0) + 1
    return result


def value(config, key):
    match = re.search(rb'(?m)^' + key.encode() + rb'=([^\r\n]*)', config)
    return match[1].decode('mbcs').strip() if match else ''


def nothing_found(config, net, now=None):
    """The report for a set in which nothing moves, as the guide of IASC shows it."""
    if not net:
        raise ValueError('Кадрите още не са измерени спрямо звездите. Изчакай Astrometrica да свърши.')
    now = now or datetime.now()
    return '\n'.join((f"COD {value(config, 'MPCCode')}", f"OBS {value(config, 'Observer')}", f"MEA {value(config, 'Measurer')}",
                      f"TEL {value(config, 'Telescope')}", f'ACK MPCReport file updated {now:%Y.%m.%d %H:%M:%S}', f'NET {net}', '',
                      f'     "{NOTHING}"', '', '----- end -----'))


def net(log):
    """The star catalogue of the last reduction, from the log of Astrometrica."""
    found = re.findall(r'(?m)^[\d:]+ - (.+): \d+ Records read', log)
    return found[-1] if found else ''


def counted(number, one, many):
    return f'{number} {one if number == 1 else many}'


def summary(text):
    """One line about a report and whether something in it asks for attention."""
    found = objects(text)
    if not found:
        return 'няма движещи се обекти', False
    few = [name for name, count in found.items() if count < ENOUGH]
    line = counted(len(found), 'обект', 'обекта') + ', ' + counted(sum(found.values()), 'измерване', 'измервания')
    return line + (f" · {', '.join(few)} има под {ENOUGH} измервания" if few else ''), bool(few)
