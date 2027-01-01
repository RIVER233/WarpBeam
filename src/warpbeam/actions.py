"""Small, non-executing diagnostics for clients running read-only search loops."""


def query_issue(query, *, max_chars=256):
    if not isinstance(query, str) or not query.strip():
        return "missing_query"
    if len(query) > max_chars or "\x00" in query:
        return "invalid_query"
    return None


class SearchFeedback:
    """Validate a tool/query action and offer one correction within the caller's budget.

    Call this after handling any final answer. No raw actions, prompts or queries
    are retained. Never select a tool or reinterpret an unknown operation.
    """
    def __init__(self):
        self.retried = False

    def check(self, action, allowed, *, remaining, max_chars=256):
        if not isinstance(action, dict):
            reason = "invalid_object"
        elif not isinstance(action.get("tool"), str):
            reason = "missing_tool"
        elif action["tool"] not in allowed:
            reason = "unknown_tool"
        else:
            reason = query_issue(action.get("query"), max_chars=max_chars)
        if not reason:
            return None
        retry = remaining > 0 and not self.retried
        if retry:
            self.retried = True
        return dict(reason=reason, retry=retry,
                    hint="Use one allowed tool and a nonempty query, or submit a final answer.")
