"""``python -m agentops.mcp`` serves Streamable HTTP on :8007; ``python -m agentops.mcp --stdio`` serves stdio."""

import sys

if "--stdio" in sys.argv[1:]:
    import anyio

    from agentops.mcp.config import get_settings
    from agentops.mcp.main import run_stdio

    anyio.run(run_stdio, get_settings())
else:
    from agentops.common.runner import run

    run("agentops.mcp.main:create_mcp_app", default_port=8007)
