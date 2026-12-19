"""Independent Python MCP SDK probe. Run in a client-only environment."""
import argparse
import asyncio
import importlib.metadata
import json
import logging
import os
from pathlib import Path
import runpy
import subprocess
import tempfile

from mcp import ClientSession, StdioServerParameters, stdio_client
from verify_dist import check, ROOT


async def probe(cli, home):
    def run(*args):
        return json.loads(subprocess.check_output(
            [cli, "--home", home, *args], cwd=home, timeout=10,
            env={"HOME": str(home), "PATH": os.defpath}))

    fixture = json.loads((ROOT / "tests/contracts/agent-v1.json").read_text("utf8"))
    demo = run("demo")
    expected = runpy.run_path(str(ROOT / "src/warpbeam/__init__.py"))["__version__"]
    check(demo["version"] == expected, "unexpected candidate version")
    grant = run("access", "grant", "sdk", "--domain", "lab")
    server = StdioServerParameters(command=str(cli), args=["--home", str(home), "mcp"],
                                   env={"WARPBEAM_TOKEN": grant["token"]}, cwd=home)
    with tempfile.TemporaryFile() as errors:
        async with stdio_client(server, errlog=errors) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                init = await session.initialize()
                check(init.protocol_version == "2025-11-25", "unexpected protocol")
                check(init.server_info.version == expected, "unexpected MCP server version")
                listing = await session.list_tools()
                names = {tool.name for tool in listing.tools}
                check(names == {"describe", "search", "read", "resolve", "explore"}, "discovery")
                for tool in listing.tools:
                    check(tool.input_schema == fixture["inputs"][tool.name], "schema drift")

                async def call(name, args, failed=False):
                    reply = await session.call_tool(name, args)
                    check(reply.is_error == failed, "tool status mismatch")
                    body = reply.structured_content
                    check(body == json.loads(reply.content[0].text), "inconsistent tool result")
                    return body

                hit, = (await call("search", {"query": "EF-204"}))["results"]
                ref = hit["ref"]
                check(ref == demo["ref"], "unexpected reference")
                page = await call("read", {"ref": ref, "limit": 1})
                check(page["passages"][0]["ref"] == ref, "read")
                check("42 MPa" in (await call("resolve", {"ref": ref}))["text"], "resolve")
                run("ingest", ROOT / "examples/2-upsert.json")
                stale = await call("resolve", {"ref": ref}, True)
                check(stale == {"schema": "resolve/1", "status": "stale", "http_status": 409},
                      "stale disclosure")
                run("access", "revoke", grant["id"])
                check(await call("describe", {}, True) == {"error": "unauthorized"}, "revocation")
        check(errors.tell() == 0, "unexpected server diagnostics")
    print(json.dumps({"sdk": importlib.metadata.version("mcp"), "protocol": init.protocol_version,
                      "server": init.server_info.version, "tools": sorted(names), "shutdown": "ok"}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("cli", type=Path, help="installed candidate executable")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        log = Path(tmp) / "client.log"
        logging.basicConfig(filename=log, level=logging.WARNING, force=True)
        asyncio.run(asyncio.wait_for(probe(args.cli.absolute(), Path(tmp)), timeout=30))
        check(not log.read_bytes(), "SDK warnings or invalid stdout frames")
