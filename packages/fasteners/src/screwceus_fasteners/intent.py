"""Command intents: what a typed (later spoken) command asks to change on one body's fastener list."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .spec import FastenerSpec


class ItemQty(BaseModel):
    model_config = ConfigDict(frozen=True)

    spec: FastenerSpec
    # None only straight out of the grammar ("add m3x12"); `resolve_quantities` fills it before commit.
    quantity: int | None = Field(default=None, ge=0, le=10_000)


class AddOp(BaseModel):
    op: Literal["add"] = "add"
    items: list[ItemQty] = Field(min_length=1)


class SetOp(BaseModel):
    """Set the per-body quantity. Quantity 0 removes the line."""

    op: Literal["set"] = "set"
    items: list[ItemQty] = Field(min_length=1)


class RemoveOp(BaseModel):
    op: Literal["remove"] = "remove"
    specs: list[FastenerSpec] = Field(min_length=1)


class ClearOp(BaseModel):
    op: Literal["clear"] = "clear"


class UndoOp(BaseModel):
    op: Literal["undo"] = "undo"


Intent = Annotated[AddOp | SetOp | RemoveOp | ClearOp | UndoOp, Field(discriminator="op")]


def is_complete(intent: AddOp | SetOp | RemoveOp | ClearOp | UndoOp) -> bool:
    """True when every quantity is filled in, so the intent can be committed."""
    if isinstance(intent, AddOp):
        return all(item.quantity is not None and item.quantity >= 1 for item in intent.items)
    if isinstance(intent, SetOp):
        return all(item.quantity is not None for item in intent.items)
    return True


def describe(intent: AddOp | SetOp | RemoveOp | ClearOp | UndoOp) -> str:
    """Short chip text, e.g. '+3 M3×12 socket screw'."""
    if isinstance(intent, AddOp):
        return ", ".join(f"+{_qty(i.quantity)} {i.spec.label}" for i in intent.items)
    if isinstance(intent, SetOp):
        return ", ".join(f"{i.spec.label} → {_qty(i.quantity)}" for i in intent.items)
    if isinstance(intent, RemoveOp):
        return ", ".join(f"remove {s.label}" for s in intent.specs)
    if isinstance(intent, ClearOp):
        return "clear all fasteners on this body"
    return "undo last change"


def _qty(quantity: int | None) -> str:
    return "?" if quantity is None else str(quantity)
