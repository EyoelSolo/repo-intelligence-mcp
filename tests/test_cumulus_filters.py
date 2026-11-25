from app.cumulus_client import build_scan_args, build_search_args


def test_search_needs_some_criteria():
    args, error = build_search_args()
    assert args is None and "Give a place" in error


def test_search_maps_felling_types_and_size():
    args, error = build_search_args(place_name="Ikla", felling_types=["lr", "HR"], min_area_ha=2, sort="date")
    assert error is None
    assert args["felling_types"] == ["LR", "HR"]
    assert args["min_area_ha"] == 2 and args["sort"] == "date"
    assert args["include_archive"] is True


def test_search_rejects_bad_values():
    assert build_search_args(place_name="Ikla", felling_types=["XX"])[1]
    assert build_search_args(place_name="Ikla", date_from="2020-13-01")[1]
    assert build_search_args(place_name="Ikla", min_area_ha=5, max_area_ha=2)[1]
    assert build_search_args(place_name="Ikla", sort="random")[1]
    assert build_search_args(lat=10.0, lon=24.0)[1]
    assert build_search_args(lat=58.0)[1]


def test_radius_is_clamped_only_with_coordinates():
    args, _ = build_search_args(lat=58.5, lon=25.0, radius_m=999999)
    assert args["radius_m"] == 12000
    args, _ = build_search_args(place_name="Ikla", radius_m=999999)
    assert args["radius_m"] is None


def test_scan_requires_an_area_and_clamps_days():
    assert build_scan_args()[1]
    args, error = build_scan_args(area_name="Reiu hüvitusala", days=900, deep_assess=50)
    assert error is None
    assert args["days"] == 180 and args["deep_assess"] == 8


def test_legal_context_accepts_notice_number_alias():
    import asyncio
    import app.server as server

    seen = {}

    async def fake_call(tool, args):
        seen.update(tool=tool, args=args)
        return {"status": "error", "error": "stop here"}

    original = server.call_cumulus
    server.call_cumulus = fake_call
    try:
        result = asyncio.run(server.cumulus_permit_legal_context(notice_number="50000436647"))
    finally:
        server.call_cumulus = original
    assert seen["args"] == {"permit_id": "50000436647"}
    assert result["legal"]["status"] == "not checked"
