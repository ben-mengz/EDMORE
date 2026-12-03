"""
Materials of multiscale specimens: crystals from CIF files and amorphous materials from a composition and a density.

    m = material("Au")                         # built-in CIF (tem_twin3/multiscale/cif), or a path, or a COD id
    m = material("MgO.cif")                    # file in ./structures, ./ or examples/cif
    m = material({"amorphous": "C"})           # amorphous carbon from the built-in table
    m = material({"amorphous": {"Si": 3, "N": 4}, "density": 3.0, "name": "a-Si3N4"})
    m.V0, m.n_per_nm3, m.mu_per_nm(200, 10.0)  # mean inner potential (V), atoms per nm³, mass-thickness absorption

Physics:
- mean inner potential V0 = 47.878 V·Å² · Σ n_e f_e(0) (independent atoms, n_e in Å⁻³), which for crystals equals
  the structure-factor value of crystal.Structure.mean_inner_potential();
- elastic scattering cross-section per atom σ_el ≈ 3.06·10⁻⁶ nm² · Z^1.5 at 200 kV (screened Rutherford; gives the
  mean free paths of ~220 nm for amorphous carbon and ~8 nm for gold), scaled with 1/β²;
- the fraction of it scattered outside an objective aperture of semi-angle θ is θ0² / (θ0² + θ²) with the screening
  angle θ0 = λ / (2π a_TF), a_TF = 0.885 a_0 Z^(-1/3);  the mass-thickness contrast is then exp(-μ t) with
  μ = Σ_e n_e σ_e θ0e² / (θ0e² + θ²).  Without objective aperture θ is the effective cut-off of the lens bore.
"""

import math
import os
import re
from pathlib import Path

import numpy as np

from .. import crystal as cr

CIF_DIR = Path(__file__).resolve().parent / "cif"
SEARCH_DIRS = [CIF_DIR, Path("structures"), Path("."), Path(__file__).resolve().parents[2] / "examples" / "cif",
               Path.home() / "tem_twin_data" / "cif"]

ALIASES = {
    "gold": "Au", "au": "Au", "silver": "Ag", "ag": "Ag", "platinum": "Pt", "pt": "Pt", "copper": "Cu", "cu": "Cu",
    "fe": "Fe_bcc", "iron": "Fe_bcc", "ferrite": "Fe_bcc", "alpha-fe": "Fe_bcc", "steel": "Fe_bcc",
    "mgo": "MgO", "periclase": "MgO", "feo": "FeO", "wustite": "FeO", "wuestite": "FeO",
    "fe2o3": "Fe2O3_hematite", "hematite": "Fe2O3_hematite", "fe3o4": "Fe3O4", "magnetite": "Fe3O4",
    "maghemite": "Fe3O4", "gamma-fe2o3": "Fe3O4", "zro2": "ZrO2_cubic", "zirconia": "ZrO2_cubic",
    "al2o3": "Al2O3", "alumina": "Al2O3", "corundum": "Al2O3", "sapphire": "Al2O3",
    "si3n4": "Si3N4_beta", "beta-si3n4": "Si3N4_beta", "silicon nitride": "Si3N4_beta",
    "bn": "hBN", "hbn": "hBN", "h-bn": "hBN", "boron nitride": "hBN", "c": "graphite", "graphite": "graphite",
    "zno": "ZnO", "tio2": "TiO2_rutile", "rutile": "TiO2_rutile", "srtio3": "SrTiO3", "sto": "SrTiO3",
    "gan": "GaN", "si": "Si", "silicon": "Si", "hea": "CrMnFeCoNi", "cantor": "CrMnFeCoNi",
    "crmnfeconi": "CrMnFeCoNi", "mos2": "MoS2",
}

