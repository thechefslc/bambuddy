"""The live view can show the printer's own camera while captures use the external one.

``Printer.external_camera_live_view`` off: the live view and /camera/snapshot
show the printer's own camera, and plate detection, finish photos, the layer
timelapse and the other one-shot captures keep using the external camera. A
top-down external camera sees the whole plate for the empty-plate check but
not the print as it builds; the printer's camera is the better live view.

The frame buffer is per printer, so with the live view on the printer's own
camera an external capture must not be handed that frame (plate detection
would compare it with references taken by the external camera), and must not
stand down for it either: that live view holds no handle on the external
camera.
"""

from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient

from backend.app.api.routes import camera

LIVE_JPEG = b"\xff\xd8builtin-live-view\xff\xd9"
EXTERNAL_JPEG = b"\xff\xd8external-capture\xff\xd9"
BUILTIN_JPEG = b"\xff\xd8builtin-capture\xff\xd9"

SNAPSHOT_CAMERA = {
    "external_camera_enabled": True,
    "external_camera_url": "http://192.168.1.50:8081/",
    "external_camera_type": "snapshot",
}


def _builtin_live_view(printer_id: int, frame: bytes | None = LIVE_JPEG):
    """A live view of the printer's own camera, as the stream route registers it."""
    frames = {printer_id: frame} if frame is not None else {}
    return (
        patch.dict(camera._active_streams, {f"{printer_id}-fanout-abcd1234": object()}),
        patch.dict(camera._last_frames, frames),
        patch.dict(camera._last_frame_sources, {printer_id: "builtin"}),
    )


# ---------------------------------------------------------------------------
# live_frame_for_capture with a camera named
# ---------------------------------------------------------------------------


def test_an_external_capture_does_not_take_the_builtin_live_frame():
    streams, frames, sources = _builtin_live_view(9401)
    with streams, frames, sources:
        assert camera.live_frame_for_capture(9401, "external") == (False, None)


def test_a_builtin_capture_still_reuses_the_builtin_live_frame():
    streams, frames, sources = _builtin_live_view(9402)
    with streams, frames, sources:
        assert camera.live_frame_for_capture(9402, "builtin") == (True, LIVE_JPEG)


def test_an_external_capture_reuses_the_external_live_frame():
    with (
        patch.dict(camera._active_streams, {"9403-ext-deadbeef": object()}),
        patch.dict(camera._last_frames, {9403: EXTERNAL_JPEG}),
        patch.dict(camera._last_frame_sources, {9403: "external"}),
    ):
        assert camera.live_frame_for_capture(9403, "external") == (True, EXTERNAL_JPEG)


def test_a_starting_builtin_live_view_does_not_hold_up_an_external_capture():
    """Claimed before its first frame: the external capture goes ahead."""
    with patch.dict(camera._active_streams, {"9404-fanout-abcd1234": object()}), patch.dict(camera._last_frame_sources):
        camera._claim_live_source(9404, "builtin")
        assert camera.live_frame_for_capture(9404, "external") == (False, None)
        camera._last_frame_sources.pop(9404, None)


def test_claiming_the_other_camera_drops_its_buffered_frame():
    with (
        patch.dict(camera._last_frames, {9405: EXTERNAL_JPEG}),
        patch.dict(camera._last_frame_sources, {9405: "external"}),
    ):
        camera._claim_live_source(9405, "builtin")
        assert 9405 not in camera._last_frames
        assert camera._last_frame_sources[9405] == "builtin"


@pytest.mark.parametrize(
    ("enabled", "url", "live_view", "expected"),
    [
        (True, "http://cam/", True, True),
        (True, "http://cam/", None, True),  # a row from before the column
        (True, "http://cam/", False, False),
        (False, "http://cam/", True, False),
        (True, None, True, False),
    ],
)
def test_live_view_uses_external_camera(enabled, url, live_view, expected):
    class _Printer:
        external_camera_enabled = enabled
        external_camera_url = url
        external_camera_live_view = live_view

    assert camera.live_view_uses_external_camera(_Printer()) is expected


