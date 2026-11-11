"""Voluntary reports contain no dialogue or automatically captured error text."""

from typing import Annotated

from litestar import delete, get, post
from litestar.datastructures import State
from litestar.di import NamedDependency
from litestar.params import FromPath, JSONBody, Parameter
from ocrrag_services import Principal
from ocrrag_services.error_reports import (
    ErrorReport,
    ErrorReportPage,
    ErrorReportRequest,
    ErrorReports,
)

from ..openapi import SESSION_ERRORS


@post("/error-reports", status_code=201, responses=SESSION_ERRORS)
async def submit_error_report(
    data: JSONBody[ErrorReportRequest], principal: NamedDependency[Principal], state: State
) -> ErrorReport:
    principal.require("ask")
    return await ErrorReports(state.chat._log).submit(principal, data)


@get("/error-reports", responses=SESSION_ERRORS)
async def list_error_reports(
    principal: NamedDependency[Principal],
    state: State,
    limit: Annotated[int, Parameter(ge=1, le=100)] = 50,
    before: Annotated[int | None, Parameter(ge=1, le=9_223_372_036_854_775_807)] = None,
) -> ErrorReportPage:
    principal.require("feedback:read")
    return await ErrorReports(state.chat._log).list(principal, limit=limit, before=before)


@delete("/error-reports/{report_id:int}", status_code=204, responses=SESSION_ERRORS)
async def delete_error_report(
    report_id: Annotated[int, FromPath[int], Parameter(ge=1, le=9_223_372_036_854_775_807)],
    principal: NamedDependency[Principal],
    state: State,
) -> None:
    principal.require("feedback:read")
    await ErrorReports(state.chat._log).delete(principal, report_id)
