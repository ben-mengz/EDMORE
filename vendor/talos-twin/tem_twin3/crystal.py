"""
Crystal structures from CIF files, for the twin.

    st = Structure.from_cif(open("SrTiO3.cif").read())
    st.summary()                               # formula, cell, space group, atoms in the cell
    st.zone_reflections([1, 1, 0])             # in-zone reflections: d, angle, complex F, V_g, 2σ|V_g|
    st.powder_rings()                          # Debye rings of a polycrystal
    film_spec(st, [1, 1, 0], thickness_nm=30)  # sample spec for the twin page (live multislice, diffraction, HRTEM)

Physics (Kirkland, "Advanced Computing in Electron Microscopy", ch. 5-7; Peng et al. 1996):
- electron scattering factor of each atom f_e(s) = Σ a_i exp(-b_i s²) (Å, s = sinθ/λ = 1/2d), four Gaussians
  (data/electron_scattering_params.json, see data/NOTICE.md), Debye-Waller factor exp(-B s²) from the CIF
  (B = 8π² U_iso) or 0.5 Å²;
- structure factor F(g) = Σ_j occ_j f_j(s) exp(-B_j s²) exp(2πi g·r_j) (Å);
- Fourier coefficient of the crystal potential V_g = (h² / 2π m0 e) F(g) / Ω = 47.878 F(g)/Ω (V, Ω in Å³); the mean
  inner potential is V_0 = 47.878 F(0)/Ω;
- a ±g pair adds 2|V_g| cos(2π g·r + φ_g) to the potential: a phase of 2σ|V_g| per unit thickness, with the
  relativistic interaction constant σ = 2π m λ e / h².

The CIF reader handles cell parameters, symmetry operators (_symmetry_equiv_pos_as_xyz or
_space_group_symop_operation_xyz), atom sites with occupancies and U_iso / B_iso, and uncertainties in brackets.
CIFs that give only the space-group name are read with ASE or gemmi when one of them is installed.
"""

import itertools
import json
import math
import re
from pathlib import Path

import numpy as np

_DATA = Path(__file__).resolve().parent / "data"
SCAT = {k: np.array(v, float) for k, v in json.loads((_DATA / "electron_scattering_params.json").read_text()).items()}
SYMBOLS = ("H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn Ga Ge As Se Br Kr Rb Sr Y Zr "
           "Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt "
           "Au Hg Tl Pb Bi Po At Rn Fr Ra Ac Th Pa U Np Pu Am Cm Bk Cf").split()
ZNUM = {s: i + 1 for i, s in enumerate(SYMBOLS)}
K_V = 47.878          # h² / (2π m0 e) in V·Å²
B_DEFAULT = 0.5       # Å², Debye-Waller B when the CIF gives none


def wavelength_A(kv):
    V = kv * 1e3
    return 12.2643 / math.sqrt(V * (1 + 0.97848e-6 * V))


def sigma_per_VA(kv):
    """Interaction constant σ (rad / (V·Å)) at the accelerating voltage kv (kV)."""
    m0, e, h, c = 9.1093837e-31, 1.602176634e-19, 6.62607015e-34, 2.99792458e8
    V = kv * 1e3
    m = m0 * (1 + e * V / (m0 * c * c))
    lam = wavelength_A(kv) * 1e-10
    return 2 * math.pi * m * e * lam / (h * h) * 1e-10


def fe(symbol, s):
    """Electron scattering factor (Å) at s = sinθ/λ (Å⁻¹); s may be an array."""
    p = SCAT.get(symbol)
    if p is None:
        raise ValueError("no scattering factor for element %s" % symbol)
    s2 = np.asarray(s, float) ** 2
    return np.sum(p[:, 0] * np.exp(-np.multiply.outer(s2, p[:, 1])), axis=-1)


# ---------------------------------------------------------------------------------------------- CIF reading
def _num(v):
    if v is None:
        return None
    v = str(v).strip().strip("'\"")
    if v in ("?", ".", ""):
        return None
    v = re.sub(r"\(\d+\)", "", v)
    try:
        return float(v)
    except ValueError:
        if "/" in v:
            a, b = v.split("/", 1)
            return float(a) / float(b)
        raise


