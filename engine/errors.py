"""Engine-specific errors mapped to HTTP by the router layer (no fastapi import here)."""
from __future__ import annotations


class ApiError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message
