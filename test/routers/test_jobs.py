"""Unit tests for job count routing."""

from unittest.mock import Mock

import pytest
from fastapi.security import HTTPAuthorizationCredentials

from fia_api.core.auth.tokens import User
from fia_api.routers import jobs


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("handler", "service_name", "route_params"),
    [
        (jobs.count_all_jobs, "count_jobs", {}),
        (jobs.count_jobs_for_instrument, "count_jobs_by_instrument", {"instrument": "LOQ"}),
    ],
)
async def test_count_routes_scope_staff_in_user_view(monkeypatch, handler, service_name, route_params):
    count = Mock(return_value=0)
    monkeypatch.setattr(jobs, service_name, count)
    staff = User(user_number=1234, role="staff")
    monkeypatch.setattr(jobs, "get_user_from_token", Mock(return_value=staff))
    monkeypatch.setattr(jobs, "JOB_COUNT_CACHE_TTL_SECONDS", 0)

    result = await handler(
        credentials=HTTPAuthorizationCredentials(scheme="Bearer", credentials="test"),
        session=Mock(),
        as_user=True,
        **route_params,
    )

    count.assert_called_once()
    assert count.call_args.kwargs["user_number"] == staff.user_number
    assert result.count == 0