# amorphous materials: composition (atoms), density (g/cm³), minimum interatomic distance factor
AMORPHOUS = {
    "C": ({"C": 1}, 2.0, "amorphous carbon"),
    "Si": ({"Si": 1}, 2.28, "amorphous silicon"),
    "Ge": ({"Ge": 1}, 5.3, "amorphous germanium"),
    "SiO2": ({"Si": 1, "O": 2}, 2.2, "silica glass"),
    "Si3N4": ({"Si": 3, "N": 4}, 3.0, "amorphous silicon nitride"),
    "SiN": ({"Si": 3, "N": 4}, 3.0, "amorphous silicon nitride"),
    "Al2O3": ({"Al": 2, "O": 3}, 3.05, "amorphous alumina"),
    "CuZr": ({"Cu": 50, "Zr": 50}, 7.3, "Cu50Zr50 metallic glass"),
    "Cu50Zr50": ({"Cu": 50, "Zr": 50}, 7.3, "Cu50Zr50 metallic glass"),
    "Pd40Ni40P20": ({"Pd": 40, "Ni": 40, "P": 20}, 9.4, "Pd40Ni40P20 metallic glass"),
    "Fe80B20": ({"Fe": 80, "B": 20}, 7.4, "Fe80B20 metallic glass"),
    "Vitreloy1": ({"Zr": 41, "Ti": 14, "Cu": 12, "Ni": 10, "Be": 23}, 6.1, "Vitreloy 1 metallic glass"),
    "epoxy": ({"C": 18, "H": 21, "O": 3}, 1.2, "epoxy glue"),
    "ice": ({"H": 2, "O": 1}, 0.93, "vitreous ice"),
    "H2O": ({"H": 2, "O": 1}, 0.93, "vitreous ice"),
}

# covalent / metallic radii (Å) used for the minimum distances of amorphous models
RADIUS = {"H": 0.32, "B": 0.84, "C": 0.73, "N": 0.71, "O": 0.66, "Be": 0.96, "Al": 1.21, "Si": 1.11, "P": 1.07,
          "Ti": 1.47, "Fe": 1.26, "Ni": 1.24, "Cu": 1.28, "Zr": 1.60, "Pd": 1.37, "Ge": 1.20, "Mg": 1.41, "Zn": 1.22,
          "Ga": 1.22, "Cr": 1.28, "Mn": 1.27, "Co": 1.25, "Ag": 1.44, "Au": 1.44, "Pt": 1.39, "Sr": 1.95,
          "Mo": 1.39, "S": 1.05}

A0_NM = 0.0529177
_MASS = dict(cr._MASS, H=1.008, C=12.011, N=14.007, O=15.999)


def beta2(kv):
    g = 1 + kv / 511.0
    return 1 - 1 / (g * g)


def wavelength_nm(kv):
    return cr.wavelength_A(kv) / 10


def element_scattering(el, kv):
    """(σ_el in nm², screening angle θ0 in mrad) of one atom."""
    Z = cr.ZNUM[el]
    sig = 3.06e-6 * Z ** 1.5 * beta2(200) / beta2(kv)
    a = 0.885 * A0_NM * Z ** (-1 / 3)
    th0 = wavelength_nm(kv) / (2 * math.pi * a) * 1e3
    return sig, th0


