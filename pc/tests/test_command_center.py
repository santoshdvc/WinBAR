from datetime import datetime
import time

import pytest

from winbar.app_launcher import compact_target, launch_target, split_command
from winbar.copilot import ACTION_LABELS, CopilotController
from winbar.audio_control import AudioService
from winbar.config import APP_SLOTS, DEFAULT_APPS, Config, load_config, sanitize, sanitize_apps, save_config
from winbar.gpu_monitor import GpuReading, parse_nvidia_smi, short_gpu_name
from winbar.hub import Hub
from winbar.media_bridge import MediaInfo, format_time, friendly_app, parse_session_line
from winbar.scenes import CommandCenterScene, RenderContext
from winbar.system_info import SystemStats
from winbar.weather import WeatherInfo, WeatherService, describe_code, parse_forecast


# -------------------------------------------------------------------- config
def test_default_apps_have_six_slots():
    assert len(DEFAULT_APPS) == APP_SLOTS == 6
    assert all(set(slot) == {"label", "target"} and slot["label"] and slot["target"] for slot in DEFAULT_APPS)


def test_sanitize_apps_fills_truncates_and_drops_extras():
    raw = [
        {"label": "  Browser  ", "target": "  chrome.exe  "},
        "junk",
        {"label": "", "target": ""},
        {"label": "L" * 40, "target": "T" * 400},
        {"label": "Four", "target": "notepad.exe"},
        {"label": "Five", "target": "calc.exe"},
        {"label": "Six", "target": "wt.exe"},
        {"label": "Seven", "target": "extra.exe"},
    ]
    apps = sanitize_apps(raw)
    assert len(apps) == 6
    assert apps[0] == {"label": "Browser", "target": "chrome.exe"}
    # Non-dict gaps become the default for that slot; an emptied slot stays empty.
    assert apps[1] == DEFAULT_APPS[1]
    assert apps[2] == {"label": "Shortcut 3", "target": ""}
    assert len(apps[3]["label"]) == 20
    assert len(apps[3]["target"]) == 300
    assert apps[4] == {"label": "Four", "target": "notepad.exe"}
    assert apps[5] == {"label": "Five", "target": "calc.exe"}


def test_sanitize_apps_handles_non_list():
    apps = sanitize_apps(None)
    assert len(apps) == 6
    assert apps == sanitize_apps("nonsense")
    assert apps[0]["label"] == DEFAULT_APPS[0]["label"]


def test_config_round_trips_apps_and_weather_place(tmp_path):
    cfg = Config(
        pin="4821",
        apps=[{"label": f"App {i}", "target": f"app{i}.exe"} for i in range(6)],
        weather_place="  " + "X" * 120,
    )
    cfg = sanitize(cfg)
    assert len(cfg.weather_place) == 80
    target = tmp_path / "config.json"
    save_config(cfg, target)
    loaded = load_config(target)
    assert loaded.apps[3] == {"label": "App 3", "target": "app3.exe"}
    assert loaded.weather_place == cfg.weather_place


def test_config_tolerates_old_file_without_new_fields(tmp_path):
    import json

    target = tmp_path / "config.json"
    target.write_text(json.dumps({"pin": "4821", "scene": "media"}), encoding="utf-8")
    loaded = load_config(target)
    assert loaded.scene == "media"
    assert len(loaded.apps) == 6
    assert loaded.weather_place == ""


# -------------------------------------------------------------- app launcher
def test_split_command_keeps_quoted_paths_and_args():
    assert split_command("") == ("", "")
    assert split_command("notepad.exe") == ("notepad.exe", "")
    assert split_command('"C:\\My Apps\\tool.exe" --flag value') == ("C:\\My Apps\\tool.exe", "--flag value")
    assert split_command('explorer.exe "C:\\Users\\me"') == ("explorer.exe", '"C:\\Users\\me"')


def test_compact_target_describes_urls_protocols_and_exes():
    assert compact_target("") == "Not configured"
    assert compact_target("https://www.youtube.com/watch?v=1") == "youtube.com/watch"
    assert compact_target("https://www.youtube.com/") == "youtube.com"
    assert compact_target("ms-settings:") == "ms-settings"
    assert compact_target("explorer.exe") == "explorer"
    assert compact_target('"C:\\Program Files\\App\\thing.exe" -x') == "thing"
    assert len(compact_target("https://example.com/" + "a" * 100)) <= 42


