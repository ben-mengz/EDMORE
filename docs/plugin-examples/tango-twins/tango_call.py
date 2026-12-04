"""One Tango call for the tango-twins plugin. Reads {"device", "command" | "attribute", "value"} as JSON on stdin and
prints {"result": ...} or {"error": "..."} as JSON. A ('png', bytes) result is saved as a PNG file and its path is
printed."""
import json
import os
import sys
import tempfile
import time

import tango

INTEGER = {tango.CmdArgType.DevShort, tango.CmdArgType.DevLong, tango.CmdArgType.DevLong64,
           tango.CmdArgType.DevUShort, tango.CmdArgType.DevULong, tango.CmdArgType.DevULong64}
REAL = {tango.CmdArgType.DevFloat, tango.CmdArgType.DevDouble}


def argument(proxy, name, value):
    """The command's argument, checked against what the device expects: models often send "512" for 512, or
    leave out a number the command needs."""
    commands = [c for c in proxy.get_command_list() if c not in ("Init", "State", "Status")]
    if name not in commands:
        raise ValueError("%s has no command %s. Its commands: %s" % (proxy.dev_name(), name, ", ".join(commands)))
    info = proxy.command_query(name)
    if info.in_type == tango.CmdArgType.DevVoid:
        return None
    if value is None or value == "":
        raise ValueError("%s needs a value: %s" % (name, info.in_type_desc))
    if info.in_type in INTEGER:
        return int(float(value))
    if info.in_type in REAL:
        return float(value)
    return value


def call(request):
    proxy = tango.DeviceProxy(request["device"])
    proxy.set_timeout_millis(60000)
    value = request.get("value")
    if request.get("command"):
        value = argument(proxy, request["command"], value)
        result = proxy.command_inout(request["command"], value) if value is not None else proxy.command_inout(request["command"])
    elif request.get("attribute"):
        if value is not None:
            proxy.write_attribute(request["attribute"], value)
        result = proxy.read_attribute(request["attribute"]).value
    else:
        result = {"commands": {c.cmd_name: c.in_type_desc for c in proxy.command_list_query()
                               if c.cmd_name not in ("Init", "State", "Status")},
                  "attributes": [a for a in proxy.get_attribute_list() if a not in ("State", "Status")]}
    if isinstance(result, tuple) and len(result) == 2 and result[0] in ("png", "jpeg"):
        folder = request.get("imageFolder") or tempfile.gettempdir()
        path = os.path.join(folder, "tango-%s-%d.%s" % (request.get("command", "image"), int(time.time() * 1000), result[0]))
        with open(path, "wb") as file:
            file.write(result[1])
        result = {"image": path, "bytes": len(result[1])}
    elif hasattr(result, "tolist"):
        result = result.tolist()
    elif isinstance(result, str):
        try:
            result = json.loads(result)
        except ValueError:
            pass
    return result


def reason(error):
    """A Tango error as one readable line: the device's own message, not PyTango's multi-line dump."""
    if isinstance(error, tango.DevFailed):
        parts = []
        for item in error.args:
            text = " ".join(str(item.desc).split())
            if text and text not in parts:
                parts.append(text)
        return " / ".join(parts) or "Tango error"
    return "%s: %s" % (type(error).__name__, error)


if __name__ == "__main__":
    try:
        print(json.dumps({"result": call(json.load(sys.stdin))}, default=str))
    except Exception as error:   # noqa: BLE001 -- every failure goes back to the model as text
        print(json.dumps({"error": reason(error)}))
