"""Cache behavior tests for jobs endpoints."""

import json
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from unittest.mock import patch
from uuid import uuid4

import jwt
import pytest
from starlette.testclient import TestClient

from fia_api.core.models import Instrument, Job, JobOwner, JobType, Run, State
from fia_api.core.repositories import SESSION
from fia_api.fia_api import app

from .constants import API_KEY_HEADER, STAFF_HEADER, USER_HEADER

client = TestClient(app)


@patch("fia_api.routers.jobs.JOB_LIST_CACHE_TTL_SECONDS", 15)
@patch("fia_api.core.auth.tokens.requests.post")
@patch("fia_api.routers.jobs.cache_set_json")
@patch("fia_api.routers.jobs.get_all_jobs")
@patch("fia_api.routers.jobs.cache_get_json")
def test_jobs_list_cache_hit_returns_cached_payload(
    mock_cache_get,
    mock_get_all_jobs,
    mock_cache_set,
    mock_post,
):
    cached_payload = [
        {
            "id": 1,
            "start": None,
            "end": None,
            "state": "NOT_STARTED",
            "status_message": None,
            "inputs": {},
            "outputs": None,
            "stacktrace": None,
            "script": None,
            "runner_image": None,
            "type": "JobType.AUTOREDUCTION",
        }
    ]
    mock_cache_get.return_value = cached_payload
    mock_post.return_value.status_code = HTTPStatus.OK

    response = client.get("/jobs?limit=1", headers=STAFF_HEADER)

    assert response.status_code == HTTPStatus.OK
    assert response.json() == cached_payload
    mock_get_all_jobs.assert_not_called()
    mock_cache_set.assert_not_called()


@patch("fia_api.routers.jobs.JOB_COUNT_CACHE_TTL_SECONDS", 15)
@patch("fia_api.routers.jobs.count_jobs")
@patch("fia_api.routers.jobs.cache_get_json")
def test_jobs_count_cache_hit_returns_cached_payload(mock_cache_get, mock_count_jobs):
    cached_payload = {"count": 42}
    mock_cache_get.return_value = cached_payload

    response = client.get("/jobs/count", headers=API_KEY_HEADER)

    assert response.status_code == HTTPStatus.OK
    assert response.json() == cached_payload
    mock_count_jobs.assert_not_called()


@patch("fia_api.routers.jobs.JOB_COUNT_CACHE_TTL_SECONDS", 15)
@patch("fia_api.routers.jobs.count_jobs_by_instrument")
@patch("fia_api.routers.jobs.cache_get_json")
def test_jobs_count_by_instrument_cache_hit_returns_cached_payload(mock_cache_get, mock_count_jobs):
    cached_payload = {"count": 7}
    mock_cache_get.return_value = cached_payload

    response = client.get("/instrument/TEST/jobs/count", headers=API_KEY_HEADER)

    assert response.status_code == HTTPStatus.OK
    assert response.json() == cached_payload
    mock_count_jobs.assert_not_called()


@pytest.mark.parametrize("path", ["/jobs/count", "/instrument/TEST/jobs/count"])
def test_jobs_count_requires_authentication(path):
    response = client.get(path)

    assert response.status_code == HTTPStatus.UNAUTHORIZED


@patch("fia_api.routers.jobs.JOB_COUNT_CACHE_TTL_SECONDS", 60)
@patch("fia_api.core.auth.tokens.requests.post")
def test_job_count_matches_paginated_frontend_list_for_each_user(mock_verify, monkeypatch):
    mock_verify.return_value.status_code = HTTPStatus.OK
    signing_key = "local-test-key-for-pagination-00"
    second_token = jwt.encode({"usernumber": 5678, "role": "user"}, signing_key)
    second_user_header = {"Authorization": f"Bearer {second_token}"}
    empty_staff_token = jwt.encode({"usernumber": 9012, "role": "staff"}, signing_key)
    empty_staff_header = {"Authorization": f"Bearer {empty_staff_token}"}
    instrument_name = uuid4().hex.upper()
    filters = json.dumps({"instrument_in": [instrument_name], "job_state_in": ["SUCCESSFUL"]})

    with SESSION() as session:
        instrument = Instrument(instrument_name=instrument_name)
        other_instrument = Instrument(instrument_name=f"{instrument_name}_OTHER")
        owners = [JobOwner(experiment_number=1_000_000_001), JobOwner(experiment_number=1_000_000_002)]
        jobs = []
        for index, (owner, run_instrument) in enumerate(
            [(owners[0], instrument), (owners[1], instrument), (owners[0], instrument), (owners[0], other_instrument)]
        ):
            started = datetime(2025, 1, 1, tzinfo=UTC) + timedelta(days=index)
            run = Run(
                filename=f"run-{index}.nxs",
                title="Pagination fixture",
                users="",
                owner=owner,
                instrument=run_instrument,
                run_start=started,
                run_end=started,
                good_frames=1,
                raw_frames=1,
            )
            jobs.append(
                Job(
                    run=run,
                    owner=owner,
                    instrument=run_instrument,
                    state=State.SUCCESSFUL,
                    inputs={},
                    job_type=JobType.AUTOREDUCTION,
                )
            )
        session.add_all(jobs)
        session.commit()
        first, second, third = [job.id for job in jobs[:3]]
        experiments = {1234: [owners[0].experiment_number], 5678: [owners[1].experiment_number], 9012: []}
        for module in ("core.services.job", "core.specifications.job"):
            monkeypatch.setattr(f"fia_api.{module}.get_experiments_for_user_number", experiments.__getitem__)

        try:
            for path in ("/jobs", f"/instrument/{instrument_name}/jobs"):
                for headers, visibility_params, expected in (
                    (STAFF_HEADER, {}, [third, second, first]),
                    (STAFF_HEADER, {"as_user": "true"}, [third, first]),
                    (STAFF_HEADER, {"as_user": "false"}, [third, second, first]),
                    (empty_staff_header, {"as_user": "true"}, []),
                    (USER_HEADER, {"as_user": "false"}, [third, first]),
                    (second_user_header, {}, [second]),
                ):
                    params = {"filters": filters, **visibility_params}
                    count = client.get(f"{path}/count", params=params, headers=headers)
                    assert count.status_code == HTTPStatus.OK
                    assert count.json() == {"count": len(expected)}
                    for offset in range(len(expected) + 1):
                        page = client.get(
                            path,
                            headers=headers,
                            params={
                                **params,
                                "limit": 1,
                                "offset": offset,
                                "include_run": "true",
                                "order_by": "run_start",
                                "order_direction": "desc",
                            },
                        )
                        assert page.status_code == HTTPStatus.OK
                        assert [job["id"] for job in page.json()] == expected[offset : offset + 1]
                        assert all(job["run"]["filename"].endswith(".nxs") for job in page.json())
        finally:
            for job in jobs:
                session.delete(job.run)
                session.delete(job)
            for owner in owners:
                session.delete(owner)
            session.delete(instrument)
            session.delete(other_instrument)
            session.commit()