def test_launch_target_rejects_empty_target():
    ok, message = launch_target("")
    assert ok is False
    assert "No app" in message
    ok, message = launch_target("   ")
    assert ok is False


# -------------------------------------------------------------------- weather
def test_describe_code_variants():
    assert describe_code(0, True) == ("Clear sky", "sun")
    assert describe_code(0, False) == ("Clear sky", "moon")
    assert describe_code(2) == ("Partly cloudy", "partly")
    assert describe_code(45)[1] == "fog"
    assert describe_code(63)[1] == "rain"
    assert describe_code(75)[1] == "snow"
    assert describe_code(95)[1] == "storm"
    assert describe_code(12345) == ("Unknown", "cloud")


def test_parse_forecast_builds_weather_info():
    payload = {
        "current": {
            "temperature_2m": 27.4,
            "apparent_temperature": 29.1,
            "weather_code": 61,
            "is_day": 1,
        },
        "daily": {"temperature_2m_max": [31.2], "temperature_2m_min": [19.4]},
    }
    info = parse_forecast(payload, "Hemgir, Odisha")
    assert info.ok is True
    assert info.temp_c == pytest.approx(27.4)
    assert info.feels_c == pytest.approx(29.1)
    assert info.hi_c == pytest.approx(31.2) and info.lo_c == pytest.approx(19.4)
    assert info.kind == "rain"
    assert info.description == "Light rain"
    assert info.place == "Hemgir, Odisha"
    assert info.updated > 0


def test_parse_forecast_rejects_malformed_payloads():
    with pytest.raises(ValueError):
        parse_forecast(None, "x")
    with pytest.raises(ValueError):
        parse_forecast({"current": {}}, "x")
    info = parse_forecast({"current": {"temperature_2m": 5.0}}, "x")
    assert info.ok is True and info.hi_c is None and info.lo_c is None


def test_weather_service_place_and_error_messages():
    service = WeatherService(place="  London   UK ")
    assert service._place == "London UK"
    info = service.current()
    assert info.ok is False and "Loading" in info.error
    service.set_place("")
    assert service._place == ""
    assert WeatherService._friendly_error(LookupError("place not found"), True).startswith("Place not found")
    assert "Location unavailable" in WeatherService._friendly_error(LookupError("location unavailable"), False)
    assert "offline" in WeatherService._friendly_error(OSError("boom"), False)


# ------------------------------------------------------------------------ GPU
def test_short_gpu_name_strips_marketing_words():
    assert short_gpu_name("Intel(R) Iris(R) Xe Graphics") == "Intel Iris Xe"
    assert "GTX 1650" in short_gpu_name("NVIDIA GeForce GTX 1650")
    assert short_gpu_name("") == "GPU"
    assert len(short_gpu_name("NVIDIA GeForce RTX 4090 Laptop GPU Laptop GPU")) <= 26


def test_parse_nvidia_smi_handles_valid_and_garbage():
    assert parse_nvidia_smi("  0, 512, 4096, 41\n") == (0.0, 512.0, 4096.0, 41.0)
    assert parse_nvidia_smi("") == (None, None, None, None)
    assert parse_nvidia_smi("1, 2") == (None, None, None, None)
    assert parse_nvidia_smi("N/A, 512, 4096, 41") == (None, 512.0, 4096.0, 41.0)


# ---------------------------------------------------------------------- media
def test_friendly_app_maps_known_sources():
    assert friendly_app("Spotify.exe") == "Spotify"
    assert friendly_app("Microsoft.ZuneMusic_11.2610.16.0_x64__8wekyb3d8bbwe!Microsoft.ZuneMusic") == "Media Player"
    assert friendly_app("MSEdge") == "Edge"
    assert friendly_app("chrome.exe") == "Chrome"
    assert friendly_app("vlc.exe") == "VLC"
    assert friendly_app("") == ""
    assert friendly_app("SomeCustomPlayer.exe") == "SomeCustomPlayer"


def test_format_time_variants():
    assert format_time(0) == "0:00"
    assert format_time(81) == "1:21"
    assert format_time(200.4) == "3:20"
    assert format_time(3723) == "1:02:03"
    assert format_time(-5) == "0:00"


