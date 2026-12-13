from typing import Literal

from pydantic import BaseModel, Field, model_validator


class Case(BaseModel):
    id: str = Field(min_length=1, max_length=100)
    question: str = Field(min_length=1, max_length=10000)
    answer: str = Field(max_length=20000)
    reference: str = Field(min_length=1, max_length=10000)
    module: str = Field(min_length=1, max_length=100)
    level: Literal['recall', 'application', 'analysis']


class Timing(BaseModel):
    task: str = Field(min_length=1, max_length=100)
    participant: str = Field(min_length=1, max_length=100)
    manualSeconds: float = Field(gt=0, le=86400)
    saarthiSeconds: float = Field(gt=0, le=86400)


class CodeCase(BaseModel):
    id: str
    passed: bool
    evidence: str = Field(min_length=1, max_length=10000)


class Run(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    commit: str = Field(min_length=7, max_length=64)
    dataset: str = Field(min_length=1, max_length=200)
    model: str = Field(min_length=1, max_length=200)
    protocol: str = Field(default='', max_length=10000)
    regression: dict = Field(default_factory=dict)
    cases: list[Case] = Field(default_factory=list, max_length=50)
    timings: list[Timing] = Field(default_factory=list, max_length=100)
    codeCases: list[CodeCase] = Field(default_factory=list, max_length=30)

    @model_validator(mode='after')
    def unique_cases(self):
        if len({c.id for c in self.cases}) != len(self.cases):
            raise ValueError('Duplicate case IDs')
        if len({(t.task, t.participant) for t in self.timings}) != len(self.timings):
            raise ValueError('Duplicate task/participant timing')
        if len({c.id for c in self.codeCases}) != len(self.codeCases):
            raise ValueError('Duplicate coding exercise ID')
        if len(self.cases) == 50:
            from collections import Counter
            if Counter(c.level for c in self.cases) != {'recall': 10, 'application': 25, 'analysis': 15} or len({c.module for c in self.cases}) != 3:
                raise ValueError('Acceptance set requires three modules and 10 recall, 25 application, 15 analysis cases')
        return self


class Review(BaseModel):
    verdict: Literal["correct", "partial", "incorrect"]


class Adjudication(Review):
    rationale: str = Field(min_length=1, max_length=2000)
