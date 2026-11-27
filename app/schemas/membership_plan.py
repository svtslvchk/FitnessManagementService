from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field
from pydantic.json_schema import SkipJsonSchema


def _validate_text(value: str) -> str:
    if "\x00" in value:
        raise ValueError("Text cannot contain null characters")
    return value


def _strip_name(value: object) -> object:
    return value.strip() if isinstance(value, str) else value


def _reject_null(value: object) -> object:
    if value is None:
        raise ValueError("Only description can be null")
    return value


def _omitted() -> None:
    return None


def _price_to_cents(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"))


PlanName = Annotated[
    str, Field(min_length=1, max_length=120), BeforeValidator(_strip_name),
    AfterValidator(_validate_text),
]
PlanDescription = Annotated[str, AfterValidator(_validate_text)]
PositiveInt = Annotated[int, Field(gt=0, le=2_147_483_647, strict=True)]
NonNegativeInt = Annotated[int, Field(ge=0, le=2_147_483_647, strict=True)]
PlanPrice = Annotated[
    Decimal, Field(gt=0, max_digits=12, decimal_places=2), AfterValidator(_price_to_cents),
]
PriceBound = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]
PlanSortField = Literal["id", "name", "price", "duration_days", "visit_limit"]
PlanSortOrder = Literal["asc", "desc"]


class MembershipPlanCreateSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: PlanName
    description: PlanDescription | None = None
    duration_days: PositiveInt
    visit_limit: PositiveInt
    freeze_days_limit: NonNegativeInt = 0
    price: PlanPrice


class MembershipPlanUpdateSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[PlanName | SkipJsonSchema[None], BeforeValidator(_reject_null)] = Field(
        default_factory=_omitted
    )
    description: PlanDescription | None = None
    duration_days: Annotated[
        PositiveInt | SkipJsonSchema[None], BeforeValidator(_reject_null)
    ] = Field(default_factory=_omitted)
    visit_limit: Annotated[
        PositiveInt | SkipJsonSchema[None], BeforeValidator(_reject_null)
    ] = Field(default_factory=_omitted)
    freeze_days_limit: Annotated[
        NonNegativeInt | SkipJsonSchema[None], BeforeValidator(_reject_null)
    ] = Field(default_factory=_omitted)
    price: Annotated[PlanPrice | SkipJsonSchema[None], BeforeValidator(_reject_null)] = Field(
        default_factory=_omitted
    )


class MembershipPlanStatusSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_active: bool = Field(strict=True)


class MembershipPlanReadSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None
    duration_days: int
    visit_limit: int
    freeze_days_limit: int
    price: Decimal
    is_active: bool


class MembershipPlanListSchema(BaseModel):
    items: list[MembershipPlanReadSchema]
    total: int
    limit: int
    offset: int


class PlanPriceHistoryReadSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    plan_id: int
    old_price: Decimal
    new_price: Decimal
    changed_by: UUID | None
    changed_at: datetime


class PlanPriceHistoryListSchema(BaseModel):
    items: list[PlanPriceHistoryReadSchema]
    total: int
    limit: int
    offset: int
