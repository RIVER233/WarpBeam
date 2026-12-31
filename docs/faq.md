# WarpBeam FAQ

[Setup](setup.md) · [Agent deployment](setup.md#agent-deployment) · [中文问答](faq.zh-CN.md) · [All guides](README.md)

## Getting connected

### Do I need a model, a graph server or a cloud account?

No. Python 3.11–3.13 with SQLite FTS5 runs the text core. BM25, version checks, notebooks and reviewed links work locally. Your client supplies the conversational model. A model or client outside your machine may receive the text you return to it. Local database access alone does not guarantee a private chat.

### Which installation should I choose?

Use the [text setup](setup.md) first. Install the PDF extra to extract embedded text. Scans need OCR or a separate structured extraction. See [parser choices and quotas](guides/document-quality.md) before sending any files. For a disconnected machine use a prebuilt wheel and its dependencies from a trusted directory. From a checkout, open `docs/index.html` locally to generate platform-specific install commands.

### How do I know MCP is really working?

Run `warpbeam --home LIB agent check PROFILE` with the returned profile ID. Use the returned stdio command and arguments unchanged. Reload and inspect `tools/list`. A new fixed reader can call `list_documents` and `audit_report` without `--graph`. An empty new library is normal. For a plain token reader, call `describe` and `search`. Record only tool names and outcomes. See [profiles and pagination](capabilities.md).

### Why is a tool missing?

Tools depend on both the grant and server launch. Use the tools returned by the current session. A [notebook connection](guides/agent-memory.md) enables discovery and batch retrieval. For a token-based server add `--retrieval` for batch BM25, `--discovery` for record tools, or `--continuous` for `read_continuous`, `locate_evidence`, and `resolve_anchor`. Graph tools require the graph grant and `--graph`. Review, imports and library administration have distinct permissions. A CLI flag cannot give a token new rights.

### Why did a working profile stop responding?

Check the profile against the same library. Setup grants last one hour by default. Repeating the original setup reuses a matching live profile. Use `--rotate` for deliberate replacement. For a scoped `agent connect` profile issue a fresh grant with the same restrictions and update the client. Disconnect obsolete profiles. A moved virtual environment can also invalidate the launch command.

## Evidence and privacy

### Can I leave files where they are?

On supported POSIX filesystems, [bind selected paths](guides/agent-records.md) with an owner command and issue an explicit document-scoped local grant. UTF-8 text has a 4 MiB per-file and 8 MiB per-view limit. Large originals such as video use fingerprints and a separate streaming budget. WarpBeam records supplied selectors and derivations. The host handles decoding and media version control.

### Why is search empty, or why does a citation fail?

Check the library, domain, document list, publication state and any `gaps`. For `vectors_incomplete`, inspect `vector_status` or use BM25. For `vector_budget`, narrow the grant or ask the owner to review the sync limit. For stale evidence, reopen the intended revision and cite the replacement explicitly. Never substitute a similarly named file.

### Does a saved record become trusted knowledge?

No. Search returns pointers to saved decisions, including outdated ones. Use `read_memory` for a fresh audit. A matching quote establishes what the source says. A reviewer can approve a proposed interpretation. Whether the conclusion holds remains a separate judgment. See [review](guides/library.md) and [notebook scope](guides/agent-memory.md).

### Why can't another agent find my notebook?

Compare the library, notebook name, domain, source mode and complete document allowlist. A whole-domain grant and a document list select separate notebooks. Grant only the intended access. Notebook readers can infer stored terms from keyword searches. Withdrawal hides every revision through the notebook API and reserves the ID. It does not erase database history, exports or backups.

### What should I keep out of Git and support requests?

Keep the data directory, profile files, tokens, parser credentials, local paths, unredacted command output and backups private. Shell access as the owner can bypass MCP restrictions. Use OS isolation for untrusted clients. See [security](../SECURITY.md).

### Can I move the library or change search engines?

Use `vault backup`, `vault verify` and a fresh restore destination as shown in [setup](setup.md). Rebind in-place originals and issue new grants. For individual records, exchange [sealed assets](../examples/portable_asset.py). In 0.4.0, `anchor/1` pins in `report/2` and `knowledge/3` stay valid across chunking or search-projection rebuilds as long as the approved source revision and `text/1` representation are unchanged. For another index, build a new [source map](../examples/external_hits.py) for its generation and authorized snapshot.
