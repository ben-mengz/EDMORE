"""
AutoScript TEM calls that are not the same on every server, each with a documented fallback.

The twin's auto functions must also run on a real Talos F200X, whose AutoScript server can differ from the twin's:

- focus / defocus / blanking: optics.focus, optics.defocus, optics.blank() and optics.unblank() are deprecated in the
  1.17 client (optics.focusing.tem.*, optics.blanker.*). The current call is tried first, the deprecated one only if a
  server does not answer it.
- beam size: optics.beam_diameter exists only on three-condenser columns. On a two-condenser column (Talos F200X) the
  C2 lens (optics.intensity) sets the beam size; BeamSize calibrates intensity against the beam measured on the beam
  camera and then sets a diameter in metres the same way.
- beam-tilt pivot points: the generic optics.alignments.read/write_parameter calls are public, but the element names
  are not documented. pivot_parameters() takes them from get_available_parameters() (or from the settings) and never
  writes a name the server did not list.
- the auto functions run_beam_centering, run_aperture_centering and run_rotation_center_alignment have no parameter
  documentation in the 1.17 client and may be missing on a server. run_auto_function() falls back to the matching
  AutoAligner step, which uses documented calls only.
- writes that a user account may not be allowed to make (gun tilt, gun shift) are probed with writable() first.
- licensed calls: on the Talos F200X (2026-11-24) optics.alignments.* and run_beam_centering / run_aperture_centering
  answer "Valid Joint Prototype Development license is needed"; is_license_error() recognises it, the pivot step is
  skipped and the centering auto functions fall back to AutoAligner steps.
- apertures: the Talos server reports diameters in µm (Aperture(name=150, diameter=150)) where the twin used metres;
  aperture_m() / aperture_um() accept both. C1 and C2 are fixed (is_retractable False); a retracted objective or SA
  mechanism refuses aperture and position reads ("Aperture mechanism is retracted.").
- frames: the FluCam returns 512 x 512 when 256 is asked for, so the field of view comes from the frame's own shape.
"""

import logging
import math
import re
import warnings

import numpy as np

log = logging.getLogger("tem_twin.compat")


def _either(current, deprecated):
    """current() first; deprecated() only if current() fails. Raises current()'s error if both fail."""
    try:
        return current()
    except Exception as first:                       # noqa: BLE001 - any server refusal: try the old call
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", DeprecationWarning)
                value = deprecated()
            log.info("deprecated AutoScript call used (%s)", first)
            return value
        except Exception:                            # noqa: BLE001
            raise first


# ------------------------------------------------------------------ focus, defocus, blanking
def get_defocus(m):
    return _either(lambda: m.optics.focusing.tem.defocus, lambda: m.optics.defocus)


def set_defocus(m, value):
    _either(lambda: setattr(m.optics.focusing.tem, "defocus", float(value)), lambda: setattr(m.optics, "defocus", float(value)))


def get_focus(m):
    return _either(lambda: m.optics.focusing.tem.focus, lambda: m.optics.focus)


def set_focus(m, value):
    _either(lambda: setattr(m.optics.focusing.tem, "focus", float(value)), lambda: setattr(m.optics, "focus", float(value)))


def blank(m):
    _either(lambda: m.optics.blanker.blank(), lambda: m.optics.blank())


def unblank(m):
    _either(lambda: m.optics.blanker.unblank(), lambda: m.optics.unblank())


# ------------------------------------------------------------------ permissions
def writable(get, set_):
    """Write the value a control already has. (True, "") if the server accepts it, else (False, reason)."""
    try:
        set_(get())
        return True, ""
    except Exception as ex:                          # noqa: BLE001
        return False, "%s: %s" % (type(ex).__name__, ex)


def beam_diameter_um(m, digits=3):
    """optics.beam_diameter in µm, or None where the server has no beam diameter (two-condenser columns)."""
    try:
        return round(float(m.optics.beam_diameter) * 1e6, digits)
    except Exception:                                # noqa: BLE001
        return None


NO_BEAM_DIAMETER = ("this microscope has two condenser lenses: AutoScript has no beam_diameter here. Set the beam "
                    "size with Intensity (C2 lens); auto align calibrates it on the beam camera")


def has_beam_diameter(m):
    """True if optics.beam_diameter can be read and written (three-condenser columns)."""
    return writable(lambda: m.optics.beam_diameter, lambda v: setattr(m.optics, "beam_diameter", v))[0]


def camera_names(m):
    try:
        return [str(c) for c in m.detectors.camera_detectors]
    except Exception:                                # noqa: BLE001
        return None


def has_camera(m, name):
    names = camera_names(m)
    return names is None or str(name).lower() in [n.lower() for n in names]


