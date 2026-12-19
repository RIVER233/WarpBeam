# WarpBeam MCP

[简体中文](README.zh-CN.md) · [Guides](docs/index.md) · [Security](SECURITY.md) · [Apache-2.0](LICENSE)

[![CI](https://github.com/RIVER233/WarpBeam-MCP/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/RIVER233/WarpBeam-MCP/actions/workflows/check.yml)

**Give your agents a shared local library and citations you can check.** WarpBeam stores sources, revisions and evidence in SQLite. One MCP server exposes tools according to each agent’s grant. Your chat client handles the conversation, diagrams and reports.

> “Show how these papers connect. Mark unreviewed links with dashed lines. Expand the middle node, then show the exact passage behind the second link.”

The agent can query `evidence_paths` with `canvas: true`, draw the returned nodes and links in chat, and call `resolve` on a citation. With no reviewed links, `preview_relations` checks proposed quotes against the source. A matching quote verifies the text, **not the inference**. A superseded citation fails instead of silently pointing at the new text.

## Ask a trusted agent to install it

> Install https://github.com/RIVER233/WarpBeam-MCP in a dedicated Python environment. Create a private library outside the checkout. Start with a read-only profile for this client. Show the tools and verify the connection with list_documents. Leave uploads and paid parsing disabled.

The installing agent needs local command access. A client limited to MCP tools needs a trusted launcher to set up the connection first.

## Try it locally

Use Git and Python 3.11–3.13 with SQLite FTS5 in an activated virtual environment. This installs the preview from `main`. Add `[pdf]` for local PDF text extraction. The text core has no third-party runtime dependencies.

```sh
git clone https://github.com/RIVER233/WarpBeam-MCP.git
cd WarpBeam-MCP
python -m pip install ".[pdf]"
warpbeam agent guide
warpbeam --home "$HOME/warpbeam-data" agent setup trial --role reader
```

Setup starts a test MCP session and returns `profile`, `tools` and `stdio`. Register `stdio.command` and `stdio.args` in the client. Reload it and ask for `list_documents`. A new library is empty. Keep the virtual environment in place.

**For Codex**, use this setup command **instead of** the trial command to register the server in the specified config. Check your actual config path first.

```sh
warpbeam --home "$HOME/warpbeam-data" agent setup codex --role reader --codex-config "$HOME/.codex/config.toml"
```

**For DSH**, give it a separate profile. Run `agent setup dsh --role reader` with the same home, then `agent dsh-patch PROFILE` using its returned ID. Apply the patch in DSH and test a real query. For just one document use `agent connect dsh --domain papers --doc DOC_ID --graph` **instead of** domain-wide setup.

## Choose what each client can do

| Setup role | Access |
| --- | --- |
| `reader` (default) | Search, read and trace evidence in the domain, including future documents. |
| `imports` | Also scan an inbox, stage changes and publish reviewed documents. |
| `library` | Also check integrity, lower parsing limits and manage **whole-library** snapshots across domains. |

For a first import, set up a separate trusted client with `agent setup intake --role imports`. Place a text file in the returned `folder`. Ask that client to scan, stage and show the proposed changes. Approve the specific plan before `library_publish`. Then search from the reader.

- **Access** — The default domain is `papers`. Profiles last one hour by default. Repeat identical setup to reuse an active profile. Use `--rotate` to replace it. `agent disconnect PROFILE` revokes it. Only explicitly enabled `--role library --delegate-readers` profiles can delegate one-document readers through MCP.
- **Parsing** — New setup defaults to zero MinerU jobs and pages. Check `quota status` and existing results before any paid request. [PDF and OCR options](docs/document-quality.md) include external services.
- **Recovery** — Run `agent health`, `vault backup NEW_DIRECTORY` and `vault verify BACKUP` with the same `--home`. Restore to a new location with `warpbeam --home NEW_HOME agent setup trial --restore BACKUP`. Protect snapshots like the original library.

**Trust boundary** — Anyone with owner shell access or direct access to the database can bypass MCP grants. Isolate untrusted clients at the OS level. Keep secrets, documents and snapshots out of Git.

[Paper tools](docs/mcp-paper-schema.md) · [In-chat graphs](docs/canvas.zh-CN.md) · [Optional owner workbench](docs/library.md) · [Python SDK](docs/sdk.md) · [Support](SUPPORT.md) · [Changes](CHANGELOG.md)
