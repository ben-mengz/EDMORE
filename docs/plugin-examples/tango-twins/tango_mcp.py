"""Cookbook 6: a small MCP server for Tango devices.

Every command of each device becomes one MCP tool (<device>_<command>), and every attribute a read tool and, when
writable, a write tool. A command that returns DevEncoded ('png', bytes) comes back as a picture. This is the idea
of asyncroscopy's run_mcp.py (https://github.com/pycroscopy/asyncroscopy), cut down to one file.

    python tango_mcp.py --port 8010 tango://127.0.0.1:10010/twin/tem/1#dbase=no tango://127.0.0.1:10010/twin/sem/1#dbase=no

Then add http://127.0.0.1:8010/mcp in the app: control panel -> MCP servers -> + Connect an MCP server.
"""
import argparse
import inspect
import json
import os
import re
import sys
import threading
from typing import Optional

import tango
from fastmcp import FastMCP
from fastmcp.tools import Tool
from fastmcp.utilities.types import Image

SKIP = {"Init", "State", "Status"}
TYPES = {tango.CmdArgType.DevBoolean: bool, tango.CmdArgType.DevShort: int, tango.CmdArgType.DevLong: int,
         tango.CmdArgType.DevLong64: int, tango.CmdArgType.DevFloat: float, tango.CmdArgType.DevDouble: float,
         tango.CmdArgType.DevString: str, tango.CmdArgType.DevVarDoubleArray: list[float],
         tango.CmdArgType.DevVarFloatArray: list[float], tango.CmdArgType.DevVarLongArray: list[int],
         tango.CmdArgType.DevVarStringArray: list[str]}


def result(value):
    """Tango value -> MCP content: a picture for ('png', bytes), JSON text otherwise."""
    if isinstance(value, tuple) and len(value) == 2 and value[0] in ("png", "jpeg"):
        return Image(data=bytes(value[1]), format=value[0])
    if hasattr(value, "tolist"):
        value = value.tolist()
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value if isinstance(value, (int, float, bool, list, dict)) or value is None else str(value)


def tool(name, doc, call, argument=None, annotation=None):
    def run(**kw):
        return result(call(kw.get("value")) if argument else call())
    parameters = [inspect.Parameter("value", inspect.Parameter.KEYWORD_ONLY, annotation=annotation)] if argument else []
    run.__signature__ = inspect.Signature(parameters)
    run.__annotations__ = {"value": annotation} if argument else {}
    run.__doc__ = doc
    return Tool.from_function(run, name=name, description=doc)


def add_device(mcp, address):
    proxy = tango.DeviceProxy(address)
    proxy.set_timeout_millis(60000)
    short = re.sub(r"[^A-Za-z0-9]+", "_", proxy.name()).strip("_")      # twin/tem/1 -> twin_tem_1
    for info in proxy.command_list_query():
        if info.cmd_name in SKIP:
            continue
        kind = info.in_type
        if kind != tango.CmdArgType.DevVoid and kind not in TYPES:
            continue
        doc = "Tango command %s on %s. %s" % (info.cmd_name, proxy.name(), " ".join(filter(None, [
            info.in_type_desc if info.in_type_desc != "Uninitialised" else "",
            "Returns: " + info.out_type_desc if info.out_type_desc != "Uninitialised" else ""])))
        name = info.cmd_name
        mcp.add_tool(tool("%s_%s" % (short, name), doc, (lambda n: lambda v=None: proxy.command_inout(n, v) if v is not None
                                                          else proxy.command_inout(n))(name),
                          argument=kind != tango.CmdArgType.DevVoid, annotation=TYPES.get(kind)))
    for attribute in proxy.attribute_list_query():
        if attribute.name in SKIP:
            continue
        unit = " (%s)" % attribute.unit if attribute.unit and attribute.unit != "No unit" else ""
        doc = "%s%s on %s. %s" % (attribute.name, unit, proxy.name(), attribute.description if attribute.description != "No description" else "")
        mcp.add_tool(tool("%s_read_%s" % (short, attribute.name), "Read " + doc,
                          (lambda a: lambda: proxy.read_attribute(a).value)(attribute.name)))
        if attribute.writable in (tango.AttrWriteType.READ_WRITE, tango.AttrWriteType.WRITE):
            mcp.add_tool(tool("%s_write_%s" % (short, attribute.name), "Write " + doc,
                              (lambda a: lambda v: (proxy.write_attribute(a, v), proxy.read_attribute(a).value)[1])(attribute.name),
                              argument=True, annotation=float))
    return short


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("devices", nargs="+", help="Tango device addresses")
    parser.add_argument("--port", type=int, default=8010)
    a = parser.parse_args()
    if os.environ.get("TANGO_MCP_LEAVE_WITH_STDIN"):    # started by the tango-twins plugin: leave when it goes
        threading.Thread(target=lambda: (sys.stdin.read(), os._exit(0)), daemon=True).start()
    mcp = FastMCP("Tango devices")
    for address in a.devices:
        print("added", add_device(mcp, address), "from", address, flush=True)
    mcp.run(transport="http", host="127.0.0.1", port=a.port, show_banner=False)


if __name__ == "__main__":
    main()
