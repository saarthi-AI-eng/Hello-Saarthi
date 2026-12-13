"""Write contracts for the course syllabus and student checkoffs."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, model_validator

ActivityKind = Literal["reading", "video", "quiz", "assignment"]
ResourceId = Annotated[int, Field(strict=True, ge=1, le=2147483647)]


class SyllabusActivityInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: ActivityKind
    resourceId: ResourceId
    required: StrictBool


class SyllabusUnitInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: ResourceId | None = None
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    description: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1500)] = ""
    activities: list[SyllabusActivityInput] = Field(max_length=200)


class SyllabusInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(strict=True, ge=0, le=2147483646)
    units: list[SyllabusUnitInput] = Field(max_length=30)

    @model_validator(mode="after")
    def unique_links(self):
        ids = [unit.id for unit in self.units if unit.id is not None]
        if len(ids) != len(set(ids)):
            raise ValueError("Each saved unit can appear only once.")
        links = [(item.kind, item.resourceId) for unit in self.units for item in unit.activities]
        if len(links) > 200:
            raise ValueError("A syllabus can contain up to 200 activities.")
        if len(links) != len(set(links)):
            raise ValueError("Each course activity can appear only once in the syllabus.")
        return self


class SyllabusCheckoffInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    completed: StrictBool
