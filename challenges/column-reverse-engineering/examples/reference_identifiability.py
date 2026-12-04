"""Organisers' reference: Cramer-Rao bounds of every hidden parameter for the default experiment design.

    python examples/reference_identifiability.py            # writes reference/identifiability_L1.json ... L3
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "vendor" / "talos-twin"))          # the TEM twin: tem_twin3.column_oracle
from tem_twin3.column_oracle.identifiability import fisher, NOISE  # noqa: E402

for level in sys.argv[1:] or ["L1", "L2", "L3"]:
    r = fisher(level, verbose=False)
    out = dict(level=level, design="identifiability.default_design(rich=True)", n_settings=r["n_settings"],
               n_observables=r["n_observables"], noise=NOISE, rows=r["rows"],
               verdict_rule="ratio = CRB / prior sigma: well < 0.1, coarse < 0.5, not >= 0.5")
    p = HERE / "reference" / ("identifiability_%s.json" % level)
    p.write_text(json.dumps(out, indent=1))
    print("wrote", p)