def test_parse_session_line_variants():
    line = (
        '{"ok":true,"has":true,"status":"Playing","title":"Blinding Lights","artist":"The Weeknd",'
        '"album":"After Hours","app":"Spotify.exe","pos":81.0,"dur":200.0}'
    )
    info = parse_session_line(line)
    assert info is not None
    assert info.available and info.playing
    assert info.title == "Blinding Lights" and info.artist == "The Weeknd"
    assert info.app == "Spotify"
    assert info.position == 81.0 and info.duration == 200.0
    assert info.progress(info.fetched_at + 19.0) == pytest.approx(0.5)
    assert info.current_position(info.fetched_at + 500.0) == pytest.approx(200.0)

    paused = parse_session_line('{"ok":true,"has":true,"status":"Paused","title":"T","dur":100,"pos":10}')
    assert paused is not None and paused.playing is False
    assert paused.current_position(paused.fetched_at + 50.0) == pytest.approx(10.0)

    empty = parse_session_line('{"ok":true,"has":false}')
    assert empty is not None and empty.available is False
    assert empty.progress() == 0.0
    assert parse_session_line("not json") is None
    assert parse_session_line('{"ok":false}') is None


# ---------------------------------------------------------------------- audio
def test_audio_service_local_state_transitions():
    service = AudioService()
    assert service.state() == (0.0, False, False)
    assert service.set_level(0.4) == pytest.approx(0.4)
    assert service.set_level(5.0) == 1.0
    assert service.set_level(-2.0) == 0.0
    assert service.step(0.05) == pytest.approx(0.05)
    assert service.toggle_mute() is True
    # Changing volume unmutes, matching Windows mixer behaviour.
    assert service.step(0.1) == pytest.approx(0.15)
    assert service.state()[1] is False
    assert service.set_level(0.5) == pytest.approx(0.5)
    assert service.state()[0] == pytest.approx(0.5)


# -------------------------------------------------------------------- Copilot
def test_copilot_unknown_action_is_rejected():
    controller = CopilotController()
    ok, message = controller.trigger("dance")
    assert ok is False
    assert message == "Unknown Copilot action"
    assert set(ACTION_LABELS) == {"open", "new", "voice"}


# ------------------------------------------------------------- command center
def _cc_ctx(**overrides):
    stats = SystemStats(
        cpu_percent=37.5,
        mem_percent=52.0,
        mem_used_gb=8.2,
        mem_total_gb=16.0,
        gpus=[
            GpuReading(name="Intel(R) Iris(R) Xe Graphics", short_name="Intel Iris Xe", util_percent=11.2),
            GpuReading(
                name="NVIDIA GeForce GTX 1650",
                short_name="NVIDIA GTX 1650",
                util_percent=0.0,
                mem_used_mb=512,
                mem_total_mb=4096,
                temp_c=41.0,
            ),
        ],
    )
    weather = WeatherInfo(
        ok=True,
        temp_c=27.4,
        feels_c=28.0,
        hi_c=31.0,
        lo_c=19.0,
        kind="partly",
        description="Partly cloudy",
        place="Hemgir, Odisha",
    )
    media = MediaInfo(
        available=True,
        playing=True,
        title="Blinding Lights",
        artist="The Weeknd",
        album="After Hours",
        app="Spotify",
        position=81.0,
        duration=200.0,
    )
    defaults = dict(
        width=1600,
        height=738,
        now=datetime(2026, 12, 22, 20, 41, 8),
        hostname="DESKTOP-STUDIO",
        ips=["192.168.1.24"],
        port=8765,
        pin="4821",
        version="1.0.0",
        stats=stats,
        cpu_history=[10, 20, 30],
        clients=[dict(id=1, name="Android phone", width=2257, height=1080, link="Wi-Fi", frames_sent=10)],
        config=sanitize(Config(pin="4821")),
        weather=weather,
        media=media,
        volume=0.43,
        muted=False,
        audio_available=True,
    )
    defaults.update(overrides)
    return RenderContext(**defaults)


EXPECTED_HOTSPOTS = (
    [f"app:{i}" for i in range(6)]
    + ["media:prev", "media:toggle", "media:next"]
    + ["vol:mute", "vol:down", "vol:up", "vol:slider"]
    + ["copilot:open", "copilot:new", "copilot:voice"]
)