class Material:
    """A crystal (structure from a CIF) or an amorphous material."""

    def __init__(self, name, structure=None, composition=None, density=None, source=""):
        self.name = name
        self.structure = structure
        self.source = source
        if structure is not None:
            self.kind = "crystal"
            self.n_per_nm3 = {e: float(v) for e, v in structure.atoms_per_nm3().items()}
            self.density = float(structure.density())
            self._sites()
        else:
            self.kind = "amorphous"
            tot = float(sum(composition.values()))
            frac = {e: v / tot for e, v in composition.items()}
            mass = sum(frac[e] * _MASS.get(e, 2.0 * cr.ZNUM[e]) for e in frac)      # g/mol per atom
            n_tot = density / (mass * 1.66054e-24) * 1e-21                          # atoms per nm³
            self.n_per_nm3 = {e: frac[e] * n_tot for e in frac}
            self.density = float(density)
        self.n_total = float(sum(self.n_per_nm3.values()))
        self.V0 = float(cr.K_V * sum(n * 1e-3 * float(cr.fe(e, 0.0)) for e, n in self.n_per_nm3.items()))
        if structure is not None:
            self.V0 = float(structure.mean_inner_potential())
        zs = {e: cr.ZNUM[e] for e in self.n_per_nm3}
        self.Z_mean = sum(self.n_per_nm3[e] * zs[e] for e in zs) / self.n_total
        self.Z_eff = sum(self.n_per_nm3[e] * zs[e] ** 2 for e in zs) / max(1e-9, sum(self.n_per_nm3[e] * zs[e] for e in zs))
        # HAADF-like incoherent scattering strength per nm (∝ Σ n Z^1.7)
        self.haadf_per_nm = sum(self.n_per_nm3[e] * zs[e] ** 1.7 for e in zs)

    # ---------------------------------------------------------------- crystal sites with mixed occupancy
    def _sites(self):
        """Group the CIF atoms by position: sites [(frac xyz, [(element, occupancy)], B)]; vacancies = 1 - Σ occ."""
        st = self.structure
        sites = []
        for e, p, o, B in zip(st.el, st.frac, st.occ, st.Bdw):
            for s in sites:
                if np.max(np.abs(((s[0] - p) + 0.5) % 1.0 - 0.5)) < 2e-3:
                    s[1].append((e, float(o)))
                    break
            else:
                sites.append([np.array(p, float), [(e, float(o))], float(B)])
        self.sites = sites
        self.site_frac = np.array([s[0] for s in sites])
        self.site_B = np.array([s[2] for s in sites])
        self.disordered = any(len(s[1]) > 1 or sum(o for _, o in s[1]) < 0.999 for s in sites)

    def species_for(self, site_index, u):
        """Element (or None for a vacancy) of crystal site(s) given uniform random numbers u (vectorised)."""
        site_index = np.asarray(site_index)
        u = np.asarray(u)
        out = np.empty(site_index.shape, dtype=object)
        for k, (_, sp, _) in enumerate(self.sites):
            m = site_index == k
            if not m.any():
                continue
            if len(sp) == 1 and sp[0][1] >= 0.999:
                out[m] = sp[0][0]
                continue
            edges = np.cumsum([o for _, o in sp])
            uu = u[m]
            res = np.full(uu.shape, None, dtype=object)
            for (e, _), hi in zip(sp[::-1], edges[::-1]):
                res[uu < hi] = e
            out[m] = res
        return out

    # ---------------------------------------------------------------- scattering
    def mu_per_nm(self, kv, theta_mrad):
        """Mass-thickness absorption coefficient (1/nm) for scattering outside the semi-angle θ (mrad)."""
        mu = 0.0
        for e, n in self.n_per_nm3.items():
            sig, th0 = element_scattering(e, kv)
            mu += n * sig * th0 * th0 / (th0 * th0 + theta_mrad * theta_mrad)
        return mu

    def scatter_params(self, kv):
        """(Σ n σ_el in 1/nm, Σ n σ_el θ0² in mrad²/nm): total elastic scattering power and its θ0²-weighted sum
        (the screening angle of the mixture is the ratio)."""
        key = round(float(kv), 3)
        c = self.__dict__.setdefault("_sp", {})
        if key not in c:
            a = b = 0.0
            for e, n in self.n_per_nm3.items():
                sig, th0 = element_scattering(e, kv)
                a += n * sig
                b += n * sig * th0 * th0
            c[key] = (a, b)
        return c[key]

    def elastic_mfp_nm(self, kv):
        return 1.0 / sum(n * element_scattering(e, kv)[0] for e, n in self.n_per_nm3.items())

    def phase_per_nm(self, kv):
        """Mean phase shift per nm of thickness, σ V0 (rad/nm)."""
        return cr.sigma_per_VA(kv) * 10 * self.V0

    def nn_distance_A(self):
        if self.structure is not None:
            st = self.structure
            P = self.site_frac @ st.A
            n = np.array(np.meshgrid(*[range(-1, 2)] * 3)).reshape(3, -1).T @ st.A
            d = np.linalg.norm(P[:, None, None] - P[None, :, None] - n[None, None], axis=-1)
            d[d < 1e-3] = 99
            return float(d.min())
        els = list(self.n_per_nm3)
        return float(min(RADIUS.get(a, 1.3) + RADIUS.get(b, 1.3) for a in els for b in els))

    def summary(self):
        d = {"name": self.name, "kind": self.kind, "density_g_cm3": round(self.density, 3), "V0_V": round(self.V0, 2),
             "atoms_per_nm3": round(self.n_total, 2), "Z_mean": round(self.Z_mean, 2),
             "elastic_mfp_200kV_nm": round(self.elastic_mfp_nm(200), 1),
             "composition": {e: round(n / self.n_total, 4) for e, n in self.n_per_nm3.items()}}
        if self.structure is not None:
            s = self.structure.summary()
            formula = s["formula"]
            if self.disordered:
                comp = self.structure.composition()
                tot = sum(comp.values())
                formula = "".join("%s%.3g" % (e, v / tot) for e, v in comp.items())
            d.update(formula=formula, spacegroup=s["spacegroup"], cell=s["cell"], source=self.source)
        return d

    def __repr__(self):
        return "Material(%s, %s)" % (self.name, self.kind)


_CACHE = {}


