"""FastAPI 路由聚合。"""

from fastapi import APIRouter

from . import books, downloads, processing


def build_router() -> APIRouter:
    root = APIRouter()
    root.include_router(books.router)
    root.include_router(processing.router)
    root.include_router(downloads.router)
    return root
