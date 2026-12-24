from __future__ import annotations

import functools
import json
import logging
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any, Concatenate, ParamSpec, TypeVar, cast

import requests
from pika.adapters.blocking_connection import BlockingConnection  # type: ignore[import-untyped]
from pika.connection import ConnectionParameters  # type: ignore[import-untyped]
from pika.credentials import PlainCredentials  # type: ignore[import-untyped]
from sqlalchemy.orm import Session

from fia_api.core.exceptions import JobRequestError, LLSPSubmissionFailureError, MissingRecordError
from fia_api.core.models import Job, JobOwner, JobType, Script, State
from fia_api.core.repositories import Repo
from fia_api.core.specifications.job import JobSpecification
from fia_api.core.specifications.job_owner import JobOwnerSpecification
from fia_api.core.specifications.script import ScriptSpecification
from fia_api.core.utility import find_file_in_archive, hash_script
from fia_api.scripts.transforms.imat_transforms import script_is_ngem

logger = logging.getLogger(__name__)


P = ParamSpec("P")
R = TypeVar("R")


def _rerun_inputs(original_job: Job, script: str) -> dict[str, Any]:
    """
    Work out the inputs to record against a rerun job.

    A rerun arrives with a script that is already configured, so an IMAT nGEM rerun can only be told
    apart from a reconstruction by reading the flag back out of that script. The flag has to be
    recovered because jobcreator uses it to give the job the nGEM mount, the Mantid runner and ordinary
    nodes instead of IMAT's imaging mount and the GPU workers.

    :param original_job: The job that is being rerun.
    :param script: The script the rerun will execute.
    :return: The inputs to store on the new job, empty for everything but an nGEM run.
    """
    if original_job.run is None or original_job.run.instrument is None:
        return {}
    instrument = original_job.run.instrument.instrument_name
    if instrument and instrument.lower() == "imat" and script_is_ngem(script):
        logger.info("Script of rerun job %s is set up for nGEM", original_job.id)
        return {"ngem": "true", "recon": "false"}
    return {}


def require_owner(func: Callable[Concatenate[JobMaker, P], R]) -> Callable[Concatenate[JobMaker, P], R]:
    """
    Decorator to ensure that either a user_number or experiment_number is provided to the function. if not, raise a
    JobRequestError
    :param func: The function to wrap
    :return: The wrapped function
    """

    @functools.wraps(func)
    def wrapper(self: JobMaker, *args: P.args, **kwargs: P.kwargs) -> R:
        if kwargs.get("user_number") is None and kwargs.get("experiment_number") is None:
            raise JobRequestError("Something needs to own the job, either experiment_number or user_number.")
        return func(self, *args, **kwargs)

    return cast("Callable[Concatenate[JobMaker, P], R]", wrapper)