# ------------------------------------------------------------------ licences, apertures, frames
FRAME_PX = 512          # smallest camera frame the Talos gives (BM-Ceta and FluCam; 256 returns 512 x 512)


def is_license_error(ex):
    return "license" in str(ex).lower() or "licence" in str(ex).lower()


def aperture_m(ap):
    """An Aperture's diameter in metres. Servers report metres (twin) or µm (Talos: diameter=150); no aperture is
    0.5 m wide, so a value of 0.5 or more is µm."""
    d = float(ap.diameter or 0.0)
    return d * 1e-6 if d >= 0.5 else d


def aperture_um(ap):
    return aperture_m(ap) * 1e6


def is_retractable(mech):
    try:
        return bool(mech.is_retractable)
    except Exception:                                # noqa: BLE001 - older servers: assume it is
        return True


def is_inserted(mech):
    try:
        return str(mech.insertion_state) == "Inserted"
    except Exception:                                # noqa: BLE001
        return False


def current_aperture_um(mech):
    """Diameter (µm) of the selected aperture, or None when the mechanism is retracted (the Talos refuses the read)."""
    if not is_inserted(mech):
        return None
    try:
        return round(aperture_um(mech.aperture), 1)
    except Exception:                                # noqa: BLE001
        return None


def field_of_view_m(image):
    """Field of view (m) of an AdornedImage: pixel size x the frame's own width (not the size that was asked for)."""
    return float(image.metadata.binary_result.pixel_size.x) * int(image.data.shape[1])


# ------------------------------------------------------------------ beam-tilt pivot points
def pivot_parameters(m, configured=None):
    """{"x": (prm_x, prm_y), "y": (prm_x, prm_y)} of OpticsAlignmentParameter for the beam-tilt pivot points, or
    (None, reason). configured: {"x": [[element, parameter], [element, parameter]], "y": [...]} from the settings;
    otherwise the names come from get_available_parameters(): an element whose name contains "pivot" and ends in the
    axis letter, with parameters named X and Y. A name the server does not list is never used."""
    from autoscript_tem_microscope_client.structures import OpticsAlignmentParameter as P
    try:
        listed = [(p.element, p.parameter) for p in m.optics.alignments.get_available_parameters()]
    except Exception as ex:                          # noqa: BLE001
        if is_license_error(ex):
            return None, "the server's alignment parameters need a licence this instrument does not have (%s)" % (
                str(ex).strip().splitlines()[-1])
        return None, "the server lists no alignment parameters (%s)" % ex
    if isinstance(configured, dict) and configured.get("x") and configured.get("y"):
        out = {}
        for axis in ("x", "y"):
            pair = [tuple(e) for e in configured[axis]]
            missing = [e for e in pair if e not in listed]
            if missing:
                return None, "configured pivot parameters %s are not listed by the server" % missing
            out[axis] = (P(*pair[0]), P(*pair[1]))
        return out, "from the settings"
    out = {}
    for axis in ("x", "y"):
        elements = sorted({e for e, _ in listed if re.search("pivot", e, re.I) and e.lower().endswith(axis)})
        found = None
        for e in elements:
            params = {p.lower(): p for el, p in listed if el == e}
            if "x" in params and "y" in params:
                found = (P(e, params["x"]), P(e, params["y"]))
                break
        if not found:
            pivots = sorted({e for e, _ in listed if re.search("pivot", e, re.I)})
            return None, ("no beam-tilt pivot point for %s among the %d alignment parameters (pivot-like elements: %s); "
                          "set auto_align.pivot_parameters from notebook 03 R06" % (axis, len(listed), pivots or "none"))
        out[axis] = found
    return out, "from get_available_parameters()"


