"""HTTP routes for the 2D room map: room size, fixture positions and live/preview colours."""

from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .fixture_service import FixtureController
from .room import RigStore, Target
from .room_map import PLACEHOLDER_ROOM, RGB, MapPosition, MapStore, light_colour, ring_colours
from .positioning import Point
from .scenes import PersistenceError
from .service import LightingService
from .strobe import strobe_hz
from .zones import Zone, inside_room, room_hit


class MapFixture(BaseModel):
    id: str
    name: str
    enabled: bool
    x: Optional[float]
    y: Optional[float]
    live: Optional[list[float]]  # RGB 0-1 actually output (master, blackout, flash included)
    preview: Optional[list[float]]  # RGB 0-1 of the state being edited (= live outside preview)
    live_strobe_hz: Optional[float]  # approximate native strobe rate on the output; None = off
    preview_strobe_hz: Optional[float]  # same for the state being edited
    live_beam: Optional[list[float]] = None
    preview_beam: Optional[list[float]] = None
    origin: Optional[Point] = None
    aim: Optional[Point] = None
    live_hit: Optional[Point] = None
    preview_hit: Optional[Point] = None
    kind: str = "light"
    shape: Optional[str] = None
    guard_reason: Optional[str] = None
    setup_override: bool = False
    live_haze: Optional[dict[str, float]] = None
    preview_haze: Optional[dict[str, float]] = None
    live_ring: list[RGB] = Field(default_factory=list)
    preview_ring: list[RGB] = Field(default_factory=list)
    live_ring_strobe_hz: Optional[float] = None
    preview_ring_strobe_hz: Optional[float] = None


class MapView(BaseModel):
    width: float  # room x size in metres
    depth: float  # room y size in metres
    height: Optional[float] = None
    measured: bool  # False = placeholder size, for drawing only
    preview_active: bool
    fixtures: list[MapFixture]
    targets: list[Target] = Field(default_factory=list)
    zones: list[Zone] = Field(default_factory=list)


