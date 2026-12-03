"""Talk to a twin's MCP server the way the assistant does, for the panel's tool editor.

    python mcp_call.py <url> list                     # the tools, with their descriptions and argument schemas
    python mcp_call.py <url> call <tool> '<json>'     # call one tool; the twin really runs it

Prints one JSON object on stdout: {"ok": true, ...} or {"ok": false, "error": "...", "traceback": "..."}.
"""
import asyncio
import json
import sys
import time
import traceback

from fastmcp import Client


def content_item(item):
    kind = getattr(item, 'type', '')
    if kind == 'text':
        return {'type': 'text', 'text': item.text}
    if kind == 'image':
        return {'type': 'image', 'mimeType': item.mimeType, 'data': item.data}
    return {'type': kind or 'other', 'text': str(item)[:4000]}


async def run(url, operation, tool=None, arguments=None):
    async with Client(url, timeout=900) as client:
        if operation == 'list':
            tools = await client.list_tools()
            return {'ok': True, 'tools': [{'name': t.name, 'description': t.description or '', 'inputSchema': getattr(t, 'input_schema', None) or getattr(t, 'inputSchema', {})} for t in tools]}
        started = time.monotonic()
        result = await client.call_tool(tool, arguments or {}, raise_on_error=False)
        return {'ok': not result.is_error, 'seconds': round(time.monotonic() - started, 3),
                'content': [content_item(item) for item in result.content],
                'structured': result.structured_content,
                **({'error': '\n'.join(item.text for item in result.content if getattr(item, 'type', '') == 'text')[:8000]} if result.is_error else {})}


def main():
    url, operation = sys.argv[1], sys.argv[2]
    try:
        if operation == 'list':
            output = asyncio.run(run(url, 'list'))
        elif operation == 'call':
            output = asyncio.run(run(url, 'call', sys.argv[3], json.loads(sys.argv[4]) if len(sys.argv) > 4 and sys.argv[4] else {}))
        else:
            raise SystemExit('Unknown operation')
    except Exception as error:
        output = {'ok': False, 'error': f'{type(error).__name__}: {error}', 'traceback': traceback.format_exc()[-6000:]}
    sys.stdout.write(json.dumps(output, default=str))


if __name__ == '__main__':
    main()