# ------------------------------------------------------------------ beam size
class BeamSize:
    """Sets the beam diameter (metres) on the specimen.

    mode "diameter": optics.beam_diameter (three-condenser columns). mode "intensity": the C2 lens. On a two-condenser
    column the beam radius follows r^2 = r0^2 + k^2 (I - I0)^2 around the crossover I0 (geometric optics); r is measured
    on the beam camera at a few intensities and the three constants are fitted. The side of the crossover the column
    was on when the calibration started is kept. mode "auto" picks "diameter" if the server accepts it."""

    # intensity offsets tried while calibrating, nearest first. CHECK on the Talos: the twin's intensity runs 0 … 1.
    STEPS = (0.0, 0.02, -0.02, 0.05, -0.05, 0.1, -0.1, 0.15, -0.15, 0.2, -0.2, 0.3, -0.3, 0.4, -0.4, 0.5, -0.5)
    FINE = (0.005, -0.005, 0.01, -0.01, 0.02, -0.02, 0.003, -0.003, 0.04, -0.04)

    def __init__(self, aligner, mode="auto"):
        self.al = aligner
        self.mode = mode
        self.cal = None                              # {"i0", "k", "r0", "side"}: r in metres

    @property
    def m(self):
        return self.al.m

    def resolve(self):
        if self.mode == "auto":
            self.mode = "diameter" if has_beam_diameter(self.m) else "intensity"
            self.al.log("  beam size: %s" % ("optics.beam_diameter" if self.mode == "diameter"
                                             else "optics.intensity, calibrated on %s (two-condenser column)" % self.al.beam_camera))
        return self.mode

    def set_m(self, diameter):
        if self.resolve() == "diameter":
            self.m.optics.beam_diameter = float(diameter)
            return
        if self.cal is None:
            self.calibrate()
        c = self.cal
        # r0 (the smallest measured beam) is mostly the camera's resolution at the calibration magnification, so the
        # asymptote r = k |I - I0| is used: a beam of a few µm for Thon rings stays parallel instead of being focused
        dz = (diameter / 2) / c["k"]
        self.m.optics.intensity = float(c["i0"] + c["side"] * dz)

    def _radius_m(self):
        """Beam radius in metres, or None if there is no beam or it fills the field. A beam that touches the field
        edge is brought back to the centre with beam shift first (the caller restores beam shift)."""
        al, defl = self.al, self.m.optics.deflectors
        for _ in range(3):
            b = al.beam("spot") or al.beam("spread")
            if b is None or b["r"] > 0.85:
                return None
            if float(np.max(np.abs(b["c"]))) + b["r"] < 0.95:
                return b["r"] * al.fov_m / 2
            bs = defl.beam_shift
            defl.beam_shift = type(bs)(bs.x - b["c"][0] * al.fov_m / 2, bs.y - b["c"][1] * al.fov_m / 2)
        return None

    def calibrate(self):
        """Fit r^2 = a I^2 + b I + c to the beam measured at the intensities in STEPS. Intensity, beam shift and
        magnification are as before afterwards."""
        al, m = self.al, self.m
        saved_mag, saved_fov = None, al.fov_m
        saved_mag = m.optics.magnification.value          # calibrate at the lowest non-LM magnification: widest field
        al.goto_mag(1e3)
        i_start = float(m.optics.intensity)
        bs_start = m.optics.deflectors.beam_shift
        pts = []

        def sample(i):
            try:
                m.optics.intensity = i
            except Exception:                        # noqa: BLE001 - outside the server's range
                return
            r = self._radius_m()
            if r is not None:
                pts.append((float(m.optics.intensity), r))
        try:
            for d in self.STEPS:                     # coarse: find where the beam fits in the field
                sample(i_start + d)
                if pts:
                    break
            for d in self.FINE:                      # fine: around the smallest beam found so far
                if len(pts) >= 7:
                    break
                sample(min(pts, key=lambda p: p[1])[0] + d if pts else i_start + d)
        finally:
            m.optics.intensity = i_start
            m.optics.deflectors.beam_shift = bs_start
            m.optics.magnification.value = saved_mag
            al.fov_m = saved_fov
        if len(pts) < 3:
            raise RuntimeError("beam size: the beam was measurable at only %d intensities; centre the beam on %s "
                               "(beam shift) and try again" % (len(pts), al.beam_camera))
        i = np.array([p[0] for p in pts]); r2 = np.array([p[1] for p in pts]) ** 2
        a, b, c = np.polyfit(i, r2, 2)
        if a <= 0:
            raise RuntimeError("beam size: no crossover found in the intensity response (points %s)" % pts)
        i0 = -b / (2 * a)
        self.cal = {"i0": float(i0), "k": float(math.sqrt(a)), "r0": float(math.sqrt(max(c - b * b / (4 * a), 0.0))),
                    "side": 1.0 if i_start >= i0 else -1.0, "points": len(pts)}
        al.log("  beam size calibrated from %d points: crossover at intensity %.4f, %.3g m radius per unit, working %s it"
               % (len(pts), i0, self.cal["k"], "above" if self.cal["side"] > 0 else "below"))


# ------------------------------------------------------------------ undocumented auto functions
def run_auto_function(call, fallback, name):
    """Run an AutoScript auto function; if the server refuses it, run fallback() (an AutoAligner step) instead.
    Returns (result, how) where how is "autoscript" or "fallback: <reason>"."""
    try:
        return call(), "autoscript"
    except Exception as ex:                          # noqa: BLE001 - missing / unsupported on this server
        log.warning("%s refused by the server (%s); running the AutoAligner step instead", name, ex)
        return fallback(), "fallback: %s" % ex
