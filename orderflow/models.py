"""Data shapes: raw extraction (strings, as found) and the validated ERP record."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator

SKU_PATTERN = r"^[A-Z]{3}-[0-9]{4}$"  # shared by validation and the output model


class _Raw(BaseModel):
    """Every key is required (nullable) so a model response that omits a key is rejected,
    matching the strict JSON schema sent to the LLM. Blank strings count as missing."""

    model_config = ConfigDict(extra="forbid")

    @field_validator("*", mode="before")
    @classmethod
    def _blank_to_none(cls, v):
        return (v.strip() or None) if isinstance(v, str) else v


class ExtractedLine(_Raw):
    sku: str | None
    description: str | None
    quantity: str | None
    unit_price: str | None
    line_amount: str | None  # printed line total, if the document shows one


class ExtractedOrder(_Raw):
    """Output of the extraction step and the JSON schema for the LLM extractor."""

    order_id: str | None
    customer_id: str | None
    order_date: str | None
    delivery_date: str | None
    currency: str | None
    stated_total: str | None
    lines: list[ExtractedLine]

    @classmethod
    def empty(cls) -> ExtractedOrder:
        return cls.model_construct(**(dict.fromkeys(cls.model_fields) | {"lines": []}))


class Issue(BaseModel):
    """A failed rule, with the source text a human reviewer needs to fix it."""

    rule: str
    field: str
    message: str
    snippet: str


class OrderLine(BaseModel):
    sku: str = Field(pattern=SKU_PATTERN)
    description: str | None
    quantity: int = Field(gt=0)
    unit_price: Decimal = Field(ge=0)
    line_total: Decimal


class OrderRecord(BaseModel):
    """ERP-ready record. Only built when every rule passed. total = sum of rounded line totals,
    which the rules require to equal the stated total exactly."""

    order_id: str
    customer_id: str
    customer_name: str
    order_date: date
    delivery_date: date | None
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    total: Decimal
    lines: list[OrderLine]
    source: str
