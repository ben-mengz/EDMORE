"""
openscript: an open client for the TEM twin with the names of the AutoScript TEM API.

    from openscript import TemMicroscopeClient
    from openscript.enumerations import CameraType
    from openscript.structures import StagePosition

    m = TemMicroscopeClient()
    m.connect("127.0.0.1", 7524)            # the TEM twin of the Microscopy Hackathon 3 app

To run one script on the twin and on a real microscope, use connect(): it gives an openscript client when the server
is a twin, and the vendor's AutoScript client (if it is installed) when the server is a real AutoScript server.

    import openscript
    m = openscript.connect("127.0.0.1", 7524)

openscript is written from scratch for EDMORE (Apache-2.0). It is not made, endorsed or supported by Thermo Fisher
Scientific; "AutoScript" is their trademark and is used here only to say which API the names follow.
"""

__version__ = "0.1.0"

from .client import ApiException, Handle, TemMicroscopeClient   # noqa: E402,F401
from . import enumerations, structures                         # noqa: E402,F401


def connect(host="localhost", port=None, prefer=None):
    """A connected client: openscript for a twin, else the AutoScript client for a real AutoScript server.

    prefer="openscript" never falls back; prefer="autoscript" tries the vendor client first. The vendor client is
    wrapped so that openscript structures (Point, StagePosition, ...) passed to it are converted to its own."""
    first, second = ("autoscript", "openscript") if prefer == "autoscript" else ("openscript", "autoscript")
    errors = []
    for kind in (first,) if prefer == "openscript" else (first, second):
        try:
            if kind == "openscript":
                m = TemMicroscopeClient()
                m.connect(host, port)
                return m
            from ._vendor import connect_vendor
            return connect_vendor(host, port)
        except ImportError as ex:
            errors.append("%s: %s" % (kind, ex))
        except (ConnectionError, OSError) as ex:
            errors.append("%s: %s" % (kind, ex))
    raise ConnectionError("Could not connect to %s:%s (%s)" % (host, port or 7524, "; ".join(errors)))
