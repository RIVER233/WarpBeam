# Install, grant access and import a document

[FAQ](faq.md) · [Evidence notebooks](guides/agent-memory.md) · [Python example](../examples/agent_memory.py)

[Overview](../README.md) · [简体中文](setup.zh-CN.md)

## Install 0.3.0

Use a new Python 3.11–3.13 environment with SQLite FTS5. Get the **0.3.0** wheel and matching `SHA256SUMS` from the [release files](https://github.com/RIVER233/WarpBeam/releases) or a trusted offline bundle. Verify the digest first. Earlier local builds may have the same version string. Use the [upgrade procedure](guides/upgrade-0.3.md) for existing libraries.

```sh
python -m pip install --no-index --no-deps ./warpbeam-0.3.0-py3-none-any.whl
warpbeam --version
```

Stop if the CLI reports another version. For PDF text use `python -m pip install --no-index --find-links . "warpbeam[pdf]==0.3.0"` with the pinned dependency from `ci-pdf.lock` in the same directory. The optional desktop and management packages are unnecessary for a fixed text reader.

## Agent deployment

[First citation](quickstart.md) · [Profiles and pagination](capabilities.md)

On current main, run `warpbeam --home LIB agent capabilities PROFILE` to see which workflows the local launch supports. For MCP clients, inspect `tools/list` directly. Only page when the tool advertises `offset` and `listing_id`. The published 0.3.0 wheel has neither the new command nor pagination.

> Verify 0.3.0, confirm the intended scope and create a read-only connection. Start the client with the returned configuration, inspect its tools and resolve one authorized citation. Leave imports, uploads and host configuration changes disabled unless approved.

The installing agent needs local command access. A client limited to MCP tools needs a trusted launcher to set up the connection first.

**Completion criteria for an installing agent**

1. Identify Python, the target client and the private data directory. Check for an existing installation first. Preserve existing settings and sources. On installed systems, start with `warpbeam agent guide` for a JSON command inventory.
2. Choose the narrowest grant. Use the trial below only for a new library or authorized access to the entire papers domain. For selected documents use the scoped command below. Leave uploads, spending, publication, notebook writes and client configuration changes disabled unless requested.
3. Verify that `doctor` returns `ok` true. Run `agent check` with the returned profile ID, then call a tool from the target client. If only the local server probe is available, report the client as unverified.
4. Report version, grant scope, expiry, available tools and verification outcome. Deliver configuration locally. Redact credentials, paths and source content from shared logs.

## Create and check a private library

For a new library or approved full-domain access only. For selected documents skip this setup and use the next command block.

```sh
warpbeam agent guide
warpbeam --home "$HOME/warpbeam-data" doctor
warpbeam --home "$HOME/warpbeam-data" agent setup trial --role reader
```

Run `warpbeam --home "$HOME/warpbeam-data" agent check PROFILE` with the returned profile ID. Register `stdio.command` and `stdio.args` unchanged in the approved client. Reload, inspect `tools/list` and call `list_documents`. A fresh library returns an empty list.

For an existing library restricted to two documents, **replace** setup with the connect command below. Substitute real document IDs and use the resulting profile ID for the check. Use the same library directory throughout. See [notebook permissions](guides/agent-memory.md) for cross-session storage.

```sh
warpbeam --home "$HOME/warpbeam-data" agent connect analyst --domain papers --doc DOC_A --doc DOC_B
warpbeam --home "$HOME/warpbeam-data" agent check PROFILE
```

**For Codex**, use the following command in place of `agent setup trial` only if full access to the papers domain and a config change are approved. For selected documents register the returned `connect` stdio settings and keep `agent check`.

```sh
warpbeam --home "$HOME/warpbeam-data" agent setup codex --role reader --codex-config "$HOME/.codex/config.toml"
```

**For DSH**, give it a separate profile. Run `agent setup dsh --role reader` with the same home, then `agent dsh-patch PROFILE` using its returned ID. Apply the patch in DSH and test a real query. For just one document use `agent connect dsh --domain papers --doc DOC_ID` **instead of** domain-wide setup.

New reader profiles offer `describe`, `search`, `resolve`, `read`, `list_documents` and `audit_report`. Add `--graph` to setup or connect for extended evidence and graph tools. Existing graph profiles keep their tools on reuse. `list_documents` returns 20 cards by default, at most 50. Its `count` covers this reply only.

## Choose what each client can do

| Setup role | Access |
| --- | --- |
| `reader` (default) | Search, read and trace evidence in the domain, including future documents. |
| `reviewer` | Read the domain and decide another agent’s proposed findings. |
| `imports` | Also scan an inbox, stage changes and publish reviewed documents. |
| `library` | Also check integrity, lower parsing limits and manage **whole-library** snapshots across domains. |

For a first import, use `warpbeam --home "$HOME/warpbeam-data" agent setup intake --role imports` for a separate trusted client. Use one inbox per domain. Preview the returned folder with `library_scan` and [stage only the chosen rows](guides/library.md#large-or-mixed-inboxes). Confirm each plan before publication and resolve a hit from the reader.

- **Access** — The default domain is `papers`. Profiles last one hour by default. Repeat identical setup to reuse an active profile. On `profile_inactive`, confirm the scope before repeating setup with `--rotate`. `agent disconnect PROFILE` revokes it. Only explicitly enabled `--role library --delegate-readers` profiles can delegate one-document readers through MCP.
- **Parsing** — New setup defaults to zero MinerU jobs and pages. Check `quota status` and existing results before any paid request. [PDF and OCR options](guides/document-quality.md) include external services.
- **Recovery** — Run `agent health`, `vault backup NEW_DIRECTORY` and `vault verify BACKUP` with the same `--home`. Restore to a new location with `warpbeam --home NEW_HOME agent setup trial --restore BACKUP`. Protect snapshots like the original library.

**Trust boundary** — Anyone with owner shell access or direct access to the database can bypass MCP grants. Isolate untrusted clients at the OS level. Keep secrets, documents and snapshots out of Git.

[Paper tools](guides/library.md#paper-tools-and-permissions) · [In-chat graphs](guides/canvas.zh-CN.md) · [Setup and permissions](guides/desktop.md) · [Python SDK](reference/sdk.md) · [Support](../SUPPORT.md) · [Changes](../CHANGELOG.md)

## From a proposed link to a checked citation

1. Check `tools/list`. Locate a passage with `search` and verify it with `resolve`. If evidence is missing, [choose a follow-up tool](guides/projection.md#choosing-a-tool) and check the original text at both ends of each link.
2. To submit quoted findings, create a separate profile with `agent setup analyst --suggest`. Its `propose_finding` calls queue a draft.
3. Only a trusted reviewer should get `agent setup curator --role reviewer`. This role has no import, backup or restoration tools. Inspect `library_findings`, check both sources and confirm the ID and decision before calling `library_review`. Old profiles gain no approval rights.
4. Use a `--graph` reader to redraw the graph. After revisions, use `audit_evidence` for citations, `audit_report` for affected claims and `compare_edition` for a pinned edition.

See the [MCP workflow](guides/library.md) for concrete arguments and migration from the retired browser commands.

## Optional host pairing and login service

On Windows install from the 0.3.0 source directory with `python -m pip install ".[desktop]"`. Open `warpbeam --home LIB gui`. Paired readers can search, read and resolve references. Page reads and batch search require a fixed profile with those tools enabled. Agents should check `tools/list` on the active connection.

Select the executable launching MCP and up to 128 document IDs. For Node, also select the absolute entry script. Check the program paths before granting access. Register Codex or copy the generated configuration. Confirm login startup during pairing or enable it later on the host tab. The broker runs independently after the window closes. Existing pairings do not silently opt in.

### Per-user service

Windows uses Task Scheduler with the current user's interactive token. Linux uses systemd --user. On WSL the Linux user manager must start. Windows sign-in alone does not launch the distribution. Stopping WSL stops the broker.

```sh
warpbeam --home LIB service enable --capacity 32
warpbeam --home LIB service status
warpbeam --home LIB service restart
```

Use `start` to run without adding a login trigger. Use `stop` to preserve the trigger or `disable` to remove the service. Neither action revokes grants. Configure 1–256 sessions per library at installation, default 32. Remove and re-enable to change capacity. Keep the trusted Python installation and library in stable locations. Disable before moving them. Conflicting service definitions require manual review.

An owner can pass `--enable-service` to `agent setup NAME`. The existing profile remains a fixed grant and survives independent service setup failure. A separate pairing still requires consent. If the platform supervisor is unavailable, run `warpbeam --home LIB broker` in a separate owner terminal.

Replace CODEX_EXE, NODE_EXE and DSH_JS with absolute paths. Omit the final three options to disable delegation.

```sh
warpbeam --home LIB agent pair Codex --project lab --domain papers --doc A --doc B --host-exe CODEX_EXE --delegate-to DSH --delegate-exe NODE_EXE --delegate-script DSH_JS
warpbeam --home LIB agent pairs
warpbeam --home LIB agent pair-config ID --target Codex
```

The grant covers new revisions of the selected IDs for up to 30 days with a seven-day idle limit. Ten-minute leases renew on demand. A preapproved `library_grant_reader` handoff allows one document for up to 900 seconds. Generate a DSH patch with `agent dsh-patch PROFILE`. Children cannot delegate. Close a task with `library_revoke_reader`.

Preview the replacement list with `agent rescope ID --doc A --doc C`, then append `--confirm DIGEST`. Use `agent pause ID`, `agent resume ID` and `agent unpair ID`. Pause or rescope invalidates current sessions and children. Reconnect after resume. Remove obsolete host configuration separately. If cleanup_pending is set, retry unpair as the original owner.

See [security boundaries](../SECURITY.md). Re-pair after program updates. Existing unverified bindings require explicit replacement. The compatibility flag `--trust-local` omits process verification and requires a fully trusted environment.
