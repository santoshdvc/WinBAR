from datetime import datetime
from pathlib import Path

import pytest
from PIL import Image

from winbar.capture import make_desktop_mirror, make_desktop_strip, strip_crop_box
from winbar.config import Config, generate_pin, load_config, sanitize, save_config
from winbar.input_control import map_touch_for_aspect
from winbar.media_scene import MediaWallScene
from winbar.scenes import (
    CommandCenterScene,
    DesktopMirrorScene,
    DesktopStripScene,
    RenderContext,
    error_frame,
)
from winbar.system_info import SystemStats

STATS = SystemStats(
    cpu_percent=37.5,
    mem_percent=52.0,
    mem_used_gb=8.2,
    mem_total_gb=16.0,
    battery_percent=86.0,
    battery_plugged=True,
    uptime_seconds=9300.0,
)
HISTORY = [10, 20, 30, 42, 38, 50, 60, 48, 36, 44, 58, 64, 52, 40, 34, 46]


def make_ctx(width=1600, height=738, **overrides):
    clients = [dict(id=1, name="Android phone", width=2340, height=1080, link="Wi-Fi", frames_sent=1240)]
    defaults = dict(
        width=width,
        height=height,
        now=datetime(2026, 12, 20, 20, 41, 8),
        hostname="DESKTOP-STUDIO",
        ips=["192.168.1.24"],
        port=8765,
        pin="4821",
        version="1.0.0",
        stats=STATS,
        cpu_history=HISTORY,
        clients=clients,
        config=sanitize(Config(pin="4821", media_scroll=False)),
    )
    defaults.update(overrides)
    return RenderContext(**defaults)


# --------------------------------------------------------------------- config
def test_config_round_trip_and_sanitize(tmp_path):
    cfg = Config(scene="media", fps=99, quality=5, pin="12", pan_x=3.0, pan_y=-1.0, media_scroll=0)
    cfg = sanitize(cfg)
    assert cfg.scene == "media"
    assert cfg.fps == 24
    assert cfg.quality == 45
    assert len(cfg.pin) == 4 and cfg.pin.isdigit()
    assert cfg.pan_x == 1.0 and cfg.pan_y == 0.0
    assert cfg.media_scroll is False

    target = tmp_path / "nested" / "config.json"
    save_config(Config(pin="4821", scene="desktop_strip", pan_x=0.25), target)
    loaded = load_config(target)
    assert loaded.pin == "4821"
    assert loaded.scene == "desktop_strip"
    assert loaded.pan_x == 0.25 and loaded.pan_y == 0.5


def test_load_config_creates_file_with_generated_pin(tmp_path):
    target = tmp_path / "cfg" / "config.json"
    loaded = load_config(target)
    assert len(loaded.pin) == 4 and loaded.pin.isdigit()
    assert target.exists()
    assert load_config(target).pin == loaded.pin


def test_generate_pin_is_always_four_digits():
    for _ in range(200):
        pin = generate_pin()
        assert len(pin) == 4 and pin.isdigit()


# --------------------------------------------------------------------- scenes
@pytest.mark.parametrize("scene_cls", [CommandCenterScene, MediaWallScene, DesktopStripScene, DesktopMirrorScene])
def test_scenes_render_phone_aspect(scene_cls):
    scene = scene_cls()
    frame = scene.render(make_ctx())
    assert frame.mode == "RGB"
    assert frame.size == (1600, 738)


def test_scenes_render_when_nothing_is_connected():
    for scene_cls in (CommandCenterScene, MediaWallScene):
        frame = scene_cls().render(make_ctx(clients=[]))
        assert frame.size == (1600, 738)


def test_error_frame_renders():
    frame = error_frame(1600, 738, "Something went wrong", "Details here", "Try again")
    assert frame.size == (1600, 738)
    assert frame.mode == "RGB"


