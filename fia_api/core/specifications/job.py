"""
Module defining specifications for querying Job entities within the FIA API.

It includes the JobSpecification class, which facilitates the construction of complex queries
for fetching Job entities based on various criteria such as instrument name, experiment number,
and ordering preferences.
"""

# The limit and offsets in specifications will incorrectly flag as unused. They are used when they are intercepted by
# the paginate decorator
from __future__ import annotations

from typing import Literal

from sqlalchemy import and_, or_

from fia_api.core.auth.experiments import get_experiments_for_user_number
from fia_api.core.models import Instrument, Job, JobOwner, JobType, Run
from fia_api.core.specifications.base import Specification, apply_ordering, paginate

JobOrderField = Literal["start", "end", "state", "id", "outputs"]
RunOrderField = Literal["run_start", "run_end", "experiment_number", "experiment_title", "filename"]
JointRunJobOrderField = RunOrderField | JobOrderField


class JobSpecification(Specification[Job]):
    """
    A specification class for constructing queries to fetch Job entities.

    This class supports filtering and ordering of jobs based on attributes of both
    the Job and Run entities, including support for joint attributes.
    """

    @property
    def model(self) -> type[Job]:
        return Job

    def _apply_ordering(self, order_by: JointRunJobOrderField, order_direction: Literal["asc", "desc"]) -> None:
        match order_by:
            case "filename":
                self.value = (
                    self.value.order_by(Run.filename.desc())
                    if order_direction == "desc"
                    else self.value.order_by(Run.filename.asc())
                )
            case "run_start":
                self.value = (
                    self.value.order_by(Run.run_start.desc())
                    if order_direction == "desc"
                    else self.value.order_by(Run.run_start.asc())
                )
            case "run_end":
                self.value = (
                    self.value.order_by(Run.run_end.desc())
                    if order_direction == "desc"
                    else self.value.order_by(Run.run_end.asc())
                )
            case "experiment_number":
                self.value = (
                    self.value.order_by(JobOwner.experiment_number.desc())
                    if order_direction == "desc"
                    else self.value.order_by(JobOwner.experiment_number.asc())
                )
            case "experiment_title":
                self.value = (
                    self.value.order_by(Run.title.desc())
                    if order_direction == "desc"
                    else self.value.order_by(Run.title.asc())
                )
            case _:
                self.value = apply_ordering(self.value, self.model, order_by, order_direction)

    @paginate
    def by_experiment_numbers(
        self,
        experiment_numbers: list[int],
        limit: int | None = None,
        offset: int | None = None,
        order_by: JointRunJobOrderField = "id",
        order_direction: Literal["asc", "desc"] = "desc",
        *,
        fast_start_owner: int | None = None,
    ) -> JobSpecification:
        """
        Filter jobs by the given experiment numbers and applies ordering, limit, and offset to the query
        :param experiment_numbers: The experiment numbers linked to the jobs
        :param fast_start_owner: Include fast-start jobs owned by this user, including jobs without a run.
        :param limit: The maximum number of jobs to return. None indicates no limit.
        :param offset: The number of jobs to skip before starting to return the results. None for no offset.
        :param order_by: The attribute to order the jobs by. Can be attributes of Job or Run entities.
        :param order_direction: The direction to order the jobs, either 'asc' for ascending or 'desc' for
        descending.
        :return: An instance of JobSpecification with the applied filters and ordering.
        """
        if fast_start_owner is None:
            self.all(order_by=order_by, order_direction=order_direction)
            self.value = self.value.where(JobOwner.experiment_number.in_(experiment_numbers))
        else:
            self.all(order_by=order_by, order_direction=order_direction, include_without_run=True)
            self.value = self.value.where(
                or_(
                    JobOwner.experiment_number.in_(experiment_numbers),
                    and_(Job.job_type == JobType.FAST_START, Job.owner.has(user_number=fast_start_owner)),
                )
            )

        return self

    @paginate
    def by_instruments(
        self,
        instruments: list[str],
        limit: int | None = None,
        offset: int | None = None,
        order_by: JointRunJobOrderField = "id",
        order_direction: Literal["asc", "desc"] = "desc",
        user_number: int | None = None,
    ) -> JobSpecification:
        """
        Filter jobs by the given instruments and applies ordering, limit, and offset to the query
        :param instruments: The instruments linked to the jobs
        :param limit: The maximum number of jobs to return. None indicates no limit.
        :param offset: The number of jobs to skip before starting to return the results. None for no offset.
        :param order_by: The attribute to order the jobs by. Can be attributes of Job or Run entities.
        :param order_direction: The direction to order the jobs, either 'asc' for ascending or 'desc' for descending.
        :param user_number: The user number of the requested jobs, only those for that user will be returned
        :return: An instance of JobSpecification with the applied filters and ordering.
        """
        if user_number:
            experiment_numbers = get_experiments_for_user_number(user_number)
            self.value = (
                self.value.join(Run, onclause=Job.run)
                .join(JobOwner, onclause=Run.owner)
                .join(Instrument, onclause=Run.instrument)
                .where(
                    and_(
                        Instrument.instrument_name.in_(instruments),
                        or_(JobOwner.user_number == user_number, JobOwner.experiment_number.in_(experiment_numbers)),
                    )
                )
            )
        else:
            self.value = (
                self.value.join(Run, onclause=Job.run)
                .join(JobOwner, onclause=Run.owner)
                .join(Instrument, onclause=Run.instrument)
                .where(Instrument.instrument_name.in_(instruments))
            )

        self._apply_ordering(order_by, order_direction)

        return self

    @paginate
    def all(
        self,
        limit: int | None = None,
        offset: int | None = None,
        order_by: JointRunJobOrderField = "id",
        order_direction: Literal["asc", "desc"] = "desc",
        include_without_run: bool = False,
    ) -> JobSpecification:
        """
        Fetch all jobs and applies ordering, limit, and offset to the query.

        :param limit: The maximum number of jobs to return. None indicates no limit.
        :param offset: The number of jobs to skip before starting to return the results. None for no offset.
        :param order_by: The attribute to order the jobs by. Can be attributes of Job or Run entities.
        :param order_direction: The direction to order the jobs, either 'asc' for ascending or 'desc' for descending.
        :param include_without_run: Whether to outer-join Run/JobOwner/Instrument so jobs without a Run are included.
        :return: An instance of JobSpecification with the applied filters and ordering.
        """
        if include_without_run:
            self.value = (
                self.value.outerjoin(Run, onclause=Job.run)
                .outerjoin(JobOwner, onclause=Run.owner)
                .outerjoin(Instrument, onclause=Run.instrument)
            )
        else:
            self.value = (
                self.value.join(Run, onclause=Job.run)
                .join(JobOwner, onclause=Run.owner)
                .join(Instrument, onclause=Run.instrument)
            )
        self._apply_ordering(order_by, order_direction)

        return self
