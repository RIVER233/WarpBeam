"""Resolve fixed-profile launch features from existing grants, never grant access."""
from dataclasses import dataclass

from . import graph_view, memory, ranges


@dataclass(frozen=True)
class LaunchOptions:
    graph: bool
    notebook: bool
    writable: bool
    continuous: bool

    @classmethod
    def read(cls, db, grant, *, continuous):
        policy = memory.policy(db, grant["id"])
        return cls(graph_view.enabled(db, grant), bool(policy), bool(policy and policy[1]), continuous)

    def flags(self):
        args = ["--discovery", "--retrieval"] if self.notebook else []
        if self.graph:
            args.append("--graph")
        if self.continuous:
            args.append("--continuous")
        return args

    def required(self):
        names = {"describe", "search", "resolve", "read", "list_documents", "audit_report"}
        if self.notebook:
            names.update(memory.NAMES if self.writable else memory.NAMES[:2])
        if self.graph:
            names.add("evidence_paths")
        if self.continuous:
            names.update(ranges.NAMES)
        return names
