"""Data shapes: raw extraction (strings, as found) and the validated ERP record."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class ExtractedLine(BaseModel):
    """One order line as found in the document. Values stay raw strings; validation parses them."""

    model_config = ConfigDict(extra="forbid")
    sku: str | None = None
    description: str | None = None
    quantity: str | None = None
    unit_price: str | None = None


class ExtractedOrder(BaseModel):
    """Output of the extraction step. Also used as the JSON schema for the LLM extractor."""

    model_config = ConfigDict(extra="forbid")
    order_id: str | None = None
    customer_id: str | None = None
    order_date: str | None = None
    delivery_date: str | None = None
    currency: str | None = None
    stated_total: str | None = None
    lines: list[ExtractedLine] = Field(default_factory=list)


class Issue(BaseModel):
    """A failed rule, with the source text a human reviewer needs to fix it."""

    rule: str
    field: str
    message: str
    snippet: str


class OrderLine(BaseModel):
    sku: str = Field(pattern=r"^[A-Z]{3}-\d{4}$")
    description: str | None
    quantity: int = Field(gt=0)
    unit_price: Decimal = Field(ge=0)
    line_total: Decimal


class OrderRecord(BaseModel):
    """ERP-ready record. Only built when every rule passed."""

    order_id: str
    customer_id: str
    customer_name: str
    order_date: date
    delivery_date: date | None
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    total: Decimal
    lines: list[OrderLine]
    source: str
