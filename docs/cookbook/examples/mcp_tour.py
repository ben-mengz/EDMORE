"""Cookbook 2: use both twins through their MCP servers, the way the assistant and other harnesses do.

Needs Python with fastmcp (the app's Python has it: control panel -> Twins & ports -> "Run your own script"), while
the app is open:

    "<the app's python>" mcp_tour.py

It lists the tools of both servers, reads the TEM column, then defocuses the SEM on purpose, takes a picture, runs
the SEM autofocus through MCP and takes a second picture. The pictures are saved next to the script's working folder.
Change the URLs if you changed the MCP ports under Twins & ports.
"""
import asyncio
import base64
import json
import sys

from fastmcp import Client

TEM = "http://127.0.0.1:8000/mcp"
SEM = "http://127.0.0.1:8001/mcp"


def parts(result):
    """An MCP tool result as (texts, images): JSON text items are decoded, images stay base64 PNG."""
    texts, images = [], []
    for item in result.content:
        if item.type == "image":
            images.append(item.data)
        else:
            try:
                texts.append(json.loads(item.text))
            except ValueError:
                texts.append(item.text)
    return texts, images


def save(image, name):
    with open(name, "wb") as f:
        f.write(base64.b64decode(image))
    print("  saved", name)


# A Windows console in another language (for example GBK in Chinese) cannot print every character the servers send.
sys.stdout.reconfigure(errors="replace")


async def main():
    async with Client(TEM) as tem, Client(SEM) as sem:
        for label, client in (("TEM", tem), ("SEM", sem)):
            names = [tool.name for tool in await client.list_tools()]
            print(f"{label} MCP server: {len(names)} tools: {', '.join(names)}")

        status = (await tem.call_tool("microscope_status", {})).structured_content
        print("\nTEM:", status["magnification"]["label"], "| beam blanked:", status["beam_blanked"],
              "| column valves:", status["column_valves"])

        magnification = (await sem.call_tool("microscope_status", {})).structured_content["magnification"]
        print("\nSEM: defocus by 40 um at 100 kx, then autofocus")
        await sem.call_tool("set_imaging", {"magnification": 100000})
        await sem.call_tool("set_imaging", {"focus_change_um": 40})
        texts, images = parts(await sem.call_tool("acquire_image", {"store": 1}))
        print(f"  before: WD {texts[0]['wd_mm']:.4f} mm")
        save(images[0], "sem_before_autofocus.png")

        result = (await sem.call_tool("auto_function", {"kind": "focus"})).structured_content
        print(f"  autofocus moved WD from {result['before']['wd_mm']:.4f} to {result['after']['wd_mm']:.4f} mm")

        texts, images = parts(await sem.call_tool("acquire_image", {"store": 1}))
        print(f"  after:  WD {texts[0]['wd_mm']:.4f} mm")
        save(images[0], "sem_after_autofocus.png")
        await sem.call_tool("set_imaging", {"magnification": magnification})
        print(f"  magnification restored to {magnification:.0f} x")


asyncio.run(main())
