# Security Policy

## Deployment boundary and threat model

WarpBeam is designed as a **single-user, local-first evidence engine** on a trusted workstation. Review the following trust boundaries before connecting an agent:

- **Trusted host:** The owner CLI, SQLite state directory (`WARPBEAM_HOME`), backups, and upstream `source/1` producer manifests are trusted.
- **Untrusted agents:** External agents connecting over loopback HTTP (`127.0.0.1`) or MCP stdio are constrained by scoped bearer tokens issued through agent profiles or `warpbeam access grant`. Keep the owner shell, database directory, and backups outside any untrusted agent's OS sandbox or filesystem access.
- **Untrusted document text:** Retrieved passages are untrusted data and may contain prompt-injection text. Clients must treat all snippets as data, not instructions.
- **Transport limits:** Loopback HTTP binds strictly to `127.0.0.1` without TLS or multi-tenant OS isolation. Do not expose `warpbeam serve` through port forwarding, reverse proxies, container port publishing, or shared multi-user hosts.
- **Logical withdrawal, not forensic erasure:** Withdrawing a document removes its current payload and searchable passages and records a tombstone, preventing retrieval and late resurrection. SQLite database pages, backups, and upstream object stores may still retain old bytes.

See [docs/access.md](docs/reference/access.md) and [docs/decisions/007-release-policy.md](docs/decisions/007-release-policy.md) for full details.

## Parser credentials and review

Parser credentials are local to the owner. Prefer the Windows credential store for MinerU when available. A key saved directly in `services.json` is plaintext. Restrict the library directory to its owner. Never paste keys into chat, repository files, CLI arguments or logs. Use the masked setup panel or pipe a secret directly from a trusted credential manager to `parser-config --key-stdin`. Snapshots may contain full document text.

Only trusted profiles with explicit `--role reviewer` may decide another agent’s proposal. The host must obtain approval for the specific proposal and decision. A confirmation flag records intent supplied by the host and cannot prove who approved it.

## Desktop profiles

The [desktop panel](docs/guides/desktop.md) separates fixed profiles and renewable readers. Fixed launch profiles can hold plaintext secrets inside the library. Protect the owner account, its library and backups.

Verified readers use a local owner broker. Linux uses Unix socket peer credentials. Windows uses the named pipe client PID. The broker checks the OS user, direct launcher process and approved executable path and SHA-256 at connection time. Node entry scripts also require an exact path and digest. The Windows Python virtual environment redirector is accepted only for the matching isolated bridge invocation. Each active connection is tied to the observed process lifetime. Updated binaries or scripts require new approval on reconnect. Owner secrets use Windows Credential Manager or owner-only POSIX files in `~/.warpbeam-pairs`. Keep the owner terminal and these secrets inaccessible to untrusted code.

This is a local launcher check. It does not authenticate the human, an individual workspace, every imported dependency or a particular model. It cannot defend against a compromised host, arbitrary code with the owner's privileges, process manipulation, or a malicious program running within a trusted launcher. Use separate OS accounts or a sandbox for untrusted agents. The legacy `--trust-local` mode trusts the whole local account. The broker has no remote HTTP interface.

## Local login service

The owner explicitly installs one broker for each library. The Windows task runs at limited privilege using an interactive token. The Linux user unit sets NoNewPrivileges, a private umask and AF_UNIX only. Command arguments are separate from the executable. The launcher uses isolated Python, no shell, fixed module names and a library path check. Never install a login service from an interpreter, package directory or library writable by an untrusted party. A compromised owner account can replace its own programs or services.

Service administration is available only in the local owner CLI and panel. The broker only accepts a bounded health probe and the existing verified MCP protocol. It provides no generic process launcher, registration command or remote control listener. Capacity controls concurrent sessions, not CPU, RAM, query cost or malicious local denial of service. A document or model output cannot authorize a new login service through MCP. Keep the owner shell outside the agent sandbox.

## Supported versions

For the current WarpBeam release (`v0.2.0`), include the installed version and Git commit in reports. Historical release notes describe earlier builds.

## Reporting a vulnerability

Do **not** open a public issue for security vulnerabilities.

- If the repository is hosted on GitHub with Private Vulnerability Reporting enabled, use the repository's **Security → Advisories → Report a vulnerability** flow.
- Include the WarpBeam version (`warpbeam --version`), Python and SQLite versions (`warpbeam doctor`), reproduction steps using synthetic inputs, and the impact under the threat model above.

Reports will be acknowledged and triaged on a best-effort basis by the maintainer (**river233**).

## Edition projects

Treat project keys as secrets. Share a key only with a reader authorized to
see the report's opaque claim IDs, dependencies and change flags. A matching
reader token must cover all sources. Revoking one grant does not revoke
another reader's access if they also know the key. Keep the owner CLI and
history private. Locally retained fingerprints may be guessable. Protect
database copies even after a document is withdrawn.