def test_command_center_publishes_all_hotspots_in_bounds():
    scene = CommandCenterScene()
    ctx = _cc_ctx()
    frame = scene.render(ctx)
    assert frame.size == (1600, 738)
    ids = [item["id"] for item in ctx.hotspots]
    assert sorted(ids) == sorted(EXPECTED_HOTSPOTS)
    assert len(ids) == 16
    for item in ctx.hotspots:
        assert 0.0 <= item["x"] < 1.0 and 0.0 <= item["y"] < 1.0
        assert 0.0 < item["w"] <= 1.0 and 0.0 < item["h"] <= 1.0
        assert item["x"] + item["w"] <= 1.00001 and item["y"] + item["h"] <= 1.00001
    # Hotspots are cleared and rebuilt on every render.
    scene.render(ctx)
    assert len(ctx.hotspots) == 16


def test_command_center_columns_do_not_overlap():
    ctx = _cc_ctx()
    CommandCenterScene().render(ctx)
    rects = {item["id"]: item for item in ctx.hotspots}
    apps = [rects[f"app:{i}"] for i in range(6)]
    # 2 columns x 3 rows, all inside the middle column and disjoint.
    assert len({round(a["x"], 3) for a in apps}) == 2
    assert len({round(a["y"], 3) for a in apps}) == 3
    for i, a in enumerate(apps):
        for b in apps[i + 1 :]:
            overlap_x = a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"]
            overlap_y = a["y"] < b["y"] + b["h"] and b["y"] < a["y"] + a["h"]
            assert not (overlap_x and overlap_y)
    # Left column (clock/weather) sits left of the app grid, right column right of it.
    assert rects["app:0"]["x"] > 0.28
    assert rects["app:1"]["x"] + rects["app:1"]["w"] < rects["media:toggle"]["x"]
    assert rects["vol:slider"]["w"] > 0.1
    # Lower cards follow the upper ones.
    assert rects["vol:mute"]["y"] > rects["media:toggle"]["y"]
    assert rects["copilot:open"]["y"] > rects["vol:mute"]["y"]


def test_command_center_renders_offline_notice_and_other_aspects():
    scene = CommandCenterScene()
    empty = RenderContext(
        width=1600,
        height=738,
        now=datetime(2026, 12, 22, 20, 41, 8),
        hostname="PC",
        ips=[],
        port=8765,
        pin="4821",
        version="1.0.0",
        stats=SystemStats(gpus=[GpuReading(name="Intel UHD", util_percent=None)]),
        cpu_history=[0.0],
        weather=WeatherInfo(ok=False, error="Weather offline — will retry"),
        notice="Copilot error",
        notice_id="copilot:open",
        notice_error=True,
    )
    frame = scene.render(empty)
    assert frame.size == (1600, 738) and frame.mode == "RGB"
    assert len(empty.hotspots) == 16

    for width, height in ((2257, 1080), (1280, 720), (1600, 900)):
        ctx = _cc_ctx(width=width, height=height)
        out = scene.render(ctx)
        assert out.size == (width, height)
        assert len(ctx.hotspots) == 16


# ------------------------------------------------------------------- hub
def test_hub_clean_hotspots_clamps_and_dedupes():
    cleaned = Hub.clean_hotspots(
        [
            {"id": "a", "x": 0.9, "y": 0.9, "w": 0.5, "h": 0.5},
            {"id": "a", "x": 0.0, "y": 0.0, "w": 0.1, "h": 0.1},
            {"id": "zero", "x": 0.2, "y": 0.2, "w": 0.0, "h": 0.1},
            {"id": "", "x": 0.1, "y": 0.1, "w": 0.1, "h": 0.1},
            {"id": "bad", "x": "nan?", "y": 0, "w": 1, "h": 1},
            "nope",
            {"id": "ok", "x": -1, "y": 0.25, "w": 0.5, "h": 0.25},
        ]
    )
    assert [c["id"] for c in cleaned] == ["a", "ok"]
    assert cleaned[0] == {"id": "a", "x": 0.9, "y": 0.9, "w": 0.1, "h": 0.1}
    assert cleaned[1] == {"id": "ok", "x": 0.0, "y": 0.25, "w": 0.5, "h": 0.25}


def test_hub_set_hotspots_tracks_current_list_without_loop():
    hub = Hub(pin="4821", hostname="PC")
    hub.touch_enabled = False
    items = [{"id": "app:0", "x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4}]
    hub.set_hotspots(items)
    assert hub.hotspots == items
    assert hub.hotspots_message() == {"type": "hotspots", "items": items}
    hub.set_hotspots([])
    assert hub.hotspots == []
