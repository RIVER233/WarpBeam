# Grant an agent access

[Reference · 接口与架构](../README.md#reference) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

Start with [agent setup](../setup.md) for managed profiles. This guide covers direct grants.

See [the design decision](../decisions/006-access.md) for tradeoffs and tests.
The owner operates the local CLI. Agents use the HTTP or MCP tools through
a trusted launcher. Both transports deny access without a live bearer token.
The owner CLI retains full privileges even if WARPBEAM_TOKEN is set.

**Deployment boundary.** Keep the database, backups, CLI execution and process
environment under owner control. A client with arbitrary owner shell access
can bypass tool permissions. Use a separate OS account or sandbox without
access to the home or owner credentials for an untrusted agent. Run the
service on the trusted side. Use a separate home for documents that must
never be accessible together. By default a grant includes all current and future
documents in its source domain. Add one or more `--doc` options to restrict it
to exact IDs, for example `--domain lab --doc EF-204 --doc NOTE`. Up to 128
IDs are accepted. The list applies to reads, writes and later revisions.
Previously issued grants keep their scope until revoked or expired.
See [the release decision](../decisions/007-release-policy.md).

## 1. Issue one credential per client and domain

Run the following in a trusted owner shell after the demo. The example
captures the token without putting it on the command line. Disable shell
tracing and keep it out of transcripts, chat messages and repositories.

```sh
WARPBEAM_TOKEN=$(warpbeam access grant analyst --domain lab --ttl 1800 |
  python -c 'import json,sys; print(json.load(sys.stdin)["token"])')
warpbeam access list
```

Use this variable with the [HTTP example](interfaces.md#http) or export it
only into the intended MCP server process. The server reads a single HTTP
Authorization bearer header or the MCP server's WARPBEAM_TOKEN environment
variable. It never takes credentials or roles from tool arguments. In a
multi-client deployment use your launcher's secret injection facility.
Stop old dev4 servers before switching. Those processes still expose the
old unauthenticated interface.

The grant command returns the raw secret once on stdout. Only its SHA-256
digest is persisted. List shows grant IDs, labels, domains, roles, allowed
direct actions, expiry in Unix seconds and revocation flags. TTL defaults
to one hour and is bounded to 1–86400 seconds. Labels are informational.
Anyone holding the token can exercise its permissions until expiry or
revocation. Reissue and revoke to change privileges.

| Action | Reader | Manager | Owner CLI |
| --- | --- | --- | --- |
| Describe, search, read, resolve | Granted domain | Granted domain | All domains |
| Create new document | Denied | Review by default, optional direct | Yes |
| Replace text at expected revision | Denied | Review by default, optional direct | Yes |
| Withdraw at expected revision | Denied | Review required | Yes |
| Approve, reject, grant or revoke | Denied | Denied | Yes |
| Supply files and source manifests | Denied | Denied | Yes |

To grant management rights use the same secret capture procedure with
`warpbeam access grant curator --domain lab --role manager --ttl 900`.
Add `--direct create` for an importer that can append documents on its own.
Add `--direct update` separately only if complete replacement of any current
text document in the grant is acceptable. Direct writes have no undo
history. Use owner review for valuable originals. Use dedicated domains
for agent-managed documents to avoid conflicting with upstream revisions.

## 2. Submit a change

The HTTP route suffix and MCP tool name are identical. Examples below
are successive operations assuming each previous one has been applied.

| Operation | JSON arguments |
| --- | --- |
| create | `{"doc_id":"NOTE","text":"First note"}` |
| update | `{"doc_id":"NOTE","expected_revision":1,"text":"Second note"}` |
| withdraw | `{"doc_id":"NOTE","expected_revision":2}` |

The server assigns the domain and next revision. Text is UTF-8 up to
32768 bytes within the transport frame limit. Creation requires an unused
ID. Replacement accepts current plain text only. A withdrawal removes the
current payload and searchable passages, keeps a tombstone and invalidates
old references. It does not guarantee forensic erasure, remove backups or
recall returned text. Agents cannot resurrect a tombstone.

HTTP 202 or MCP status pending means the document has not changed. Retain
the request ID. Direct success reports applied and HTTP 200. A conflict
returns 409. Identical pending retries under one grant reuse the request ID.
Different grants produce independent requests. Once one succeeds, competing
requests for that document and revision become conflicts. The queue holds up
to 50 pending requests per grant. Missing, expired or revoked credentials
return 401, permission failures 403, invalid arguments 422 and a full queue
429. MCP reports tool failures with isError.

## 3. Review from the owner shell

```sh
warpbeam access pending
warpbeam access history
warpbeam access audit
warpbeam access inspect "$REQUEST_ID"
warpbeam source status lab NOTE
warpbeam access approve "$REQUEST_ID"
# Or decline a pending request
warpbeam access reject "$REQUEST_ID"
warpbeam access revoke "$GRANT_ID"
```

Use IDs from the history and grant list. For a new ID, source status should
report missing. Check the grant, domain, target, base revision, action and
entire replacement text. Treat proposed text as untrusted data. Run only
one decision per request. Approval executes the stored change immediately.
Rejection or revocation clears the staged text. Expiry blocks approval,
and the next queue reconciliation clears expired text. History retains
decision metadata and hashes. It is local and owner-editable.

Revocation applies to subsequent requests on existing sessions. A read
already admitted on a database snapshot can complete. A write rechecks
permission under the writer lock. Before serving a restored backup, revoke
old grants carried by the backup and review its pending requests.
