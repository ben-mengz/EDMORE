"""Start a twin's own MCP server, from the twin's code or from the person's edited copy of it.

    python twin_mcp.py tem_twin3 [<edited mcp_server.py>] -- --transport http --http-port 8000 ...
    python twin_mcp.py sem_twin  [<edited mcp_server.py>] -- --transport http --http-port 8001 ...

The tools the assistant (and any other MCP client) sees are defined in <package>/mcp_server.py. The panel's tool editor
saves an edited copy of that file in the app's data folder; this launcher loads the copy as `<package>.mcp_server`, so
its relative imports (`from .autoalign import ...`) still reach the twin's own modules. Without a copy, the twin's own
file runs. A copy that does not load stops here with its traceback on stderr, which the tool editor shows.
"""
import importlib.util
import sys


def load(package, source):
    __import__(package)
    name = f'{package}.mcp_server'
    if not source:
        return __import__(name, fromlist=['main'])
    spec = importlib.util.spec_from_file_location(name, source)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def main():
    split = sys.argv.index('--') if '--' in sys.argv else len(sys.argv)
    head, args = sys.argv[1:split], sys.argv[split + 1:]
    if not head or head[0] not in ('tem_twin3', 'sem_twin'):
        raise SystemExit('usage: twin_mcp.py tem_twin3|sem_twin [edited mcp_server.py] -- <server arguments>')
    module = load(head[0], head[1] if len(head) > 1 else '')
    print(f'Twin MCP: {head[0]} tools from {head[1] if len(head) > 1 else "the twin"}', file=sys.stderr, flush=True)
    module.main(args)


if __name__ == '__main__':
    main()
