"""
Function registry of the TEM Workbench.

Every microscope function is a plain Python function in a plugin file, registered with @function:

    from tem_twin3.workbench import function, Param

    @function("Illumination", "Set spot size", spot=Param(3, 1, 9, help="C1 excitation index"))
    def set_spot(ctx, spot=3):
        ctx.m.optics.spot_size_index = spot
        return {"spot size": ctx.m.optics.spot_size_index}

The workbench builds the parameter form from the signature (defaults and Param hints), runs the function with a
Context (ctx.m is the AutoScript TemMicroscopeClient), and shows its source so it can be read and edited.

Plugin files are loaded from the built-in folder (tem_twin3/workbench/plugins), from <repo>/plugins and from the
folders in $TEM_TWIN_PLUGINS (separated by os.pathsep). Files starting with "_" are skipped. All files are
re-executed on every reload, so edits apply without restarting.
"""

import importlib
import importlib.util
import inspect
import os
import sys
import threading
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
BUILTIN_DIR = HERE / "plugins"
PACKAGE_DIR = HERE.parent
REPO_DIR = PACKAGE_DIR.parent

# desktop applications (python -m tem_twin3.app --mode tem|stem): categories / functions that belong to the other mode
MODE_HIDE = {"tem": {"categories": {"STEM"}},
             "stem": {"categories": {"Imaging", "Diffraction", "Detectors", "Analysis", "Machine learning", "Auto functions", "Segmentation"}}}
CATEGORY_ORDER = ["Column", "Illumination", "Apertures", "Imaging", "Diffraction", "Stage", "Detectors", "Camera", "STEM",
                  "Auto functions", "Alignments", "Sample", "Analysis", "Machine learning", "Segmentation"]


class Param:
    """Hint for one parameter of a workbench function (all fields optional).

    default  value shown in the form (otherwise the signature default)
    min, max, step   numeric limits and increment
    unit     shown next to the field
    choices  list of allowed values (a drop-down), or a callable(ctx) returning such a list
    help     tooltip / description
    label    field label (default: the parameter name)
    kind     "float", "int", "bool", "str", "text" (multi-line), "choice"; inferred when omitted
    """

    def __init__(self, default=inspect.Parameter.empty, min=None, max=None, step=None, unit="", choices=None, help="",
                 label=None, kind=None):
        self.default, self.min, self.max, self.step = default, min, max, step
        self.unit, self.choices, self.help, self.label, self.kind = unit, choices, help, label, kind


class FunctionInfo:
    def __init__(self, fn, category, name, params, doc, twin_only, file, source_obj, fid, danger, mcp=False):
        self.fn, self.category, self.name, self.params, self.doc = fn, category, name, params, doc
        self.twin_only, self.file, self.source_obj, self.id, self.danger = twin_only, file, source_obj, fid, danger
        self.mcp = mcp                               # offered as an MCP tool by the code itself (mcp_tools.py)

    def describe(self, ctx=None):
        try:
            lines, start = inspect.getsourcelines(self.source_obj)
            src_file = inspect.getsourcefile(self.source_obj)
            span = [start, start + len(lines) - 1]
        except Exception:
            src_file, span = self.file, [1, 1]
        params = []
        for p in self.params:
            q = dict(p)
            if callable(q.get("choices")):
                try:
                    q["choices"] = list(q["choices"](ctx)) if ctx is not None else []
                except Exception:
                    q["choices"] = []
            params.append(q)
        return {"id": self.id, "category": self.category, "name": self.name, "doc": self.doc, "params": params,
                "twin_only": self.twin_only, "danger": self.danger, "file": str(src_file), "span": span,
                "origin": origin_of(src_file), "mcp": self.mcp}


def origin_of(path):
    p = Path(path).resolve()
    if BUILTIN_DIR in p.parents:
        return "built-in"
    if p.parent == PACKAGE_DIR:
        return "core"
    return "user"


def _kind(value, hint):
    if hint is not None and hint.kind:
        return hint.kind
    if hint is not None and hint.choices is not None:
        return "choice"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    return "str"


