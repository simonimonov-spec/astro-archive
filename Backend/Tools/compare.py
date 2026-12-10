# Beta 1.3 UI
"""Compare frames: the stars and FWHM shown under each window. Reads the file, writes nothing."""
from __future__ import annotations


def measure(catalog, ident):
    from Backend.Analysis.quality import measure as frame
    result = frame((ident, catalog.path(ident), 'frames'))
    fwhm, scale = result.get('fwhm'), result.get('pixelScale')
    return dict(stars=result['stars'], fwhm=fwhm, fwhmArcsec=fwhm * scale if fwhm and scale else None)
