"""One Tango call for the tango-twins plugin. Reads {"device", "command" | "attribute", "value"} as JSON on stdin and
prints the result as JSON. A ('png', bytes) result is saved as a PNG file and its path is printed."""
import json
import os
import sys
import tempfile
import time

import tango

request = json.load(sys.stdin)
proxy = tango.DeviceProxy(request["device"])
proxy.set_timeout_millis(60000)
value = request.get("value")
if request.get("command"):
    result = proxy.command_inout(request["command"], value) if value is not None else proxy.command_inout(request["command"])
elif request.get("attribute"):
    if value is not None:
        proxy.write_attribute(request["attribute"], value)
    result = proxy.read_attribute(request["attribute"]).value
else:
    result = {"commands": [c for c in proxy.get_command_list() if c not in ("Init", "State", "Status")],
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
print(json.dumps({"result": result}, default=str))