def _params_of(fn, hints):
    out = []
    sig = inspect.signature(fn)
    for i, (name, p) in enumerate(sig.parameters.items()):
        if i == 0 or p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD):
            continue                                       # first argument is the context
        h = hints.get(name)
        default = p.default if (h is None or h.default is inspect.Parameter.empty) else h.default
        if default is inspect.Parameter.empty:
            default = None
        out.append({"name": name, "kind": _kind(default, h), "default": default,
                    "min": h.min if h else None, "max": h.max if h else None, "step": h.step if h else None,
                    "unit": h.unit if h else "", "choices": h.choices if h else None, "help": h.help if h else "",
                    "label": (h.label if h and h.label else name.replace("_", " "))})
    return out


_loading = threading.local()


def function(category, title=None, /, *, doc=None, twin_only=False, source=None, id=None, danger=False, mcp=False, **hints):
    """Register a workbench function. Keyword arguments other than the options are Param hints by parameter name.

    category   group in the function tree (e.g. "Illumination", "Machine learning")
    title      name shown in the tree (default: the function name)
    doc        description (default: the docstring)
    twin_only  uses twin-only calls (sample, ground truth); hidden as unavailable on a real microscope
    danger     ask for confirmation before running (e.g. HT off)
    mcp        offer it as an MCP tool (wb_<id>); the Workbench's "Expose to MCP" does the same without code
    source     object whose source the code view shows (default: the function itself)
    id         explicit id (default: <file stem>.<function name>)
    """
    def deco(fn):
        file = getattr(_loading, "file", None) or inspect.getsourcefile(fn)
        fid = id or "%s.%s" % (Path(file).stem, fn.__name__)
        info = FunctionInfo(fn, category, title or fn.__name__.replace("_", " ").capitalize(), _params_of(fn, hints),
                            inspect.cleandoc(doc or fn.__doc__ or ""), twin_only, file, source or fn, fid, danger, mcp)
        bucket = getattr(_loading, "bucket", None)
        if bucket is not None:
            bucket.append(info)
        return fn
    return deco


def plugin_dirs():
    dirs = [BUILTIN_DIR, REPO_DIR / "plugins"]
    for d in os.environ.get("TEM_TWIN_PLUGINS", "").split(os.pathsep):
        if d.strip():
            dirs.append(Path(d).expanduser())
    out = []
    for d in dirs:
        d = d.resolve()
        if d.is_dir() and d not in out:
            out.append(d)
    return out


def user_dir():
    """Folder for new functions: $TEM_TWIN_PLUGINS (first entry) or <repo>/plugins."""
    env = [d for d in os.environ.get("TEM_TWIN_PLUGINS", "").split(os.pathsep) if d.strip()]
    d = Path(env[0]).expanduser() if env else REPO_DIR / "plugins"
    d.mkdir(parents=True, exist_ok=True)
    return d.resolve()


class Registry:
    def __init__(self):
        self.functions = {}
        self.errors = []
        self.files = []
        self._mtimes = {}
        self.lock = threading.RLock()

    def _reload_core(self):
        """Re-import core modules edited in the workbench (alignment steps, auto functions)."""
        for modname in ("tem_twin3.autofunctions", "tem_twin3.camera", "tem_twin3.autoalign"):
            mod = sys.modules.get(modname)
            if mod is None:
                continue
            try:
                mt = os.path.getmtime(mod.__file__)
            except OSError:
                continue
            if modname in self._mtimes and self._mtimes[modname] != mt:
                try:
                    importlib.reload(mod)
                except Exception as ex:
                    self.errors.append({"file": mod.__file__, "error": "reload failed: %s" % ex})
            self._mtimes[modname] = mt

    def load(self):
        with self.lock:
            self.errors = []
            self._reload_core()
            funcs, files = {}, []
            for d in plugin_dirs():
                for f in sorted(d.glob("*.py")):
                    if f.name.startswith("_"):
                        continue
                    files.append(str(f))
                    bucket = []
                    _loading.bucket, _loading.file = bucket, str(f)
                    try:
                        spec = importlib.util.spec_from_file_location("tem_twin_plugin_%s_%x" % (f.stem, abs(hash(str(f)))), f)
                        mod = importlib.util.module_from_spec(spec)
                        sys.modules[spec.name] = mod
                        spec.loader.exec_module(mod)
                    except Exception:
                        self.errors.append({"file": str(f), "error": traceback.format_exc(limit=-3)})
                    finally:
                        _loading.bucket = _loading.file = None
                    for info in bucket:
                        funcs[info.id] = info        # a later file with the same id replaces an earlier one
            self.functions, self.files = funcs, files
            return self

    def tree(self, ctx=None):
        cats = {}
        hide = MODE_HIDE.get(os.environ.get("TEM_TWIN_MODE", ""), {})
        try:                                         # and what the instrument profile does not offer
            from .. import instrument
            ih = instrument.workbench_hidden()
        except Exception:
            ih = {"categories": set(), "ids": set()}
        for f in self.functions.values():
            if f.category in hide.get("categories", ()) or f.id in hide.get("ids", ()) \
                    or f.category in ih["categories"] or f.id in ih["ids"]:
                continue
            cats.setdefault(f.category, []).append(f.describe(ctx))
        order = sorted(cats, key=lambda c: (CATEGORY_ORDER.index(c) if c in CATEGORY_ORDER else 99, c))
        return [{"category": c, "functions": cats[c]} for c in order]

    def editable(self, path):
        """Files the code view may overwrite: plugin files and the core alignment modules."""
        p = Path(path).resolve()
        if str(p) in self.files:
            return True
        if p.suffix == ".py" and any(d == p.parent for d in plugin_dirs()):
            return True
        return p.parent == PACKAGE_DIR and p.name in ("autoalign.py", "user_alignments.py", "autofunctions.py")


