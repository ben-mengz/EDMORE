"""`python -m skydive_agent.controls`: print the control table of the window in front. Moves nothing.

Use it to see whether an app publishes its controls. `--summary` prints counts only, no names or values.
"""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter

from ..actions.executor import normalize_device_target
from .provider import make_control_provider
from .table import format_table


async def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m skydive_agent.controls", description=__doc__)
    parser.add_argument("--delay", type=float, default=0.0, help="seconds to wait, to bring another window to the front")
    parser.add_argument("--repeat", type=int, default=1, help="how often to read")
    parser.add_argument("--summary", action="store_true", help="counts only, no names or values")
    args = parser.parse_args()
    provider = make_control_provider(normalize_device_target("auto"))
    if provider is None:
        print("no control reader for this system")
        return 1
    await asyncio.sleep(args.delay)
    table = None
    for _ in range(max(1, args.repeat)):
        table = await provider.snapshot()
        if table is None:
            print(f"no control table: {provider.last_error or 'the app publishes no controls'}")
            continue
        on = [c for c in table.controls if c.onscreen]
        print(f"{table.elapsed_ms:.0f} ms, {len(on)} controls in view, {len(table.controls) - len(on)} scrolled out, "
              f"{sum(c.value not in (None, '') for c in table.controls)} with a value, complete={table.complete}, "
              f"{dict(Counter(c.role for c in table.controls))}")
    if table is not None and not args.summary:
        print(format_table(table, lambda x, y: provider.to_model(x, y, coord_space="normalized", frame=None)))
    await provider.aclose()
    return 0 if table is not None else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