def find_cif(name):
    """Path of a CIF given a name, alias, file name or path."""
    p = Path(str(name)).expanduser()
    if p.suffix.lower() == ".cif" and p.exists():
        return p
    key = ALIASES.get(str(name).strip().lower(), str(name).strip())
    for d in SEARCH_DIRS:
        for cand in (d / (key + ".cif"), d / str(name), d / (str(name) + ".cif")):
            try:
                if cand.exists() and cand.is_file():
                    return cand
            except OSError:
                continue
    # case-insensitive match
    for d in SEARCH_DIRS:
        try:
            for f in d.glob("*.cif"):
                if f.stem.lower() in (key.lower(), str(name).lower()):
                    return f
        except OSError:
            continue
    return None


def material(spec):
    """Material from a name / CIF path / dict (see module docstring). Cached."""
    if isinstance(spec, Material):
        return spec
    key = repr(sorted(spec.items())) if isinstance(spec, dict) else str(spec)
    if key in _CACHE:
        return _CACHE[key]
    if isinstance(spec, dict):
        if "amorphous" in spec:
            a = spec["amorphous"]
            if isinstance(a, str):
                if a not in AMORPHOUS:
                    raise ValueError("unknown amorphous material %r; known: %s (or give a composition dict)" % (a, ", ".join(AMORPHOUS)))
                comp, rho, nm = AMORPHOUS[a]
                rho = spec.get("density", rho)
                m = Material(spec.get("name", nm), composition=comp, density=rho, source="amorphous table")
            else:
                if "density" not in spec:
                    raise ValueError("an amorphous composition needs a density (g/cm³)")
                m = Material(spec.get("name", "amorphous " + "".join("%s%g" % kv for kv in a.items())), composition=a,
                             density=spec["density"], source="composition")
        elif "cif" in spec or "text" in spec:
            text = spec.get("text") or Path(find_cif(spec["cif"]) or spec["cif"]).read_text(encoding="utf-8", errors="replace")
            st = cr.Structure.from_cif(text, name=spec.get("name"))
            m = Material(spec.get("name") or st.name or "crystal", structure=st, source=str(spec.get("cif", "text")))
        elif "cod" in spec:
            path = fetch_cod(spec["cod"])
            return material({"cif": str(path), "name": spec.get("name")})
        else:
            raise ValueError("material dict needs 'amorphous', 'cif', 'text' or 'cod'")
    else:
        s = str(spec)
        if re.fullmatch(r"\d{7}", s):
            return material({"cod": s})
        path = find_cif(s)
        if path is None:
            if s in AMORPHOUS or s.lower().startswith("a-"):
                return material({"amorphous": s[2:] if s.lower().startswith("a-") else s})
            raise ValueError("no CIF found for %r (searched %s); give a path, put the CIF into ./structures, or use a "
                             "7-digit COD id" % (s, ", ".join(str(d) for d in SEARCH_DIRS)))
        st = cr.Structure.from_cif(path.read_text(encoding="utf-8", errors="replace"), name=path.stem)
        m = Material(path.stem, structure=st, source=str(path))
    _CACHE[key] = m
    return m


def fetch_cod(cod_id, folder=None, timeout=60):
    """Download a CIF from the Crystallography Open Database (needs internet) into ~/tem_twin_data/cif."""
    import urllib.request
    folder = Path(folder or Path.home() / "tem_twin_data" / "cif")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / ("%s.cif" % cod_id)
    if not path.exists():
        req = urllib.request.Request("https://www.crystallography.net/cod/%s.cif" % cod_id,
                                     headers={"User-Agent": "tem_twin3.multiscale"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            path.write_bytes(r.read())
    return path


def search_cod(text, max_entries=20, timeout=60):
    """Search COD by free text (e.g. a mineral name such as 'crocidolite' or 'chrysotile'); returns
    [{"id", "formula", "mineral", "sg", "a", "b", "c"}].  Needs internet."""
    import json
    import urllib.parse
    import urllib.request
    q = urllib.parse.urlencode({"text": text, "format": "json"})
    req = urllib.request.Request("https://www.crystallography.net/cod/result?" + q, headers={"User-Agent": "tem_twin3.multiscale"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        rows = json.loads(r.read().decode("utf-8", "replace"))
    out = []
    for e in rows[:max_entries]:
        out.append({"id": e.get("file"), "formula": e.get("formula"), "mineral": e.get("mineral"), "sg": e.get("sg"),
                    "a": e.get("a"), "b": e.get("b"), "c": e.get("c")})
    return out


def builtin_cifs():
    return sorted(p.stem for p in CIF_DIR.glob("*.cif"))
