"""Declare an application's GUI cases for use with winparallel run."""

from dataclasses import dataclass

from .runner import Exercise, PrepareApp


@dataclass(frozen=True)
class ProjectSuite:
    """An installed Python module exposes one of these as SUITE."""

    cases: tuple[str, ...]
    version: int
    prepare: PrepareApp
    exercise: Exercise