def _tokens(line):
    out, i, n = [], 0, len(line)
    while i < n:
        c = line[i]
        if c.isspace():
            i += 1
        elif c == "#":
            break
        elif c in "'\"":
            j = i + 1
            while j < n and not (line[j] == c and (j + 1 == n or line[j + 1].isspace())):
                j += 1
            out.append(line[i + 1:j])
            i = j + 1
        else:
            j = i
            while j < n and not line[j].isspace():
                j += 1
            out.append(line[i:j])
            i = j
    return out


def parse_cif(text):
    """First data block of a CIF: {"items": {tag: value}, "loops": [{tag: [values]}], "name": block name}."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    items, loops, name = {}, [], None
    i, n = 0, len(lines)
    started = False
    while i < n:
        raw = lines[i]
        s = raw.strip()
        if s.lower().startswith("data_"):
            if started:
                break                     # only the first data block
            started, name = True, s[5:]
            i += 1
            continue
        if not s or s.startswith("#"):
            i += 1
            continue
        if s.lower() == "loop_":
            tags, vals = [], []
            i += 1
            while i < n and lines[i].strip().startswith("_"):
                tags.append(lines[i].strip().split()[0].lower())
                i += 1
            while i < n:
                t = lines[i].strip()
                if not t or t.startswith("#"):
                    i += 1
                    if not t and vals and len(vals) % max(len(tags), 1) == 0:
                        pass
                    continue
                if t.startswith("_") or t.lower().startswith("loop_") or t.lower().startswith("data_"):
                    break
                if t.startswith(";"):
                    buf = [t[1:]]
                    i += 1
                    while i < n and not lines[i].startswith(";"):
                        buf.append(lines[i])
                        i += 1
                    vals.append("\n".join(buf))
                    i += 1
                    continue
                vals.extend(_tokens(t))
                i += 1
            if tags:
                k = len(tags)
                loops.append({t: vals[j::k] for j, t in enumerate(tags)})
            continue
        if s.startswith("_"):
            parts = _tokens(s)
            tag = parts[0].lower()
            if len(parts) > 1:
                items[tag] = " ".join(parts[1:]) if len(parts) > 2 and tag.endswith("_xyz") else parts[1]
                i += 1
            else:                           # value on the next line(s)
                i += 1
                while i < n and not lines[i].strip():
                    i += 1
                if i < n and lines[i].startswith(";"):
                    buf = [lines[i][1:]]
                    i += 1
                    while i < n and not lines[i].startswith(";"):
                        buf.append(lines[i])
                        i += 1
                    items[tag] = "\n".join(buf).strip()
                    i += 1
                elif i < n:
                    p = _tokens(lines[i].strip())
                    items[tag] = p[0] if p else ""
                    i += 1
            continue
        i += 1
    return {"items": items, "loops": loops, "name": name}


def _symop(expr):
    """'x-y+1/2, -y, z' -> (3x3 rotation, translation)."""
    parts = [p.strip().lower() for p in expr.replace("'", "").split(",")]
    if len(parts) != 3:
        raise ValueError("bad symmetry operator %r" % expr)
    R, t = np.zeros((3, 3)), np.zeros(3)
    for row, p in enumerate(parts):
        if not re.fullmatch(r"[xyz0-9+\-*/. ]+", p):
            raise ValueError("bad symmetry operator %r" % expr)
        f = lambda x, y, z: eval(p, {"__builtins__": {}}, {"x": x, "y": y, "z": z})   # restricted to x, y, z and numbers
        t[row] = f(0.0, 0.0, 0.0)
        R[row] = [f(1.0, 0.0, 0.0) - t[row], f(0.0, 1.0, 0.0) - t[row], f(0.0, 0.0, 1.0) - t[row]]
    return R, t


def _element(sym):
    s = sym.strip()
    s = s[:1].upper() + s[1:]
    m = re.match(r"([A-Z][a-z]?)", s)
    if not m:
        raise ValueError("cannot read an element from %r" % sym)
    e = m.group(1)
    if e not in ZNUM:
        e = e[0]
    if e not in ZNUM:
        raise ValueError("unknown element %r" % sym)
    return e


class Structure:
    def __init__(self, cell, atoms, name="", spacegroup=""):
        """cell: (a, b, c in Å, α, β, γ in degrees); atoms: [(element, frac xyz (3,), occupancy, B Å²)] for the
        whole unit cell (symmetry already applied)."""
        self.cell = tuple(float(v) for v in cell)
        self.atoms = atoms
        self.name = name
        self.spacegroup = spacegroup
        a, b, c, al, be, ga = self.cell
        al, be, ga = (math.radians(v) for v in (al, be, ga))
        ax = np.array([a, 0, 0])
        bx = np.array([b * math.cos(ga), b * math.sin(ga), 0])
        cx = c * math.cos(be)
        cy = c * (math.cos(al) - math.cos(be) * math.cos(ga)) / math.sin(ga)
        cz = math.sqrt(max(c * c - cx * cx - cy * cy, 1e-12))
        self.A = np.array([ax, bx, [cx, cy, cz]])            # rows: lattice vectors (Å)
        self.B = np.linalg.inv(self.A).T                      # rows: reciprocal vectors (1/Å, no 2π)
        self.volume = abs(np.linalg.det(self.A))
        self.frac = np.array([a_[1] for a_ in atoms], float) if atoms else np.zeros((0, 3))
        self.el = [a_[0] for a_ in atoms]
        self.occ = np.array([a_[2] for a_ in atoms], float)
        self.Bdw = np.array([a_[3] for a_ in atoms], float)

    # ---------------------------------------------------------------- construction
    @classmethod
    def from_cif(cls, text, name=None):
        cif = parse_cif(text)
        it = cif["items"]
        try:
            cell = [_num(it["_cell_length_a"]), _num(it["_cell_length_b"]), _num(it["_cell_length_c"]),
                    _num(it.get("_cell_angle_alpha", 90)), _num(it.get("_cell_angle_beta", 90)), _num(it.get("_cell_angle_gamma", 90))]
        except KeyError as ex:
            raise ValueError("the CIF has no cell parameter %s" % ex)
        sg = (it.get("_symmetry_space_group_name_h-m") or it.get("_space_group_name_h-m_alt") or "").strip("'\" ")
        ops = []
        for lp in cif["loops"]:
            for tag in ("_symmetry_equiv_pos_as_xyz", "_space_group_symop_operation_xyz"):
                if tag in lp:
                    ops = [_symop(v) for v in lp[tag]]
        for tag in ("_symmetry_equiv_pos_as_xyz", "_space_group_symop_operation_xyz"):
            if not ops and tag in it:
                ops = [_symop(it[tag])]
        site = next((lp for lp in cif["loops"] if "_atom_site_fract_x" in lp), None)
        if site is None:
            raise ValueError("the CIF has no _atom_site_fract_x loop")
        if not ops:
            st = cls._from_library(text)
            if st is not None:
                return st
            ops = [(np.eye(3), np.zeros(3))]
        nsite = len(site["_atom_site_fract_x"])
        labels = site.get("_atom_site_type_symbol") or site.get("_atom_site_label")
        asym = []
        for k in range(nsite):
            el = _element(labels[k])
            xyz = [_num(site["_atom_site_fract_" + c][k]) for c in "xyz"]
            occ = _num(site["_atom_site_occupancy"][k]) if "_atom_site_occupancy" in site else 1.0
            B = None
            if "_atom_site_b_iso_or_equiv" in site:
                B = _num(site["_atom_site_b_iso_or_equiv"][k])
            elif "_atom_site_u_iso_or_equiv" in site:
                U = _num(site["_atom_site_u_iso_or_equiv"][k])
                B = None if U is None else 8 * math.pi ** 2 * U
            asym.append((el, np.array(xyz, float), 1.0 if occ is None else occ, B_DEFAULT if not B or B <= 0 else B))
        atoms = []
        for el, xyz, occ, B in asym:
            seen = []
            for R, t in ops:
                p = (R @ xyz + t) % 1.0
                p[np.abs(p - 1) < 1e-4] = 0.0
                if any(np.max(np.abs(((p - q) + 0.5) % 1.0 - 0.5)) < 1e-3 for q in seen):
                    continue
                seen.append(p)
                atoms.append((el, p, occ, B))
        return cls(cell, atoms, name=name or cif["name"] or "", spacegroup=sg)

    @classmethod
    def _from_library(cls, text):
        """CIFs without symmetry operators: let ASE or gemmi expand the space group when installed."""
        try:
            import io
            from ase.io import read
            a = read(io.StringIO(text), format="cif")
            cellpar = a.cell.cellpar()
            fr = a.get_scaled_positions() % 1.0
            return cls(cellpar, [(s, p, 1.0, B_DEFAULT) for s, p in zip(a.get_chemical_symbols(), fr)])
        except Exception:
            pass
        try:
            import gemmi
            s = gemmi.make_small_structure_from_block(gemmi.cif.read_string(text).sole_block())
            c = s.cell
            atoms = [(site.element.name, np.array([site.fract.x, site.fract.y, site.fract.z]) % 1.0, site.occ,
                      8 * math.pi ** 2 * site.u_iso if site.u_iso > 0 else B_DEFAULT) for site in s.get_all_unit_cell_sites()]
            return cls((c.a, c.b, c.c, c.alpha, c.beta, c.gamma), atoms)
        except Exception:
            return None

    # ---------------------------------------------------------------- properties
    def composition(self):
        comp = {}
        for e, o in zip(self.el, self.occ):
            comp[e] = comp.get(e, 0.0) + o
        return comp

    def formula(self):
        comp = self.composition()
        vals = list(comp.values())
        g = min(vals) if vals else 1
        # reduce by the largest common divisor of near-integer counts
        best = 1
        for d in range(1, 49):
            if all(abs(v / d - round(v / d)) < 0.02 for v in vals):
                best = d
        parts = []
        for e in comp:                               # in the order of the CIF (e.g. SrTiO3)
            n = comp[e] / best
            parts.append(e + ("" if abs(n - 1) < 0.02 else ("%d" % round(n) if abs(n - round(n)) < 0.02 else "%.2f" % n)))
        return "".join(parts), comp

    def atoms_per_nm3(self):
        return {e: n / (self.volume * 1e-3) for e, n in self.composition().items()}

    def z_eff(self):
        """Rutherford-weighted mean Z (Σ n Z² / Σ n Z), used by the twin's STEM incoherent scattering."""
        a = b = 0.0
        for e, n in self.composition().items():
            z = ZNUM[e]
            a += n * z * z
            b += n * z
        return a / b if b else 6.0

    def structure_factor(self, hkl):
        """Complex structure factor F (Å) of reflection(s) hkl (..., 3)."""
        hkl = np.asarray(hkl, float)
        g = hkl @ self.B
        s = np.linalg.norm(g, axis=-1) / 2
        F = 0j
        for e in set(self.el):
            idx = [i for i, x in enumerate(self.el) if x == e]
            f = fe(e, s)
            ph = np.exp(2j * np.pi * (hkl @ self.frac[idx].T))
            w = self.occ[idx] * np.exp(-np.multiply.outer(s * s, self.Bdw[idx]))
            F = F + f * np.sum(w * ph, axis=-1)
        return F

    def mean_inner_potential(self):
        return float(K_V * np.real(self.structure_factor([0, 0, 0])) / self.volume)

    def V_g(self, hkl):
        return K_V * self.structure_factor(hkl) / self.volume

    def summary(self):
        f, comp = self.formula()
        a, b, c, al, be, ga = self.cell
        return {"name": self.name, "formula": f, "spacegroup": self.spacegroup,
                "cell": {"a_A": round(a, 5), "b_A": round(b, 5), "c_A": round(c, 5), "alpha": al, "beta": be, "gamma": ga},
                "volume_A3": round(self.volume, 3), "atoms_in_cell": len(self.el),
                "composition": {e: round(n, 3) for e, n in comp.items()}, "V0_V": round(self.mean_inner_potential(), 2),
                "density_g_cm3": round(self.density(), 3)}

    def density(self):
        mass = {"H": 1.008, "C": 12.011, "N": 14.007, "O": 15.999}
        tot = 0.0
        for e, n in self.composition().items():
            tot += n * mass.get(e, _MASS.get(e, 2.0 * ZNUM[e]))
        return tot * 1.66054 / self.volume

    # ---------------------------------------------------------------- diffraction
    def _hkl_box(self, d_min):
        gmax = 1 / d_min
        lens = np.linalg.norm(self.A, axis=1)
        r = [int(math.ceil(gmax * L)) + 1 for L in lens]
        return itertools.product(range(-r[0], r[0] + 1), range(-r[1], r[1] + 1), range(-r[2], r[2] + 1))

    def zone_frame(self, zone):
        """Unit vectors (e1, e2, ẑ): ẑ along the zone axis [uvw] (Cartesian), e1 along the projection of the shortest
        in-zone reciprocal vector, e2 = ẑ × e1."""
        z = np.asarray(zone, float) @ self.A
        z /= np.linalg.norm(z)
        best = None
        for hkl in itertools.product(range(-4, 5), repeat=3):
            if hkl == (0, 0, 0) or abs(np.dot(hkl, zone)) > 1e-9:
                continue
            g = np.array(hkl, float) @ self.B
            n = np.linalg.norm(g)
            if best is None or n < best[0] - 1e-9 or (abs(n - best[0]) < 1e-9 and hkl > best[1]):
                best = (n, hkl, g)
        e1 = best[2] - (best[2] @ z) * z
        e1 /= np.linalg.norm(e1)
        e2 = np.cross(z, e1)
        return e1, e2, z

    def zone_basis(self, zone):
        """Two in-zone reflections (hkl) that generate every reflection of the zone [uvw] with integer coefficients."""
        zone = [int(round(v)) for v in zone]
        g = math.gcd(math.gcd(abs(zone[0]), abs(zone[1])), abs(zone[2])) or 1
        zone = [v // g for v in zone]
        target = float(np.linalg.norm(np.array(zone, float) @ self.A)) / self.volume     # area of the 2D reciprocal cell
        refl = []
        for h in itertools.product(range(-8, 9), repeat=3):
            if h == (0, 0, 0) or h[0] * zone[0] + h[1] * zone[1] + h[2] * zone[2] != 0:
                continue
            refl.append((float(np.linalg.norm(np.array(h, float) @ self.B)), h))
        refl.sort()
        h1 = refl[0][1]
        g1 = np.array(h1, float) @ self.B
        for _, h in refl[1:]:
            area = float(np.linalg.norm(np.cross(g1, np.array(h, float) @ self.B)))
            if abs(area - target) < 1e-6 * target:
                return h1, h
        raise ValueError("no reciprocal basis found for zone %s" % zone)

    def zone_reflections(self, zone, d_min_nm=0.08, n_max=12, include=()):
        """Reflections in the zone [uvw] (h·u = 0), one per ±g pair: d (nm), in-plane angle (deg, from e1), hkl, F (Å),
        V_g (V), phase φ_g, 2σ|V_g| per nm at 200 kV (twin units); strongest first."""
        zone = [int(round(v)) for v in zone]
        e1, e2, z = self.zone_frame(zone)
        d_min = d_min_nm * 10
        cand = [h for h in self._hkl_box(d_min) if h != (0, 0, 0) and h[0] * zone[0] + h[1] * zone[1] + h[2] * zone[2] == 0]
        if not cand:
            raise ValueError("no reflections in zone %s" % zone)
        H = np.array(cand, float)
        G = H @ self.B
        d = 1 / np.linalg.norm(G, axis=1)
        keep = d >= d_min
        H, G, d = H[keep], G[keep], d[keep]
        F = self.structure_factor(H)
        sig = sigma_per_VA(200) * 10                               # rad / (V nm)
        out = {}
        for h, g, dd, f in zip(H, G, d, F):
            ang = math.degrees(math.atan2(g @ e2, g @ e1))
            if ang < -1e-6 or ang >= 180 - 1e-6:                    # keep the +g of each pair with angle in [0, 180)
                continue
            Vg = K_V * f / self.volume
            key = tuple(int(x) for x in h)
            out[key] = {"hkl": key, "d": round(float(dd) / 10, 6), "ang": round(ang % 180, 3), "F_A": complex(f),
                        "Vg_V": complex(Vg), "absV": float(abs(Vg)), "phase": float(np.angle(Vg)),
                        "amp_per_nm": float(2 * sig * abs(Vg))}
        refl = sorted(out.values(), key=lambda r: -r["absV"])
        refl = [r for r in refl if r["absV"] > 1e-4 * refl[0]["absV"]][:n_max]
        if include:                                   # given reflections first (e.g. the zone's reciprocal basis), even if weak
            first = []
            for h in include:
                h = tuple(int(x) for x in h)
                g = np.array(h, float) @ self.B
                ang = math.degrees(math.atan2(g @ e2, g @ e1))
                if ang < -1e-6 or ang >= 180 - 1e-6:
                    h = tuple(-x for x in h)
                    g = -g
                    ang = math.degrees(math.atan2(g @ e2, g @ e1))
                f = complex(self.structure_factor(h))
                Vg = K_V * f / self.volume
                first.append({"hkl": h, "d": round(float(1 / np.linalg.norm(g)) / 10, 6), "ang": round(ang % 180, 3), "F_A": f,
                              "Vg_V": Vg, "absV": float(abs(Vg)), "phase": float(np.angle(Vg)), "amp_per_nm": float(2 * sig * abs(Vg))})
            refl = first + [r for r in refl if r["hkl"] not in [x["hkl"] for x in first]][:max(0, n_max - len(first))]
        return refl

    def powder_rings(self, d_min_nm=0.09, n_max=10):
        """Debye rings: [{d (nm), I (relative), hkl}], I ∝ Σ_family |F|² d (kinematic, per unit ring length)."""
        d_min = d_min_nm * 10
        fam = {}
        for h in self._hkl_box(d_min):
            if h == (0, 0, 0):
                continue
            g = np.array(h, float) @ self.B
            dd = 1 / np.linalg.norm(g)
            if dd < d_min:
                continue
            F = self.structure_factor(h)
            I = abs(F) ** 2 * dd
            if I < 1e-8:
                continue
            key = round(dd, 4)
            e = fam.setdefault(key, {"d": dd / 10, "I": 0.0, "hkl": h})
            e["I"] += I
            if sum(abs(x) for x in h) < sum(abs(x) for x in e["hkl"]) or (sum(abs(x) for x in h) == sum(abs(x) for x in e["hkl"]) and h > e["hkl"]):
                e["hkl"] = h
        rings = sorted(fam.values(), key=lambda e: -e["d"])
        top = max(e["I"] for e in rings)
        rings = [e for e in rings if e["I"] > 0.01 * top][:n_max]
        return [{"d": round(e["d"], 5), "I": round(e["I"] / top, 4), "hkl": "".join(str(abs(x)) for x in e["hkl"])} for e in rings]


_MASS = {"Na": 22.99, "Mg": 24.305, "Al": 26.982, "Si": 28.085, "P": 30.974, "S": 32.06, "Cl": 35.45, "K": 39.098,
         "Ca": 40.078, "Ti": 47.867, "V": 50.942, "Cr": 51.996, "Mn": 54.938, "Fe": 55.845, "Co": 58.933, "Ni": 58.693,
         "Cu": 63.546, "Zn": 65.38, "Ga": 69.723, "Ge": 72.63, "As": 74.922, "Se": 78.971, "Sr": 87.62, "Y": 88.906,
         "Zr": 91.224, "Nb": 92.906, "Mo": 95.95, "Ru": 101.07, "Rh": 102.91, "Pd": 106.42, "Ag": 107.87, "Cd": 112.41,
         "In": 114.82, "Sn": 118.71, "Sb": 121.76, "Te": 127.6, "I": 126.9, "Ba": 137.33, "La": 138.91, "Ce": 140.12,
         "Hf": 178.49, "Ta": 180.95, "W": 183.84, "Re": 186.21, "Os": 190.23, "Ir": 192.22, "Pt": 195.08, "Au": 196.97,
         "Pb": 207.2, "Bi": 208.98, "Li": 6.94, "Be": 9.012, "B": 10.81, "F": 18.998}


# ---------------------------------------------------------------------------------------------- twin sample specs
def _absorb(V0):
    return round(0.045 * (V0 / 28) ** 1.5 / 2, 5)


def film_spec(st, zone, thickness_nm=30.0, wedge_nm_per_um=20.0, rotation_deg=0.0, misorientation_mrad=0.0, n_max=12):
    """Twin sample spec for a single-crystal film (e.g. a FIB lamella) of the structure viewed along [uvw]."""
    zone = [int(round(v)) for v in zone]
    refl = st.zone_reflections(zone, n_max=n_max, include=st.zone_basis(zone))   # basis first: the page builds the lattice from it
    V0 = st.mean_inner_potential()
    f, _ = st.formula()
    zs = "".join(str(v) if v >= 0 else "-%d" % -v for v in zone)
    return {"name": "%s [%s] crystal, %g nm (CIF)" % (f, zs, thickness_nm), "grid": False,
            "film": {"type": "crystal", "name": "%s [%s]" % (f, zs), "thickness_nm": thickness_nm, "V0": round(V0, 3),
                     "absorb_per_nm": _absorb(V0), "holes": 0.0, "wedge_nm_per_um": wedge_nm_per_um, "slice_nm": 0.2,
                     "misorient_mrad": {"x": 0, "y": misorientation_mrad}, "orientation_deg": rotation_deg,
                     "elements": {e: round(v, 3) for e, v in st.atoms_per_nm3().items()}, "Z_eff": round(st.z_eff(), 2),
                     "fringes": [{"d": r["d"], "amp": round(r["amp_per_nm"] * thickness_nm, 5), "ang": r["ang"],
                                  "ph": round(r["phase"], 4), "hkl": "".join(str(x) for x in r["hkl"])} for r in refl],
                     "cif": {"zone": zone, "formula": f}},
            "particles": None}


def particle_spec(st, d_min_nm=6.0, d_max_nm=19.0, coverage=0.5, film_nm=20.0, zone=None):
    """Twin sample spec for polycrystalline particles of the structure on holey amorphous carbon."""
    rings = st.powder_rings()
    V0 = st.mean_inner_potential()
    f, _ = st.formula()
    if zone is None:
        zone = _strong_zone(st)
    refl = st.zone_reflections(zone, n_max=4)
    top = refl[0]["absV"]
    fr = [{"d": r["d"], "amp": round(0.5 * r["absV"] / top, 4), "ang": r["ang"], "ph": round(r["phase"], 4)} for r in refl[:3]]
    return {"name": "%s nanoparticles on carbon (CIF)" % f,
            "film": {"type": "amorphous", "name": "amorphous carbon", "thickness_nm": film_nm, "V0": 9,
                     "absorb_per_nm": 0.009, "holes": 0.78},
            "particles": {"name": f, "V0": round(V0, 3), "absorb_per_nm": round(0.045 * (V0 / 28) ** 1.5, 4),
                          "scatter": round(V0 / 28, 3), "d_min_nm": d_min_nm, "d_max_nm": d_max_nm, "coverage": coverage,
                          "zone_fraction": 0.7, "fringes": fr, "rings": [{"d": r["d"], "I": r["I"]} for r in rings],
                          "elements": {e: round(v, 3) for e, v in st.atoms_per_nm3().items()}, "Z_eff": round(st.z_eff(), 2)}}


def _strong_zone(st):
    """A low-index zone with strong, closely spaced reflections (for particles lying on a zone axis)."""
    best = None
    for z in ([0, 0, 1], [1, 0, 0], [0, 1, 0], [1, 1, 0], [1, 1, 1], [1, 0, 1], [0, 1, 1]):
        try:
            r = st.zone_reflections(z, n_max=2)
        except ValueError:
            continue
        if len(r) < 2:
            continue
        score = r[0]["absV"] + r[1]["absV"]
        if best is None or score > best[0]:
            best = (score, z)
    return best[1] if best else [0, 0, 1]


def reflection_table(refl):
    return [{"hkl": "".join(str(x) for x in r["hkl"]), "d (nm)": round(r["d"], 5), "angle (deg)": round(r["ang"], 2),
             "|F| (Å)": round(abs(r["F_A"]), 4), "|V_g| (V)": round(r["absV"], 4), "phase (deg)": round(math.degrees(r["phase"]), 1),
             "2σ|V_g| (rad/nm)": round(r["amp_per_nm"], 5)} for r in refl]
