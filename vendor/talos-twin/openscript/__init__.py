"""
openscript: an open client for the TEM twin's scripting API.

    from openscript import TemMicroscopeClient
    from openscript.enumerations import CameraType
    from openscript.structures import StagePosition

    m = TemMicroscopeClient()
    m.connect("127.0.0.1", 7524)            # the TEM twin of the Microscopy Hackathon 3 app

or, in one call, m = openscript.connect("127.0.0.1", 7524).

openscript is written from scratch for EDMORE (Apache-2.0) and talks to the twin only.
"""

__version__ = "0.1.0"

from .client import ApiException, Handle, TemMicroscopeClient   # noqa: E402,F401
from . import enumerations, structures                         # noqa: E402,F401


def connect(host="localhost", port=None):
    """A connected TemMicroscopeClient."""
    m = TemMicroscopeClient()
    m.connect(host, port)
    return m
