"""Tools that only exist in a visitor's own demo."""

from fastapi import APIRouter

router = APIRouter(prefix="/api/demo")