TEMPLATES = {
    "function": '''"""
{title}
"""
import numpy as np

from tem_twin3.workbench import function, Param


@function("{category}", "{title}",
          exposure=Param(0.2, 0.001, 10, unit="s", help="camera exposure time"))
def {slug}(ctx, exposure=0.2):
    """Describe what this function does. Use ctx.m (AutoScript TemMicroscopeClient) to control the microscope."""
    img, px = ctx.acquire(exposure=exposure)          # camera frame (numpy array) and pixel size (m)
    ctx.image(img, "camera frame")
    ctx.log("mean counts:", float(img.mean()))
    return {{"mean counts": float(img.mean()), "pixel size (nm)": px * 1e9}}
''',
    "ml": '''"""
{title}: machine-learning plugin template.

Replace the model below with your own (scikit-learn, PyTorch, ...). Heavy imports go inside the function so the
workbench starts even when the package is not installed.
"""
import numpy as np

from tem_twin3.workbench import function, Param


@function("Machine learning", "{title}",
          model_path=Param("", help="path to a trained model file (optional)"),
          exposure=Param(0.5, 0.01, 10, unit="s"))
def {slug}(ctx, model_path="", exposure=0.5):
    """Acquire an image and run a model on it."""
    img, px = ctx.acquire(exposure=exposure)
    x = (img - img.mean()) / (img.std() + 1e-9)       # normalise
    # --- your model here, e.g.:
    # import torch; net = torch.jit.load(model_path); y = net(torch.from_numpy(x)[None, None].float())[0, 0].numpy()
    y = x                                             # placeholder: identity
    ctx.image(img, "input")
    ctx.image(y, "model output")
    return {{"pixels": int(img.size)}}
''',
    "sample": '''"""
{title}: a specimen for the twin (twin only).
"""
from tem_twin3.workbench import function, Param


@function("Sample", "{title}", twin_only=True,
          size_nm=Param(5.0, 1, 50, unit="nm", help="mean particle diameter"))
def {slug}(ctx, size_nm=5.0):
    """Load nanoparticles of your material on amorphous carbon."""
    spec = {{
        "name": "My particles on carbon",
        "film": {{"type": "amorphous", "name": "amorphous carbon", "thickness_nm": 15}},
        "particles": {{"name": "My material", "V0": 20, "absorb_per_nm": 0.03,
                       "d_min_nm": size_nm * 0.6, "d_max_nm": size_nm * 1.4, "coverage": 0.5,
                       "rings": [{{"d": 0.25, "I": 1.0}}, {{"d": 0.21, "I": 0.5}}]}},   # d-spacings (nm), intensities
    }}
    return ctx.twin_sample(spec)
''',
}


def new_plugin(title, category, kind="function"):
    import re
    slug = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_") or "my_function"
    if slug[0].isdigit():
        slug = "f_" + slug
    d = user_dir()
    path = d / (slug + ".py")
    i = 2
    while path.exists():
        path = d / ("%s_%d.py" % (slug, i))
        i += 1
    path.write_text(TEMPLATES.get(kind, TEMPLATES["function"]).format(title=title, category=category, slug=slug))
    return path, "%s.%s" % (path.stem, slug)