# ---------------------------------------------------------------------------
# Plate detection with the printer's own camera in the live view
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_plate_detection_captures_from_the_external_camera_during_a_builtin_live_view():
    from backend.app.services import plate_detection

    streams, frames, sources = _builtin_live_view(9406)
    with (
        streams,
        frames,
        sources,
        patch(
            "backend.app.services.external_camera.capture_frame", new=AsyncMock(return_value=EXTERNAL_JPEG)
        ) as capture,
    ):
        image, source = await plate_detection.capture_camera_image(
            printer_id=9406,
            ip_address="192.168.1.10",
            access_code="12345678",
            model="X1C",
            external_camera_url=SNAPSHOT_CAMERA["external_camera_url"],
            external_camera_type="snapshot",
            use_external=True,
        )

    assert image == EXTERNAL_JPEG
    assert source == "external"
    capture.assert_awaited_once()


# ---------------------------------------------------------------------------
# API: the setting, and the snapshot route following it
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.integration
async def test_the_setting_defaults_on_and_can_be_turned_off(async_client: AsyncClient, printer_factory):
    printer = await printer_factory(**SNAPSHOT_CAMERA)

    response = await async_client.get(f"/api/v1/printers/{printer.id}")
    assert response.status_code == 200
    assert response.json()["external_camera_live_view"] is True

    response = await async_client.patch(f"/api/v1/printers/{printer.id}", json={"external_camera_live_view": False})
    assert response.status_code == 200
    assert response.json()["external_camera_live_view"] is False

    response = await async_client.get(f"/api/v1/printers/{printer.id}")
    assert response.json()["external_camera_live_view"] is False


@pytest.mark.asyncio
@pytest.mark.integration
async def test_snapshot_shows_the_builtin_camera_when_the_live_view_does(async_client: AsyncClient, printer_factory):
    printer = await printer_factory(**SNAPSHOT_CAMERA, external_camera_live_view=False)

    async def _write_frame(*, output_path, **_kwargs):
        output_path.write_bytes(BUILTIN_JPEG)
        return True

    with (
        patch("backend.app.api.routes.camera.capture_camera_frame", new=AsyncMock(side_effect=_write_frame)) as builtin,
        patch("backend.app.services.external_camera.capture_frame", new_callable=AsyncMock) as external,
    ):
        response = await async_client.get(f"/api/v1/printers/{printer.id}/camera/snapshot")

    assert response.status_code == 200
    assert response.content == BUILTIN_JPEG
    builtin.assert_awaited_once()
    external.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_snapshot_reuses_the_builtin_live_frame_when_the_live_view_shows_it(
    async_client: AsyncClient, printer_factory
):
    printer = await printer_factory(**SNAPSHOT_CAMERA, external_camera_live_view=False)
    streams, frames, sources = _builtin_live_view(printer.id)

    with (
        streams,
        frames,
        sources,
        patch("backend.app.api.routes.camera.capture_camera_frame", new_callable=AsyncMock) as builtin,
        patch("backend.app.services.external_camera.capture_frame", new_callable=AsyncMock) as external,
    ):
        response = await async_client.get(f"/api/v1/printers/{printer.id}/camera/snapshot")

    assert response.status_code == 200
    assert response.content == LIVE_JPEG
    builtin.assert_not_called()
    external.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_snapshot_still_uses_the_external_camera_by_default(async_client: AsyncClient, printer_factory):
    printer = await printer_factory(**SNAPSHOT_CAMERA)

    with (
        patch("backend.app.api.routes.camera.capture_camera_frame", new_callable=AsyncMock) as builtin,
        patch(
            "backend.app.services.external_camera.capture_frame", new=AsyncMock(return_value=EXTERNAL_JPEG)
        ) as external,
    ):
        response = await async_client.get(f"/api/v1/printers/{printer.id}/camera/snapshot")

    assert response.status_code == 200
    assert response.content == EXTERNAL_JPEG
    external.assert_awaited_once()
    builtin.assert_not_called()
