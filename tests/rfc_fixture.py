"""Public RFC excerpts for scoped graph regressions."""
from warpbeam import graph


def seed(library):
    """Seed the disposable demo with verbatim IETF RFC excerpts (BCP 78 attributed).

    - RFC6749-oauth2.txt: OAuth 2.0 Authorization Framework (defines Access Token)
    - RFC6750-bearer.txt: Bearer Token Usage (does NOT require proof-of-possession over TLS)
    - RFC9700-security-bcp.txt: OAuth 2.0 Security BCP (DPoP USES proof-of-possession)
    - RFC9110-http-token.txt: HTTP Semantics homonym trap (HTTP syntax token != OAuth access token)
    """
    bridge_def = "The OAuth 2.0 Authorization Framework"
    docs = [
        (
            "RFC6749-oauth2.txt",
            "The OAuth 2.0 Authorization Framework [RFC6749]: "
            "The client requests an access token by authenticating with the authorization server and presenting the authorization grant. "
            "Access tokens are credentials used to access protected resources.",
            dict(
                left="Authorization Grant",
                right="Access Token",
                kind="estimates",
                side="right",
                quote="The client requests an access token by authenticating with the authorization server and presenting the authorization grant.",
                definition=bridge_def,
                condition="",
                stance="neutral",
            ),
        ),
        (
            "RFC6750-bearer.txt",
            "The OAuth 2.0 Authorization Framework: Bearer Token Usage [RFC6750] (for [RFC6749] access tokens). "
            "Using a bearer token does not require a bearer to prove possession of cryptographic key material (proof-of-possession). "
            "This specification defines the use of bearer tokens over HTTP/1.1 [RFC2616] using Transport Layer Security (TLS) [RFC5246] to access protected resources.",
            dict(
                left="Access Token",
                right="Proof-of-Possession",
                kind="association",
                side="left",
                quote="Using a bearer token does not require a bearer to prove possession of cryptographic key material (proof-of-possession).",
                definition=bridge_def,
                condition="Transport Layer Security (TLS)",
                stance="not_observed",
            ),
        ),
        (
            "RFC9700-security-bcp.txt",
            "Best Current Practice for OAuth 2.0 Security [RFC9700] updating The OAuth 2.0 Authorization Framework [RFC6749]: "
            "DPoP outlines an application-level mechanism for sender-constraining access and refresh tokens. "
            "It uses proof-of-possession based on a public/private key pair and application-level signing.",
            dict(
                left="Access Token",
                right="Proof-of-Possession",
                kind="association",
                side="left",
                quote="It uses proof-of-possession based on a public/private key pair and application-level signing.",
                definition=bridge_def,
                condition="sender-constraining access and refresh tokens",
                stance="observed",
            ),
        ),
        (
            "RFC9110-http-token.txt",
            "HTTP Semantics [RFC9110]: Tokens are short textual identifiers that do not include whitespace or delimiters. "
            "Syntax: token = 1*tchar.",
            dict(
                left="Access Token",
                right="Proof-of-Possession",
                kind="association",
                side="left",
                quote="Tokens are short textual identifiers that do not include whitespace or delimiters.",
                definition="Tokens are short textual identifiers",
                condition="HTTP Semantics",
                stance="not_observed",
            ),
        ),
    ]
    for fname, body, _spec in docs:
        (library.inbox.folder / fname).write_text(body, encoding="utf-8")
    items = library.dispatch({"action": "scan"})
    library.dispatch({"action": "publish", "tickets": [i["ticket"] for i in items]})
    specs = {fname: spec for fname, _body, spec in docs}
    for doc in library.state()["docs"]:
        spec = specs[doc["title"]]
        row = library.dispatch(dict(action="passages", doc=doc["id"]))[0]
        edge = library.propose(dict(ref=row["ref"], author="fixture", **spec))
        graph.review(library.home, edge["id"], "fixture-review", "accepted")