class JobMaker:
    def __init__(
        self,
        queue_host: str,
        username: str,
        password: str,
        queue_name: str,
        db: Session,
    ) -> None:
        credentials = PlainCredentials(username=username, password=password)
        session = db
        self._job_repo: Repo[Job] = Repo(session)
        self._owner_repo: Repo[JobOwner] = Repo(session)
        self._script_repo: Repo[Script] = Repo(session)
        self.connection_parameters = ConnectionParameters(queue_host, 5672, credentials=credentials)
        self.queue_name = queue_name
        self.connection = None
        self.channel = None

    def _connect_to_broker(self, queue_name: str | None = None) -> None:
        """
        Use this to connect to the broker
        :return: None
        """
        queue_name = queue_name or self.queue_name
        self.connection = BlockingConnection(self.connection_parameters)
        self.channel = self.connection.channel()  # type: ignore[attr-defined]
        self.channel.exchange_declare(  # type: ignore[attr-defined]
            queue_name,
            exchange_type="direct",
            durable=True,
        )
        self.channel.queue_declare(  # type: ignore[attr-defined]
            queue_name,
            durable=True,
            arguments={"x-queue-type": "quorum"},
        )
        self.channel.queue_bind(queue_name, queue_name, routing_key="")  # type: ignore[attr-defined]

    def _publish(self, message: str, queue_name: str) -> None:
        # This method allows us to publish to a different queue
        self._connect_to_broker(queue_name)
        # Assuming channel is set in _connect_to_broker()
        self.channel.basic_publish(exchange=queue_name, routing_key="", body=message)  # type: ignore

    def _send_message(self, message: str) -> None:
        self._connect_to_broker()
        # Assuming channel is set in _connect_to_broker()
        self.channel.basic_publish(exchange=self.queue_name, routing_key="", body=message)  # type: ignore

    @require_owner
    def create_rerun_job(
        self,
        job_id: int,
        runner_image: str,
        script: str,
        experiment_number: int | None = None,
        user_number: int | None = None,
    ) -> int:
        """
        Submit a rerun job to the scheduled job queue in the message broker. Default to using experiment_number over
        user_number.
        :param job_id: The id of the job to be reran
        :param runner_image: The image used as a runner on the cluster
        :param script: The script to be used in the runner
        :param experiment_number: the experiment number of the owner
        :param user_number: the user number of the owner
        :return: created job id
        """
        original_job = self._job_repo.find_one(JobSpecification().by_id(job_id))
        if original_job is None:
            raise JobRequestError("Cannot rerun job that does not exist.")

        job_owner = self._get_or_create_job_owner(experiment_number, user_number)

        script_object = self._get_or_create_script(script)

        inputs = _rerun_inputs(original_job, script)

        rerun_job = Job(
            owner_id=job_owner.id,
            job_type=JobType.RERUN,
            runner_image=runner_image,
            script=script_object,
            state=State.NOT_STARTED,
            instrument_id=original_job.instrument_id,
            inputs=inputs,
            run=original_job.run,
        )

        rerun_job = self._job_repo.add_one(rerun_job)

        instrument = None
        rb_number = 0
        filename = None
        if rerun_job.run:
            filename = rerun_job.run.filename
            instrument = rerun_job.run.instrument.instrument_name
            if rerun_job.run.owner and rerun_job.run.owner.experiment_number:
                rb_number = rerun_job.run.owner.experiment_number

        if instrument is None or filename is None:
            raise JobRequestError("Cannot create rerun job with missing run information.")

        json_dict: dict[str, Any] = {
            "filename": Path(filename).stem,
            "job_type": "rerun",
            "instrument": instrument,
            "rb_number": rb_number,
            "job_id": rerun_job.id,
            "runner_image": runner_image,
            "script": script,
            "additional_values": inputs,
        }
        self._send_message(json.dumps(json_dict))
        return rerun_job.id

    def _get_or_create_job_owner(self, experiment_number: int | None, user_number: int | None) -> JobOwner:
        job_owner = self._owner_repo.find_one(
            JobOwnerSpecification().by_values(experiment_number=experiment_number, user_number=user_number)
        )
        if job_owner is None:
            job_owner = JobOwner(experiment_number=experiment_number, user_number=user_number)
        return job_owner

    def resubmit_job_to_watched_files(
        self,
        job_id: int,
    ) -> int:
        """
        Resubmit a job to the watched-files queue. It will extract the job_id from and its run from the db,
        extract the run.filename, resolve that filename to its full path in the instrument archive (or the
        IMAT mount for IMAT), and then submit this path to the watched-files queue with the same job_id.
        :param job_id: The id of the job to be resubmitted
        :return: The id of the resubmitted job
        """

        job = self._job_repo.find_one(JobSpecification().by_id(job_id))
        if job is None:
            raise MissingRecordError(f"No Job for id {job_id}.")
        if job.run is None:
            raise JobRequestError("Cannot resubmit job that does not have an associated run.")
        filename = job.run.filename
        if not filename:
            raise JobRequestError("Cannot resubmit job that does not have a filename associated with its run.")

        instrument = job.run.instrument.instrument_name
        archive_dir = os.environ.get("ARCHIVE_DIR", "/archive")
        imat_dir = os.environ.get("IMAT_DIR", "/imat")
        filepath = find_file_in_archive(
            instrument=instrument,
            filename=filename,
            run_start=job.run.run_start,
            archive_dir=archive_dir,
            imat_dir=imat_dir,
        )
        if filepath is None:
            raise JobRequestError(f"Could not find input file '{filename}' for job {job_id} in the archive.")

        self._publish(str(filepath), queue_name="watched-files")
        return job.id

    @require_owner
    def create_simple_job(
        self, runner_image: str, script: str, experiment_number: int | None = None, user_number: int | None = None
    ) -> int:
        """
        Submit a job to the scheduled job queue in the message broker. Default to using experiment_number over
        user_number.
        :param runner_image: The image used as a runner on the cluster
        :param script: The script to be used in the runner
        :param experiment_number: the experiment number of the owner
        :param user_number: the user number of the owner
        :return: created job id
        """

        job_owner = self._get_or_create_job_owner(experiment_number, user_number)

        script_object = self._get_or_create_script(script)

        job = Job(
            owner=job_owner,
            job_type=JobType.SIMPLE,
            runner_image=runner_image,
            script=script_object,
            state=State.NOT_STARTED,
            inputs={},
        )
        job = self._job_repo.add_one(job)

        message_dict: dict[str, Any] = {
            "runner_image": runner_image,
            "script": script,
            "job_type": "simple",
            "experiment_number": experiment_number,
            "user_number": user_number,
            "job_id": job.id,
        }
        self._send_message(json.dumps(message_dict))
        return job.id

    @require_owner
    def create_fast_start_job(
        self, runner_image: str, script: str, experiment_number: int | None = None, user_number: int | None = None
    ) -> int:
        """
        Create a fast start job by calling the external LLSP API.
        :param runner_image: The image used as a runner
        :param script: The script to be used
        :param experiment_number: (unused but required by decorator/signature consistency if reused)
        :param user_number: the user number of the owner
        :return: created job id
        """

        job_owner = self._get_or_create_job_owner(None, user_number)  # fast starts are user jobs only

        script_object = self._get_or_create_script(script)

        job = Job(
            owner=job_owner,
            job_type=JobType.FAST_START,
            runner_image=runner_image,
            script=script_object,
            state=State.NOT_STARTED,
            inputs={},
        )
        job = self._job_repo.add_one(job)

        # Call External API
        llsp_url = os.environ.get("LLSP_API_HOST", "http://localhost:8001")
        llsp_key = os.environ.get("LLSP_API_KEY", "shh")

        try:
            response = requests.post(
                f"{llsp_url}/execute",
                json={"script": script, "job_id": job.id},
                headers={"Authorization": f"Bearer {llsp_key}"},
                timeout=10,
            )
            response.raise_for_status()
        except requests.RequestException as e:
            logger.exception("Failed to submit fast start job to LLSP")
            job.state = State.UNSUCCESSFUL
            job.outputs = "Job failed to submit to LLSP."
            self._job_repo.update_one(job)
            raise LLSPSubmissionFailureError(f"Failed to submit fast start job: {e}") from e
        return job.id

    def _get_or_create_script(self, script: str) -> Script:
        script_hash = hash_script(script)
        script_object = self._script_repo.find_one(ScriptSpecification().by_script_hash(script_hash))
        if script_object is None:
            script_object = Script(script=script, script_hash=hash_script(script))
        return script_object
