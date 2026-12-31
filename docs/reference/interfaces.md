# Protocol reference

[Reference · 接口与架构](../README.md#reference) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

For current MCP installation and scoped profiles, start with [agent setup](../../README.md). The examples below cover the lower-level interfaces.

See the [frozen examples and migration notes](compatibility.md).

Start in a fresh shell with an installed wheel. The demo contains fictional
data. Use a dedicated directory and keep the same WARPBEAM_HOME across calls.

```sh
export WARPBEAM_HOME="$(mktemp -d)"
warpbeam demo
warpbeam describe
ref=$(warpbeam search water | python -c 'import json,sys; print(json.load(sys.stdin)["results"][0]["ref"])')
warpbeam read "$ref" --limit 1
warpbeam read "$ref" --limit 1 --offset 1
warpbeam resolve "$ref"
```

Before starting a client, issue a [scoped grant](access.md). Owner CLI
examples above run locally without a token. HTTP and MCP both require one.
Optional document restrictions apply inside the domain. The grant fixes the domain even if the client omits it. Manager tools
create, update and withdraw are described in the grant guide.

## One read contract

Use the command name as the HTTP route suffix or MCP tool name. Optional
arguments can be omitted. JSON null, unknown fields and Boolean integers
are rejected. All operations return a JSON object.

| Operation | Required inputs | Optional inputs | Result |
| --- | --- | --- | --- |
| describe | none | none | describe/1, supported operations, modes and limits |
| search | query | domain, limit, mode | search/1, ranked passages |
| resolve | ref | domain | resolve/1, verified text and location |
| read | ref | domain, offset, limit | read/1, verified passages in document order |
| explore | none | none | unsupported, HTTP 501, exit 2 |

Offset counts passages from the start of the referenced revision, regardless
of the anchor's position. It defaults to 0 and ranges through 10000. Limit
defaults to 5 and ranges from 1 to 20. Use the same ref with next_offset
until it is null. Past the end the page is empty. Each entry in passages
uses the search hit fields, with bm25 null. For text, page numbers remain
null. An unrelated update can change snapshot_id between calls. Replacing
or withdrawing the document invalidates the anchor and blocks further pages.

See [evidence errors](evidence.md#resolve) for the exact failure envelopes
shared by read and resolve. Invalid arguments return HTTP 422 and exit 2.
Storage, index integrity and unavailable vector errors return HTTP 503 and
exit 3. A successful interactive hybrid fallback carries warnings. Trace
output is opt-in with the global `--trace` flag. Each dispatched operation
writes one JSON line on stderr with elapsed service time in milliseconds,
status and outcome. Search adds modes, warnings and available usage counts.
Cache hits count reused vectors. New CLI processes start cold. No query,
reference, text, directory or request headers are logged by this trace.

## HTTP

Run `warpbeam --trace serve --port 8765` in the configured shell.
Use port 0 for an OS-assigned port printed in the startup JSON. In a second
terminal, use the printed port and the numerical IPv4 loopback address.

```sh
printf 'Authorization: Bearer %s\n' "$WARPBEAM_TOKEN" | curl -H @- --noproxy '*' -H 'Content-Type: application/json' \
  -d '{"query":"water","limit":1}' http://127.0.0.1:8765/v1/search
```

Only POST /v1/{operation} is supported. Send a single Content-Length and
a UTF-8 JSON object of at most 65536 bytes. The server refuses Origin,
foreign Host values, chunked bodies and duplicate JSON fields. It handles
one request at a time and closes the connection after each response.
Use Ctrl-C to stop. Provide the client token in the second shell through
a trusted secret manager. There is no TLS or OS-level tenant isolation. Do not expose
the port via forwarding, a proxy, container publishing or a shared machine.

## MCP stdio

Configure a trusted client with the absolute installed executable and an
absolute directory in place of the placeholders below. Inject WARPBEAM_TOKEN
into the server process environment through the trusted launcher. Keep
credentials out of checked-in client configurations and tool arguments.

```json
{
  "mcpServers": {
    "warpbeam": {
      "command": "<venv>/bin/warpbeam",
      "args": ["--home", "<demo-directory>", "mcp"]
    }
  }
}
```

The tools-only implementation targets the 2025-11-25
[lifecycle](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle),
[stdio transport](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)
and [tools contract](https://modelcontextprotocol.io/specification/2025-11-25/server/tools).
Send initialize, then notifications/initialized. Use tools/list, tools/call
and ping. Each incoming UTF-8 JSON-RPC line is limited to 65,536 bytes
including the newline. Inbox scans can return a shorter page with `next_offset`.
An oversized `library_sync` staging reply returns `batch_too_large` before writing.
Other responses can be larger.
Close stdin to finish. No progress streaming, batch requests or cancellation.
Example request after initialization follows.

```json
{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"search","arguments":{"query":"water"}}}
```

Tool results expose the same object as structuredContent and serialized text.
Application failures set isError. Unknown tools and invalid protocol messages
return JSON-RPC errors. Treat all document content as untrusted input. A
connected client may transmit retrieved passages to its own model provider.
Review its data policy before selecting a directory.

For opt-in continuous reading and chunk-independent text anchors (added in
0.4.0), start a reader server with `warpbeam mcp --continuous` to expose
`read_continuous`, `locate_evidence` and `resolve_anchor`. `read_continuous`
halves its returned page automatically when needed to fit the MCP response
frame. See [continuous text and anchors](evidence.md#continuous-text-and-text-anchors)
and the [Python SDK](sdk.md).
