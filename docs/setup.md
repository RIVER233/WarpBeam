# Install, grant access and import a document

[Download RC2 and SHA256SUMS](https://github.com/RIVER233/WarpBeam-MCP/releases/tag/v0.2.0rc2). For an offline text install, verify the wheel, activate a fresh Python 3.11–3.13 environment and run `python -m pip install --no-index --no-deps ./warpbeam-0.2.0rc2-py3-none-any.whl`.

[FAQ](faq.md) · [Evidence notebooks](guides/agent-memory.md) · [Python example](../examples/agent_memory.py)

[Overview](../README.md) · [简体中文](setup.zh-CN.md)

## Agent deployment

> Install https://github.com/RIVER233/WarpBeam-MCP in a dedicated Python environment. Create a private library outside the checkout. Start with a read-only profile for this client. Show the tools and verify the connection with list_documents. Leave uploads and paid parsing disabled.

The installing agent needs local command access. A client limited to MCP tools needs a trusted launcher to set up the connection first.

**Completion criteria for an installing agent**

1. Identify Python, the target client and the private data directory. Check for an existing installation first. Preserve existing settings and sources. On installed systems, start with `warpbeam agent guide` for a JSON command inventory.
2. Choose the narrowest grant. Use the trial below only for a new library or authorized access to the entire papers domain. For selected documents use the scoped command below. Leave uploads, spending, publication, notebook writes and client configuration changes disabled unless requested.
3. Verify that `doctor` returns `ok` true. Run `agent check` with the returned profile ID, then call a tool from the target client. If only the local server probe is available, report the client as unverified.
4. Report version, grant scope, expiry, available tools and verification outcome. Deliver configuration locally. Redact credentials, paths and source content from shared logs.

## Choose an installation

These commands install the text preview from public main. Use Git and Python 3.11–3.13 with SQLite FTS5. For a reproducible environment check out a reviewed commit before installing. The checkout includes a local command generator in `docs/index.html`.

**Linux, macOS or WSL**

```sh
git clone https://github.com/RIVER233/WarpBeam-MCP.git
cd WarpBeam-MCP
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
```

**Windows PowerShell**

```powershell
git clone https://github.com/RIVER233/WarpBeam-MCP.git
Set-Location WarpBeam-MCP
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install .
```

Use `python -m pip install ".[pdf]"` for local PDF text extraction. Offline, use `python -m pip install --no-index --pre --find-links . warpbeam` from a directory containing trusted wheels and all dependencies. To check a temporary library from the checkout, run `python -B examples/agent_memory.py`. Expect `needs_review` after the example deliberately revises a source.

## Create and check a private library

```sh
warpbeam agent guide
warpbeam --home "$HOME/warpbeam-data" doctor
warpbeam --home "$HOME/warpbeam-data" agent setup trial --role reader
```

Setup starts a test MCP session and returns `profile`, `tools` and `stdio`. Register `stdio.command` and `stdio.args` in the client. Reload it and ask for `list_documents`. A new library is empty. Keep the virtual environment in place.

For an existing library restricted to two documents, **replace** setup with the connect command below. Substitute real document IDs and use the resulting profile ID for the check. Use the same library directory throughout. See [notebook permissions](guides/agent-memory.md) for cross-session storage.

```sh
warpbeam --home "$HOME/warpbeam-data" agent connect analyst --domain papers --doc DOC_A --doc DOC_B --graph
warpbeam --home "$HOME/warpbeam-data" agent check PROFILE
```

**For Codex**, use this setup command **instead of** the trial command to register the server in the specified config. Check your actual config path first.

```sh
warpbeam --home "$HOME/warpbeam-data" agent setup codex --role reader --codex-config "$HOME/.codex/config.toml"
```

**For DSH**, give it a separate profile. Run `agent setup dsh --role reader` with the same home, then `agent dsh-patch PROFILE` using its returned ID. Apply the patch in DSH and test a real query. For just one document use `agent connect dsh --domain papers --doc DOC_ID --graph` **instead of** domain-wide setup.

## From a proposed link to a checked citation

1. Ask a reader to use `expand_search` and `investigate_evidence` to locate passages. Use `resolve` to see the original text.
2. To submit quoted findings, create a separate profile with `agent setup analyst --suggest`. Its `propose_finding` calls queue a draft.
3. Only a trusted reviewer should get `agent setup curator --role reviewer`. This role has no import, backup or restoration tools. Inspect `library_findings`, check both sources and confirm the ID and decision before calling `library_review`. Old profiles gain no approval rights.
4. Ask the reader to redraw the graph. After revisions, use `audit_evidence` for citations, `audit_report` for affected claims and `compare_edition` for a pinned edition.

See the [MCP workflow](guides/library.md) for concrete arguments and migration from the retired browser commands.

## Choose what each client can do

| Setup role | Access |
| --- | --- |
| `reader` (default) | Search, read and trace evidence in the domain, including future documents. |
| `reviewer` | Read the domain and decide another agent’s proposed findings. |
| `imports` | Also scan an inbox, stage changes and publish reviewed documents. |
| `library` | Also check integrity, lower parsing limits and manage **whole-library** snapshots across domains. |

For a first import, set up a separate trusted client with `agent setup intake --role imports`. Place a text file in the returned `folder`. Ask that client to scan, stage and show the proposed changes. Approve the specific plan before `library_publish`. Then search from the reader.

- **Access** — The default domain is `papers`. Profiles last one hour by default. Repeat identical setup to reuse an active profile. Use `--rotate` to replace it. `agent disconnect PROFILE` revokes it. Only explicitly enabled `--role library --delegate-readers` profiles can delegate one-document readers through MCP.
- **Parsing** — New setup defaults to zero MinerU jobs and pages. Check `quota status` and existing results before any paid request. [PDF and OCR options](guides/document-quality.md) include external services.
- **Recovery** — Run `agent health`, `vault backup NEW_DIRECTORY` and `vault verify BACKUP` with the same `--home`. Restore to a new location with `warpbeam --home NEW_HOME agent setup trial --restore BACKUP`. Protect snapshots like the original library.

**Trust boundary** — Anyone with owner shell access or direct access to the database can bypass MCP grants. Isolate untrusted clients at the OS level. Keep secrets, documents and snapshots out of Git.

[Paper tools](guides/library.md#paper-tools-and-permissions) · [In-chat graphs](guides/canvas.zh-CN.md) · [Setup and permissions](guides/desktop.md) · [Python SDK](reference/sdk.md) · [Support](../SUPPORT.md) · [Changes](../CHANGELOG.md)
