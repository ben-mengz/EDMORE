# SPDX-License-Identifier: BSD-3-Clause
"""NORTH tool of NOMAD: EDMORE's TEM and SEM twins in a container of their own, one per user.

The image (built by the NOMAD distribution from ``north/edmore/Dockerfile``) is JupyterLab with the EDMORE sources in
``/opt/edmore`` and this package; jupyter-server-proxy serves the gateway (:mod:`edmore_nomad.gateway`) at
``<server>/edmore/``, which starts the twins. The image can be set in ``nomad.yaml``
(``plugins.options.edmore_nomad.north_tools:edmore.north_tool.image``) or with ``EDMORE_NORTH_IMAGE``.
"""
import os

from nomad.config.models.north import NORTHTool
from nomad.config.models.plugins import NorthToolEntryPoint

IMAGE = os.environ.get("EDMORE_NORTH_IMAGE") or "ghcr.io/christophys/nomad-oasis-distro/edmore:main"

edmore_north_tool = NORTHTool(
    short_description="EDMORE's digital twins: a simulated Talos / Titan TEM and a ZEISS GeminiSEM 500, with their "
                      "pages, Python workbenches and JupyterLab to script them (openscript, SmartSEM API).",
    image=IMAGE,
    description="""### EDMORE digital twins

A simulated Thermo Fisher Talos F200X / Titan 300 TEM (scripted with openscript, which follows the AutoScript TEM API names) and a simulated ZEISS GeminiSEM 500
(SmartSEM Remote API), from [EDMORE](https://github.com/ben-mengz/EDMORE). The tool opens the twins' overview: their
pages, the Python workbenches with every function as an editable script, and JupyterLab with example notebooks.
Your uploads are in `~/uploads`.""",
    external_mounts=[],
    file_extensions=[],
    image_pull_policy="Always",
    default_url="/edmore/",
    mount_path="/home/jovyan",
    path_prefix="lab/tree",
    privileged=False,
    with_path=True,
    display_name="EDMORE digital twins",
)

edmore = NorthToolEntryPoint(
    id_url_safe="edmore",
    north_tool=edmore_north_tool,
)
