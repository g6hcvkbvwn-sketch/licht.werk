"""Read-only hardware commands for browser-side X-Touch camera feedback."""

from typing import Annotated, Optional

from fastapi import APIRouter, Query
from pydantic import BaseModel

from .x_touch_control import XTouchControl


class CameraCommandView(BaseModel):
    id: int
    action: str
    steps: int


class XTouchCameraView(BaseModel):
    latest: int
    commands: list[CameraCommandView]


def build_router(control: Optional[XTouchControl]) -> APIRouter:
    router = APIRouter(prefix="/api/x-touch")

    @router.get("/camera", response_model=XTouchCameraView)
    def camera(after: Annotated[Optional[int], Query(ge=0)] = None) -> XTouchCameraView:
        if control is None:
            return XTouchCameraView(latest=0, commands=[])
        latest, commands = control.camera_commands(after)
        return XTouchCameraView(
            latest=latest,
            commands=[CameraCommandView(**command) for command in commands],
        )

    return router
