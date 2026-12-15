"""
TyphonHomography — a DREAM3D-NX Python plugin with one filter, "Apply
Homography (Typhon)": the homography Typhon's Basler homography plugin
keeps with a build (<build>/homography/<camera>_homography.json) applied to
an image geometry, onto a grid in mm. See README.md.
"""
from TyphonHomography.Plugin import TyphonHomography

__all__ = ['TyphonHomography', 'get_plugin']

try:
    from TyphonHomography.ApplyHomography import ApplyHomography
    __all__.append('ApplyHomography')
except ImportError:
    pass


def get_plugin():
    return TyphonHomography()