class MapPlacement(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    x: float = Field(ge=0, allow_inf_nan=False)
    y: float = Field(ge=0, allow_inf_nan=False)


def build_router(
    controller: FixtureController, service: LightingService, rig: RigStore, store: MapStore
) -> APIRouter:
    router = APIRouter(prefix="/api/map")

    def room_size() -> tuple[float, float, bool]:
        room = rig.room_file().room
        if room.size_x is not None and room.size_y is not None:
            return room.size_x, room.size_y, True
        return PLACEHOLDER_ROOM[0], PLACEHOLDER_ROOM[1], False

    def view() -> MapView:
        width, depth, measured = room_size()
        master = controller.master()
        blackout = service.blackout_active()
        positions = store.all()
        fixtures = []
        for fixture in controller.fixtures():
            fixture_id = fixture.patch.id
            position = positions.get(fixture_id)
            enabled = fixture.patch.enabled
            output = controller.output_state(fixture_id)
            editing = controller.preview_output_state(fixture_id)
            live = light_colour(output, 0.0 if blackout else master)
            # The preview shows the editing state at the current master; blackout is ignored.
            preview = light_colour(editing, master)
            guard = controller.guard
            moving_head = "pan" in editing and "tilt" in editing
            live_hit = guard.hit(fixture_id, output["pan"], output["tilt"]) if guard and moving_head else None
            preview_hit = guard.hit(fixture_id, editing["pan"], editing["tilt"]) if guard and moving_head else None
            origin = rig.head(fixture_id).position if moving_head else (
                Point(x=position.x, y=position.y, z=position.z)
                if position and position.z is not None else None
            )
            fixed_hit = None
            if not moving_head and origin and position and position.aim and rig.room_file().size:
                direction = tuple(getattr(position.aim, axis) - getattr(origin, axis) for axis in ("x", "y", "z"))
                fixed_hit = room_hit(origin, direction, rig.room_file().size)
            kind = ("head" if moving_head else "haze" if {"pump", "fan"} <= output.keys()
                    else "wash" if fixture.patch.definition == "cameo-thunder-wash-100-rgb"
                    else "spot" if fixture.patch.definition == "cameo-q-spot-15-rgbw-bk" else "light")
            fixtures.append(MapFixture(
                id=fixture_id, name=fixture.patch.name, enabled=enabled,
                x=position.x if position else None, y=position.y if position else None,
                live=list(live) if live and enabled else None,
                preview=list(preview) if preview and enabled else None,
                live_strobe_hz=strobe_hz(fixture, output.get("strobe")) if enabled else None,
                preview_strobe_hz=strobe_hz(fixture, editing.get("strobe")) if enabled else None,
                live_beam=[live_hit.x, live_hit.y] if live_hit and enabled else None,
                preview_beam=[preview_hit.x, preview_hit.y] if preview_hit and enabled else None,
                origin=origin, aim=position.aim if position and not moving_head else None,
                live_hit=live_hit if moving_head else fixed_hit,
                preview_hit=preview_hit if moving_head else fixed_hit,
                kind=kind,
                shape={"cameo-thunder-wash-100-rgb": "rectangle", "cameo-q-spot-15-rgbw-bk": "spot"}.get(fixture.patch.definition),
                guard_reason=guard.reason(fixture_id, editing["pan"], editing["tilt"], live=False) if guard and moving_head else None,
                setup_override=guard.setup_override(fixture_id) if guard and moving_head else False,
                live_haze={name: output[name] for name in ("pump", "fan")}
                if enabled and {"pump", "fan"} <= output.keys() else None,
                preview_haze={name: editing[name] for name in ("pump", "fan")}
                if enabled and controller.preview_active() and {"pump", "fan"} <= editing.keys() else None,
                live_ring=ring_colours(fixture, output, 0.0 if blackout else master),
                preview_ring=ring_colours(fixture, editing, master),
                live_ring_strobe_hz=strobe_hz(fixture, output.get("ring_strobe"), "ring_strobe") if enabled else None,
                preview_ring_strobe_hz=strobe_hz(fixture, editing.get("ring_strobe"), "ring_strobe") if enabled else None,
            ))
        room = rig.room_file()
        return MapView(
            width=width, depth=depth, height=rig.room_file().room.size_z, measured=measured,
            preview_active=controller.preview_active(), fixtures=fixtures, targets=room.targets, zones=room.zones,
        )

    @router.get("", response_model=MapView)
    def get_map() -> MapView:
        return view()

    @router.put("/fixtures/{fixture_id}", response_model=MapView)
    def place(fixture_id: str, position: MapPlacement) -> MapView:
        try:
            controller.patch.get(fixture_id)
        except KeyError as error:
            raise HTTPException(status_code=404, detail=f"Unknown fixture '{fixture_id}'.") from error
        width, depth, _ = room_size()
        if position.x > width or position.y > depth:
            raise HTTPException(
                status_code=422,
                detail=f"Position must be inside the room (0-{width:g} m by 0-{depth:g} m).",
            )
        previous = store.get(fixture_id)
        position_3d = MapPosition(x=position.x, y=position.y,
                                  z=previous.z if previous else None,
                                  aim=previous.aim if previous else None)
        try:
            store.place(fixture_id, position_3d)
        except PersistenceError as error:
            raise HTTPException(status_code=500, detail=str(error)) from error
        return view()

    @router.put("/fixtures/{fixture_id}/geometry", response_model=MapView)
    def put_geometry(fixture_id: str, position: MapPosition) -> MapView:
        try:
            fixture = controller.patch.get(fixture_id)
        except KeyError as error:
            raise HTTPException(status_code=404, detail=f"Unknown fixture '{fixture_id}'.") from error
        if {"pan", "tilt"} <= set(fixture.mode.attributes()):
            raise HTTPException(status_code=422, detail="Edit moving-head mounting through head setup.")
        size = rig.room_file().size
        if size is None:
            raise HTTPException(status_code=422, detail="Measure the room before setting 3D geometry.")
        if position.z is None:
            raise HTTPException(status_code=422, detail="A fixture height is required.")
        origin = Point(x=position.x, y=position.y, z=position.z)
        if not inside_room(origin, size) or (position.aim and not inside_room(position.aim, size)):
            raise HTTPException(status_code=422, detail="Position and aim must be inside the room.")
        if position.aim == origin:
            raise HTTPException(status_code=422, detail="Aim must differ from fixture position.")
        if (position.aim and {"pump", "fan"} <= set(fixture.mode.attributes())
                and position.aim.x == origin.x and position.aim.y == origin.y):
            raise HTTPException(status_code=422, detail="Haze direction must point away from the fixture in x/y.")
        try:
            store.place(fixture_id, position)
        except PersistenceError as error:
            raise HTTPException(status_code=500, detail=str(error)) from error
        return view()

    @router.delete("/fixtures/{fixture_id}", response_model=MapView)
    def unplace(fixture_id: str) -> MapView:
        try:
            store.remove(fixture_id)
        except PersistenceError as error:
            raise HTTPException(status_code=500, detail=str(error)) from error
        return view()

    return router