def _fake_desktop(size=(1920, 1080)):
    image = Image.new("RGB", size, (20, 30, 50))
    for x in range(0, size[0], 120):
        for y in range(0, size[1], 120):
            image.paste((200, 80, 60) if (x // 120 + y // 120) % 2 else (60, 160, 200), (x, y, x + 120, y + 120))
    return image


def test_desktop_capture_crop_and_mirror():
    desktop = _fake_desktop()
    box = strip_crop_box(1920, 1080, 2340 / 1080, 0.5, 0.5)
    assert box.width == pytest.approx(1920)
    assert box.height == pytest.approx(1920 / (2340 / 1080))
    assert box.left == pytest.approx(0)
    assert box.top == pytest.approx((1080 - box.height) / 2)
    left_box = strip_crop_box(1920, 1080, 2340 / 1080, 0.0, 0.5)
    assert left_box.left == 0
    bottom_box = strip_crop_box(1920, 1080, 2340 / 1080, 0.5, 1.0)
    assert bottom_box.top == pytest.approx(1080 - bottom_box.height)

    strip = make_desktop_strip(desktop, 1600, 738, 0.5, 0.5)
    assert strip.size == (1600, 738) and strip.mode == "RGB"
    mirror = make_desktop_mirror(desktop, 1600, 738)
    assert mirror.size == (1600, 738) and mirror.mode == "RGB"

    ctx = make_ctx(grab=lambda: desktop)
    assert DesktopStripScene().render(ctx).size == (1600, 738)
    assert DesktopMirrorScene().render(ctx).size == (1600, 738)


def test_desktop_scenes_show_error_frame_without_a_grab():
    ctx = make_ctx(grab=lambda: None, grab_error=lambda: "capture unavailable")
    for scene_cls in (DesktopStripScene, DesktopMirrorScene):
        frame = scene_cls().render(ctx)
        assert frame.size == (1600, 738)


# ---------------------------------------------------------------------- media
def _write_posters(folder: Path, count=3):
    folder.mkdir(parents=True, exist_ok=True)
    colors = [(180, 60, 70), (50, 130, 160), (200, 150, 60), (70, 80, 170)]
    for i in range(count):
        Image.new("RGB", (600, 900), colors[i % len(colors)]).save(folder / f"poster_{i:02d}.png")


def test_media_scene_loads_images_from_folder(tmp_path):
    import time

    posters = tmp_path / "posters"
    _write_posters(posters, 4)
    (posters / "notes.txt").write_text("not an image", encoding="utf-8")
    (posters / "broken.jpg").write_bytes(b"not really a jpeg")

    scene = MediaWallScene()
    cfg = sanitize(Config(pin="4821", media_folder=str(posters), media_scroll=True))
    first = scene.render(make_ctx(config=cfg))
    # 4 readable images are loaded from the folder (the broken one is skipped)
    # and labelled with the folder name instead of falling back to samples.
    assert len(scene._posters) == 4
    assert scene._source_label == "posters"
    time.sleep(0.3)
    second = scene.render(make_ctx(config=cfg))
    assert first.size == second.size == (1600, 738)
    # Auto-scroll moves the marquee between frames.
    assert first.tobytes() != second.tobytes()

    still = MediaWallScene()
    still_cfg = sanitize(Config(pin="4821", media_folder=str(posters), media_scroll=False))
    a = still.render(make_ctx(config=still_cfg))
    time.sleep(0.1)
    b = still.render(make_ctx(config=still_cfg))
    assert a.tobytes() == b.tobytes()


def test_media_scene_falls_back_to_samples(tmp_path):
    scene = MediaWallScene()
    folder = tmp_path / "empty"
    folder.mkdir()
    frame = scene.render(make_ctx(config=sanitize(Config(pin="4821", media_folder=str(folder), media_scroll=False))))
    assert frame.size == (1600, 738)
    assert len(scene._posters) == 6
    assert "Samples" in scene._source_label


def test_media_scene_handles_bad_folder(tmp_path):
    bad = tmp_path / "empty-folder"
    bad.mkdir()
    scene = MediaWallScene()
    ctx = make_ctx(config=sanitize(Config(pin="4821", media_folder=str(bad), media_scroll=True)))
    frame = scene.render(ctx)
    assert frame.size == (1600, 738)


# ---------------------------------------------------------------------- touch
def test_touch_mapping_uses_visible_desktop_strip_crop():
    screen = (1920, 1080)
    aspect = 2340 / 1080
    x, y = map_touch_for_aspect(0.5, 0.5, "desktop_strip", 0.5, 0.5, aspect, screen)
    assert abs(x - 960) <= 1
    assert abs(y - 540) <= 1

    top_left = map_touch_for_aspect(0.0, 0.0, "desktop_strip", 0.5, 0.5, aspect, screen)
    box = strip_crop_box(1920, 1080, aspect, 0.5, 0.5)
    assert top_left == (round(box.left), round(box.top))

    bottom = map_touch_for_aspect(0.5, 1.0, "desktop_strip", 0.5, 1.0, aspect, screen)
    assert abs(bottom[0] - 960) <= 1
    assert abs(bottom[1] - 1080) <= 1

    full = map_touch_for_aspect(0.25, 0.75, "command", 0.5, 0.5, aspect, screen)
    assert full == (480, 810)


def test_touch_mapping_clamps_out_of_range_values():
    assert map_touch_for_aspect(-2, 5, "command", 0.5, 0.5, 2.0, (1000, 500)) == (0, 500)
