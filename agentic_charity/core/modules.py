"""Module contract.

A module is a package under agentic_charity.modules exposing MODULE. Modules talk to
each other through the event bus, so any optional one can be switched off.
"""
from collections import defaultdict
from dataclasses import dataclass, field
from importlib import import_module
from typing import Callable

from fastapi import APIRouter


@dataclass
class Module:
    name: str
    router: APIRouter
    requires: list[str] = field(default_factory=list)
    # event name -> handler(ctx, db, **payload)
    handlers: dict[str, Callable] = field(default_factory=dict)


class Context:
    def __init__(self, settings, sessions, modules: list[Module], ledger_key=None):
        self.settings = settings
        self.sessions = sessions
        self.enabled = {m.name for m in modules}
        self.ledger_key = ledger_key
        self._handlers = defaultdict(list)
        for module in modules:
            for event, handler in module.handlers.items():
                self._handlers[event].append(handler)

    def emit(self, event: str, db, **payload) -> None:
        """Runs handlers in the caller's transaction."""
        for handler in self._handlers[event]:
            handler(self, db, **payload)


def load_modules(names: list[str]) -> list[Module]:
    modules = [import_module(f"agentic_charity.modules.{name}").MODULE for name in names]
    for module in modules:
        missing = set(module.requires) - set(names)
        if missing:
            raise ValueError(f"Module '{module.name}' requires: {', '.join(sorted(missing))}")
    return modules
