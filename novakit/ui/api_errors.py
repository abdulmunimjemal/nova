"""What the window's API answers when a request cannot be done, with the HTTP status of each."""
from __future__ import annotations

from http import HTTPStatus


class ApiError(Exception):
    status = HTTPStatus.BAD_REQUEST


class BadRequest(ApiError):
    status = HTTPStatus.BAD_REQUEST


class NotFound(ApiError):
    status = HTTPStatus.NOT_FOUND


class Unavailable(ApiError):
    status = HTTPStatus.SERVICE_UNAVAILABLE
