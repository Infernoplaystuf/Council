"""The DREAM3D-NX plugin object (the simplnx Python plugin layout)."""
import simplnx as nx

_filters = []

try:
    from TyphonHomography.ApplyHomography import ApplyHomography
    _filters.append(ApplyHomography)
except ImportError:
    pass


class TyphonHomography:
    def __init__(self) -> None:
        pass

    def id(self) -> nx.Uuid:
        return nx.Uuid('5d0a3e8c-6f0b-4d1e-9b52-7a3e6c1f2b90')

    def name(self) -> str:
        return 'TyphonHomography'

    def description(self) -> str:
        return ('Apply the homography Typhon keeps with a build to its raw '
                'camera pictures.')

    def vendor(self) -> str:
        return 'The Council (Typhon)'

    def get_filters(self):
        return _filters
