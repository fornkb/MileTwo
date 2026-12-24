"""The customer's chat page. The random token in the path is the only key to it."""

from fastapi import APIRouter

router = APIRouter(prefix="/api/chat")
