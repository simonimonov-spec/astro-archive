"""Standard frame review based on measurements from comparable exposures."""
from math import isfinite

VERSION = 'standard-review-1'


def standard_review(frames, settings):
    """Warnings and a recommendation for every frame against the comparable frames of its series.
    The settings are read here; the series, statistics and verdicts are in Imaging.dll
    (Rust/Imaging/src/review.rs). The rows are updated in place, as before."""
    from Core.imaging_native import review

    def limit(name, default):
        try:
            value = float(settings.get(name, default))
        except (TypeError, ValueError):
            return default
        return value if isfinite(value) and value >= 0 else default

    numbers = dict(starsPercent=limit('starsPercent', 65), fwhmRatio=limit('fwhmRatio', 1.5),
                   backgroundRatio=limit('backgroundRatio', 1.25), roundness=limit('roundness', .6),
                   absoluteFwhm=limit('absoluteFwhm', 0))
    switches = {name: bool(settings.get(name, True)) for name in
                ('checkBackground', 'checkStars', 'checkFwhm', 'checkRoundness', 'checkAbsolute')}
    keys = ('skyMedian', 'background', 'noise', 'fwhm', 'roundness', 'stars', 'brightStarSignal', 'width', 'height')
    sent = []
    for row in frames:
        meta = row.get('meta') or {}
        header = meta.get('headers') or {}
        item = {k: _plain(row[k]) for k in keys if k in row}
        item.update(meta={k: _plain(meta.get(k)) for k in ('object', 'night', 'telescope', 'sensor', 'filter', 'exposure')} | dict(
                        headers={k: _plain(header.get(k)) for k in ('XBINNING', 'YBINNING', 'GAIN', 'OFFSET', 'PANEL')}),
                    registered=row.get('transform') is not None, error=bool(row.get('error')),
                    warnings=[w for w in row.get('warnings', []) if isinstance(w, dict)])
        sent.append(item)
    for row, result in zip(frames, review(sent, dict(numbers, **switches))):
        row.update(result)


def _plain(value):
    """A measurement as JSON: a non-finite float is no measurement (finite() refused it before too)."""
    return None if isinstance(value, float) and not isfinite(value) else value
