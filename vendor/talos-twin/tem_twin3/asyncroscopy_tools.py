"""asyncroscopy-style tools for the TEM twin's MCP server.

asyncroscopy (https://github.com/pycroscopy/asyncroscopy, MIT) drives a Thermo Fisher TEM through AutoScript and
exposes each command of its microscope device as an MCP tool named ``<DeviceClass>_<command>``. For a microscope
driven through AutoScript the class is ``AutoScriptMicroscope``. These tools have the same names, arguments and
units (SI: metres, seconds, radians), and run the same AutoScript calls on the twin, without Tango or a data server:
an acquisition returns its picture directly. So a prompt, skill or agent written for asyncroscopy works here with the
server name changed (``mcp__tem_twin__AutoScriptMicroscope_set_fov``).

Commands are adapted from asyncroscopy/instruments/electron_microscope/auto_script.py.
"""
import json
import math
from typing import Annotated, Literal, Optional

import numpy as np
from fastmcp.utilities.types import Image
from pydantic import Field

PREFIX = "AutoScriptMicroscope_"


def register(mcp, scope, lock, quiet, writable, to_png):
    """Add the asyncroscopy-style tools to ``mcp``. The other arguments are the server's own helpers."""
    scan = {"imsize": 512, "dwell_time": 2e-6, "scan_region": [0.0, 0.0, 1.0, 1.0]}

    def tool(fn=None, **kw):
        def wrap(f):
            return mcp.tool(name=PREFIX + f.__name__, **kw)(f)
        return wrap(fn) if fn else wrap

    def stem(m):
        from autoscript_tem_microscope_client.enumerations import OpticalMode
        if "stem" not in str(m.optics.optical_mode).lower():
            m.optics.optical_mode = OpticalMode.STEM

    @tool(annotations={"readOnlyHint": True})
    def get_parameters() -> dict:
        """Get the microscope status: system, vacuum, column valves, high tension, optical mode, beam blanking,
        defocus (m), field of view (m, STEM), stage [x, y, z (m), alpha, beta (deg)] and the scan settings."""
        from . import autoscript_compat as compat
        with lock, quiet():
            m = scope()
            o = m.optics
            mode = str(o.optical_mode)
            out = {"system": m.service.system.name, "vacuum": str(m.vacuum.state),
                   "column_valves": str(m.vacuum.column_valves.state),
                   "acceleration_voltage": float(m.source.acceleration_voltage.value), "optical_mode": mode,
                   "beam_blanked": bool(o.blanker.is_beam_blanked), "defocus": float(compat.get_defocus(m)),
                   "stage": _stage(m), "scan": dict(scan)}
            if "stem" in mode.lower():
                out["fov"] = float(o.scan_field_of_view)
            return out

    @tool
    def set_scan_settings(
        imsize: Annotated[Optional[int], Field(ge=16, le=4096, description="scan size in pixels")] = None,
        dwell_time: Annotated[Optional[float], Field(gt=0, le=1e-3, description="dwell time per pixel in s")] = None,
        scan_region: Annotated[Optional[list[float]], Field(min_length=4, max_length=4,
                               description="[left, top, width, height], fractions of the field 0..1")] = None,
    ) -> dict:
        """Set the scan used by acquire_scanned_image (asyncroscopy's SCAN device: imsize, dwell_time, scan_region)."""
        if imsize is not None:
            scan["imsize"] = int(imsize)
        if dwell_time is not None:
            scan["dwell_time"] = float(dwell_time)
        if scan_region is not None:
            scan["scan_region"] = [float(v) for v in scan_region]
        return dict(scan)

    @tool(annotations={"readOnlyHint": True}, timeout=600)
    def acquire_scanned_image(
        detector_list: Annotated[list[Literal["HAADF", "BF", "DF2", "DF4", "haadf", "bf", "df2", "df4"]],
                                 Field(description="scanning detectors; an empty list uses ['haadf']")] = ["haadf"],
    ) -> list:
        """Acquire a STEM image with the scanning detectors, using the scan settings (switches to STEM if needed).
        Returns its metadata and one picture per detector."""
        from autoscript_tem_microscope_client.enumerations import RegionCoordinateSystem
        from autoscript_tem_microscope_client.structures import Rectangle, Region, StemAcquisitionSettings
        detectors = [d.upper() for d in (detector_list or ["haadf"])]
        with lock, quiet():
            m = scope()
            stem(m)
            settings = StemAcquisitionSettings(dwell_time=scan["dwell_time"], detector_types=detectors, size=scan["imsize"],
                                               region=Region(RegionCoordinateSystem.RELATIVE, Rectangle(*scan["scan_region"])))
            images = m.acquisition.acquire_stem_images_advanced(settings)
            images = images if isinstance(images, list) else [images]
            info = {"detectors": detectors, "imsize": scan["imsize"], "dwell_time": scan["dwell_time"],
                    "scan_region": scan["scan_region"], "fov": float(m.optics.scan_field_of_view), "images": []}
            out = []
            for name, image in zip(detectors, images):
                a = np.asarray(image.data, dtype=np.float64)
                info["images"].append({"detector": name, "shape": list(a.shape), "mean": round(float(a.mean()), 2),
                                       "std": round(float(a.std()), 2)})
                out.append(Image(data=to_png(a), format="png"))
        return [json.dumps(info)] + out

    @tool(annotations={"readOnlyHint": True}, timeout=300)
    def acquire_camera_image(
        imsize: Annotated[Literal[512, 1024, 2048, 4096], Field(description="image size in pixels")] = 1024,
        exposure_time: Annotated[float, Field(gt=0, le=60, description="exposure in s")] = 0.2,
        camera_detector: Literal["BM-Ceta", "Flucam"] = "BM-Ceta",
    ) -> list:
        """Acquire a camera image (TEM mode). Returns its metadata and the picture."""
        with lock, quiet():
            m = scope()
            image = m.acquisition.acquire_camera_image(camera_detector, int(imsize), float(exposure_time))
            a = np.asarray(image.data, dtype=np.float64)
            info = {"camera_detector": camera_detector, "shape": list(a.shape), "exposure_time": exposure_time,
                    "mean": round(float(a.mean()), 2), "std": round(float(a.std()), 2)}
        return [json.dumps(info), Image(data=to_png(a), format="png")]

    @tool
    def place_beam(position: Annotated[list[float], Field(min_length=2, max_length=2,
                                                          description="[x, y], fractions of the scan field 0..1")]) -> dict:
        """Set the resting (paused-scan) beam position, [0:1]."""
        writable()
        with lock, quiet():
            o = scope().optics
            o.paused_scan_beam_position = [float(position[0]), float(position[1])]
            p = o.paused_scan_beam_position
            return {"position": [float(p.x), float(p.y)]}

    @tool
    def set_column_valves(state: Literal["open", "close"]) -> dict:
        """Open or close the column valves."""
        writable()
        with lock, quiet():
            valves = scope().vacuum.column_valves
            (valves.open if state == "open" else valves.close)()
            return {"column_valves": str(valves.state)}

    @tool
    def blank_beam() -> dict:
        """Blank the beam."""
        writable()
        with lock, quiet():
            o = scope().optics
            o.blanker.blank()
            return {"beam_blanked": bool(o.blanker.is_beam_blanked)}

    @tool
    def unblank_beam() -> dict:
        """Unblank the beam."""
        writable()
        with lock, quiet():
            o = scope().optics
            o.blanker.unblank()
            return {"beam_blanked": bool(o.blanker.is_beam_blanked)}

    @tool
    def set_defocus(defocus: Annotated[float, Field(ge=-1e-4, le=1e-4, description="defocus in m")]) -> dict:
        """Set the defocus in metres."""
        writable()
        from . import autoscript_compat as compat
        with lock, quiet():
            m = scope()
            compat.set_defocus(m, float(defocus))
            return {"defocus": float(compat.get_defocus(m))}

    @tool(annotations={"readOnlyHint": True})
    def get_defocus() -> float:
        """Read the defocus in metres."""
        from . import autoscript_compat as compat
        with lock, quiet():
            return float(compat.get_defocus(scope()))

    @tool
    def set_fov(fov: Annotated[float, Field(gt=1e-10, le=2e-4, description="field of view in m")]) -> dict:
        """Set the STEM field of view for the next acquisition, in metres (switches to STEM if needed)."""
        writable()
        with lock, quiet():
            m = scope()
            stem(m)
            m.optics.scan_field_of_view = float(fov)
            return {"fov": float(m.optics.scan_field_of_view)}

    @tool(annotations={"readOnlyHint": True})
    def get_fov() -> Optional[float]:
        """Read the STEM field of view in metres (null in TEM mode)."""
        with lock, quiet():
            o = scope().optics
            return float(o.scan_field_of_view) if "stem" in str(o.optical_mode).lower() else None

    def deflector(name, value=None):
        from autoscript_tem_microscope_client.structures import Point
        with lock, quiet():
            d = scope().optics.deflectors
            if value is not None:
                setattr(d, name, Point(float(value[0]), float(value[1])))
            p = getattr(d, name)
            return [float(p.x), float(p.y)]

    pair = Annotated[list[float], Field(min_length=2, max_length=2)]

    @tool
    def set_image_shift(shift: pair) -> list:
        """Set the image shift to [x, y] in metres."""
        writable()
        return deflector("image_shift", shift)

    @tool(annotations={"readOnlyHint": True})
    def get_image_shift() -> list:
        """Get the image shift as [x, y] in metres."""
        return deflector("image_shift")

    @tool
    def set_beam_tilt(tilt: pair) -> list:
        """Set the beam tilt to [x, y] in radians."""
        writable()
        return deflector("beam_tilt", tilt)

    @tool(annotations={"readOnlyHint": True})
    def get_beam_tilt() -> list:
        """Get the beam tilt as [x, y] in radians."""
        return deflector("beam_tilt")

    @tool(annotations={"readOnlyHint": True})
    def get_stage() -> list:
        """Get the stage position as [x, y, z, alpha, beta]: x, y, z in metres, tilts in degrees."""
        with lock, quiet():
            return _stage(scope())

    @tool
    def move_stage(position: Annotated[list[float], Field(min_length=3, max_length=5,
                                                          description="[x, y, z (m), alpha (deg), beta (deg)]")]) -> list:
        """Move the stage to [x, y, z, alpha, beta], x/y/z in metres and tilts in degrees (absolute)."""
        writable()
        from autoscript_tem_microscope_client.structures import StagePosition
        with lock, quiet():
            m = scope()
            kw = {"x": float(position[0]), "y": float(position[1]), "z": float(position[2])}
            if len(position) > 3:
                kw["a"] = math.radians(float(position[3]))
            if len(position) > 4:
                kw["b"] = math.radians(float(position[4]))
            m.specimen.stage.absolute_move(StagePosition(**kw))
            return _stage(m)

    @tool(timeout=300)
    def auto_focus() -> dict:
        """Run the microscope's autofocus: the STEM autofocus in STEM mode, the beam-tilt autofocus in TEM mode."""
        writable()
        from . import autoscript_compat as compat
        from autoscript_tem_microscope_client.structures import RunBeamTiltAutoFocusSettings, RunStemAutoFocusSettings
        with lock, quiet():
            m = scope()
            before = float(compat.get_defocus(m))
            if "stem" in str(m.optics.optical_mode).lower():
                m.auto_functions.run_stem_auto_focus(RunStemAutoFocusSettings(scanning_detector="HAADF", size=256, dwell_time=2e-6))
            else:
                m.auto_functions.run_beam_tilt_auto_focus(RunBeamTiltAutoFocusSettings(camera_detector="BM-Ceta"))
            return {"defocus_before": before, "defocus_after": float(compat.get_defocus(m))}


def _stage(m):
    p = m.specimen.stage.position
    out = [float(p.x), float(p.y), float(p.z or 0.0), math.degrees(p.a or 0.0)]
    b = getattr(p, "b", None)
    if b is not None:
        out.append(math.degrees(b))
    return out
