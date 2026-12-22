# SPDX-License-Identifier: BSD-3-Clause
"""The TEM twin from Python in the EDMORE container, with the client chosen in one place.

    from edmore_nomad.tem import connect, enumerations, twin_setting
    microscope = connect()                          # localhost:7524, the TEM twin
    CameraType = enumerations().CameraType
    twin_setting(microscope, "twin.holder=in")

The client is the Python module named by ``EDMORE_TEM_CLIENT`` (default ``openscript``, EDMORE's own client in
``vendor/talos-twin/openscript``). Any module with the same interface (``TemMicroscopeClient`` with ``connect(host,
port)``, a submodule ``enumerations``) can be used instead by installing it in the image and setting
``EDMORE_TEM_CLIENT`` to its name; scripts that use this module need no change. The gateway then starts the twin with
``TEM_TWIN_OPENSCRIPT_ONLY=0``, so that it also serves clients that do not speak openscript's protocol (the twin's
``api_server.py``); with openscript it is 1.
"""
import importlib
import os

DEFAULT_CLIENT = "openscript"
PORT = 7524


def client_name():
    return os.environ.get("EDMORE_TEM_CLIENT", "").strip() or DEFAULT_CLIENT


def client_module():
    """The module of the TEM client."""
    return importlib.import_module(client_name())


def enumerations():
    """The client's enumerations (CameraType, ...)."""
    return importlib.import_module(client_name() + ".enumerations")


def connect(host="localhost", port=PORT):
    """A client connected to the TEM twin (or to any server of the same API)."""
    m = client_module().TemMicroscopeClient()
    m.connect(host, port)
    return m


def _configuration_path():
    """Attribute path from ``microscope.service`` to the server configuration, from openscript's interface tables."""
    try:
        from openscript import _api
    except ImportError:
        return None
    for key in _api.STATIC:
        parts = key.split(".")
        if key.startswith("Service.") and parts[-2:] == ["Server", "Configuration"]:
            return [_api.STATIC[".".join(parts[:i])] for i in range(2, len(parts) + 1)]
    return None


def twin_configuration(microscope):
    """The server configuration object of the API, through which the twin takes its ``twin.*`` settings."""
    path = _configuration_path()
    if path is None:                              # without openscript: the service object that has a server
        for name in dir(microscope.service):
            obj = getattr(microscope.service, name, None)
            if hasattr(getattr(obj, "server", None), "configuration"):
                path = [name, "server", "configuration"]
                break
    if path is None:
        raise RuntimeError("the TEM client has no server configuration")
    obj = microscope.service
    for name in path:
        obj = getattr(obj, name)
    return obj


def twin_setting(microscope, text):
    """A setting of the twin, e.g. ``twin.holder=in`` (the twin's specimen holder); returns the twin's answer."""
    return twin_configuration(microscope).get_value(text)
