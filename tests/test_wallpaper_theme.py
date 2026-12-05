"""
Что здесь важно проверить — то, что ломает систему незаметно:

  * выключение возвращает все файлы побайтно, а отключение — к состоянию до установки;
  * повторный integrate ничего не дублирует;
  * подключение hyprlock стоит сразу после colors.conf, до использования переменных;
  * у колец блокировки сохраняется своя прозрачность — уровни различаются яркостью;
  * у панели при выключении остаются её собственные цвета.
"""
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import wallpaper_theme as wt  # noqa: E402

_REAL_PALETTE_FROM_IMAGE = wt.palette_from_image

PALETTE = {
    "primary": "#adc6ff", "on_primary": "#002e69", "surface": "#0f131c",
    "surface_container_lowest": "#0a0e17", "surface_container": "#1b1f28",
    "surface_container_high": "#262a33", "on_surface": "#dfe2ef",
    "on_surface_variant": "#c3c6d3", "outline": "#8d909c", "outline_variant": "#434651",
}

MATUGEN_JSON = json.dumps({
    "colors": {role: {"dark": {"color": value.upper()}, "default": {"color": "#000000"},
                      "light": {"color": "#ffffff"}} for role, value in PALETTE.items()},
})

COLORS_CONF = """# палитра
$font = JetBrainsMono Nerd Font
$c_black        = rgba(10, 10, 10, 1.0)
$c_panel        = rgba(18, 18, 20, 0.55)
$c_panel_border = rgba(255, 255, 255, 0.12)
$c_white       = rgba(240, 240, 242, 1.0)
$c_grey_mid    = rgba(165, 165, 169, 0.80)
$c_idle_ring  = rgba(255, 255, 255, 0.20)
$c_fail_ring  = rgba(255, 255, 255, 1.0)
"""


def test_parse_matugen_takes_the_dark_scheme():
    assert wt.parse_matugen(MATUGEN_JSON) == PALETTE


@pytest.mark.parametrize("render", [wt.render_hyprland, wt.render_kitty, wt.render_rofi])
def test_off_renders_a_file_that_sets_nothing(render):
    text = render(None)
    assert text.strip().startswith(("#", "/*"))
    assert len(text.strip().splitlines()) == 1


def test_hyprland_borders_use_primary_and_outline_variant():
    text = wt.render_hyprland(PALETTE)
    assert "col.active_border = rgba(adc6ffff)" in text
    assert "col.inactive_border = rgba(434651ff)" in text


def test_hyprland_lua_sets_the_same_borders():
    text = wt.render_hyprland_lua(PALETTE)
    assert text.startswith("-- wallpaper-theme")
    assert 'active_border = "rgba(adc6ffff)"' in text
    assert 'inactive_border = "rgba(434651ff)"' in text
    assert wt.render_hyprland_lua(None).strip().count("\n") == 0  # off: a comment only


def test_kitty_leaves_the_sixteen_terminal_colours_alone():
    text = wt.render_kitty(PALETTE)
    assert "color0" not in text and "color1 " not in text
    assert "background #0a0e17" in text


def test_rofi_sets_both_naming_schemes():
    text = wt.render_rofi(PALETTE)
    for name in ("bg:", "bg-element:", "accent:", "bg-base:", "bg-selected:", "fg-secondary:"):
        assert name in text


def test_hyprlock_keeps_each_variables_own_alpha():
    text = wt.render_hyprlock(PALETTE, COLORS_CONF)
    assert "$c_idle_ring = rgba(173, 198, 255, 0.20)" in text
    assert "$c_fail_ring = rgba(173, 198, 255, 1.0)" in text
    assert "$c_panel = rgba(27, 31, 40, 0.55)" in text
    assert "$font" not in text


def test_gtk_block_replaces_itself_and_stays_single():
    css = "@define-color window_bg_color #000000;\n"
    once = wt.replace_gtk_block(css, PALETTE)
    twice = wt.replace_gtk_block(once, PALETTE)
    assert once == twice
    assert once.count(wt.GTK_START) == 1
    assert once.index("@define-color window_bg_color #000000") < once.index(wt.GTK_START)
    off = wt.replace_gtk_block(once, None)
    assert "#0a0e17" not in off and off.count(wt.GTK_START) == 1


def test_gtk_block_strip_restores_the_original():
    css = "@define-color a #000;\n/* comment */\n"
    assert wt.strip_gtk_block(wt.replace_gtk_block(css, PALETTE)) == css


def test_panel_off_only_flips_the_switch():
    config = {"theme.bar.background": "#000000", "theme.matugen": True,
              "wallpaper.image": "/x.png", "theme.matugen_settings.scheme_type": "vibrant"}
    off = wt.set_hyprpanel(config, "off", "/y.png")
    assert off == config  # ничего не сохраняли — значит, ничего и не трогали
    on = wt.set_hyprpanel(config, "tinted", "/y.png")
    assert on["theme.matugen_settings.scheme_type"] == "neutral"
    assert on["wallpaper.image"] == "/y.png"


def test_add_hook_is_idempotent_and_removable():
    text = "general {\n}\n"
    line = wt.hook_line("hyprland", Path("/tmp/wallpaper-theme"))
    once = wt.add_hook(text, line)
    assert wt.add_hook(once, line) == once
    assert wt.remove_hook(once) == text


def test_hyprlock_hook_goes_right_after_colors():
    text = "source = ~/.config/hypr/colors.conf\n\nbackground {\n    color = $c_black\n}\n"
    line = wt.hook_line("hyprlock", Path("/tmp/wallpaper-theme"))
    out = wt.add_hook(text, line, after=r"^source\s*=.*colors\.conf.*$")
    lines = out.splitlines()
    assert lines[1] == line
    assert out.index(line) < out.index("$c_black")


def test_kitty_hook_has_no_inline_comment_and_is_still_removable():
    line = wt.hook_line("kitty", Path("/home/u/.cache/wallpaper-theme"))
    assert "#" not in line
    assert wt.MARK in line
    assert wt.remove_hook("font_size 12\n" + line + "\n") == "font_size 12\n"


def test_hyprlock_hook_refuses_to_guess():
    with pytest.raises(wt.ThemeError):
        wt.add_hook("background {}\n", "x", after=r"^source\s*=.*colors\.conf.*$")


# ─────────────────────────── на временном домашнем каталоге ───────────────────────────

@pytest.fixture
def home(tmp_path, monkeypatch):
    files = {
        ".config/hypr/hyprland.conf": "general {\n    border_size = 2\n}\n",
        ".config/hypr/hyprlock.conf": (
            "source = ~/.config/hypr/colors.conf\nlabel {\n    color = $c_white\n}\n"
        ),
        ".config/hypr/colors.conf": COLORS_CONF,
        ".config/kitty/kitty.conf": "background #0a0a0a\n",
        ".config/hyprpanel/config.json": json.dumps(
            {"theme.bar.background": "#000", "menus.clock.weather.location": "Осло",
             "wallpaper.image": "/old.png"}, indent=2, ensure_ascii=False),
        ".config/gtk-3.0/gtk.css": "@define-color window_bg_color #000000;\n",
        ".config/gtk-4.0/gtk.css": "@define-color window_bg_color #000000;\n/* gtk4 */\n",
        ".config/rofi/config.rasi": "* { bg: #0a0a0a; }\n",
        ".local/share/rofi-launcher/themes/hub.rasi": "* { bg-base: #0a0a0a; }\n",
        ".local/state/hypr-wallpaper/desktop.path": str(tmp_path / "wall.png"),
        ".local/state/hypr-wallpaper/lock.path": str(tmp_path / "wall.png"),
    }
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    (tmp_path / ".config/hyprpanel/config.json").chmod(0o600)
    (tmp_path / "wall.png").write_bytes(b"not really a png")

    def at(*parts):
        return tmp_path.joinpath(*parts)

    monkeypatch.setattr(wt, "CONFIG_DIR", at(".config", "wallpaper-theme"))
    monkeypatch.setattr(wt, "MODE_FILE", at(".config", "wallpaper-theme", "mode"))
    monkeypatch.setattr(wt, "OUT_DIR", at(".local", "state", "wallpaper-theme"))
    monkeypatch.setattr(wt, "WALLPAPER_STATE", at(".local", "state", "hypr-wallpaper"))
    monkeypatch.setattr(wt, "HYPRLAND_CONF", at(".config", "hypr", "hyprland.conf"))
    monkeypatch.setattr(wt, "HYPRLAND_LUA", at(".config", "hypr", "hyprland.lua"))
    monkeypatch.setattr(wt, "HYPRLOCK_CONF", at(".config", "hypr", "hyprlock.conf"))
    monkeypatch.setattr(wt, "HYPRLOCK_COLORS", at(".config", "hypr", "colors.conf"))
    monkeypatch.setattr(wt, "KITTY_CONF", at(".config", "kitty", "kitty.conf"))
    monkeypatch.setattr(wt, "HYPRPANEL_CONF", at(".config", "hyprpanel", "config.json"))
    monkeypatch.setattr(wt, "RAMA_THEME", at(".config", "rama", "theme.json"))
    monkeypatch.setattr(wt, "GTK_CSS", (at(".config", "gtk-3.0", "gtk.css"),
                                        at(".config", "gtk-4.0", "gtk.css")))
    monkeypatch.setattr(wt, "ROFI_THEMES", (at(".config", "rofi", "config.rasi"),
                                            at(".config", "rofi", "wallpaper.rasi"),
                                            at(".local", "share", "rofi-launcher", "themes", "hub.rasi")))
    calls = []
    monkeypatch.setattr(wt, "_run", lambda *cmd: calls.append(cmd) or type("R", (), {"stdout": ""})())
    monkeypatch.setattr(wt, "palette_from_image", lambda image, mode: dict(PALETTE))
    monkeypatch.setattr(wt, "notify", lambda text: calls.append(("notify", text)))
    # Никаких настоящих фоновых процессов из тестов: они работали бы с настоящим HOME.
    monkeypatch.setattr(wt, "_warm_in_background", lambda: calls.append(("warm",)))
    monkeypatch.setattr(wt, "WALLPAPER_DIR", at(".config", "hypr", "wallpapers"))
    return tmp_path, files, calls


def _snapshot(root, files):
    return {rel: (root / rel).read_text(encoding="utf-8") for rel in files}


def test_integrate_twice_changes_nothing_the_second_time(home):
    root, files, _ = home
    wt.integrate()
    first = _snapshot(root, files)
    wt.integrate()
    assert _snapshot(root, files) == first
    assert (root / ".local/state/wallpaper-theme/hyprland.conf").is_file()


def test_on_then_off_restores_every_config_byte_for_byte(home):
    root, files, _ = home
    wt.integrate()
    integrated = _snapshot(root, files)
    wt.set_mode("vivid")
    on = _snapshot(root, files)
    assert "adc6ff" in (root / ".local/state/wallpaper-theme/rofi.rasi").read_text()
    assert json.loads(on[".config/hyprpanel/config.json"])["theme.matugen"] is True
    assert "#0a0e17" in on[".config/gtk-3.0/gtk.css"]
    wt.set_mode("off")
    off = _snapshot(root, files)
    for rel in files:
        assert off[rel] == integrated[rel], rel  # config.json панели тоже, побайтно
    assert (root / ".config/hyprpanel/config.json").stat().st_mode & 0o777 == 0o600
    assert "adc6ff" not in (root / ".local/state/wallpaper-theme/rofi.rasi").read_text()


def test_unintegrate_returns_to_before_install(home):
    root, files, _ = home
    before = _snapshot(root, files)
    wt.integrate()
    wt.set_mode("tinted")
    wt.set_mode("off")
    wt.unintegrate()
    after = _snapshot(root, files)
    for rel in files:
        assert after[rel] == before[rel], rel


def test_a_failed_palette_leaves_the_last_good_theme(home, monkeypatch):
    root, _, calls = home
    wt.integrate()
    wt.set_mode("vivid")
    good = (root / ".local/state/wallpaper-theme/rofi.rasi").read_text()

    def broken(image, mode):
        raise wt.ThemeError("matugen не смог")
    monkeypatch.setattr(wt, "palette_from_image", broken)
    problems = wt.refresh("all")
    assert problems
    assert (root / ".local/state/wallpaper-theme/rofi.rasi").read_text() == good


def test_off_reloads_hyprland_and_on_sets_borders_live(home):
    _, _, calls = home
    wt.integrate()
    wt.set_mode("vivid")
    assert ("hyprctl", "keyword", "general:col.active_border", "rgba(adc6ffff)") in calls
    wt.set_mode("off")
    assert ("hyprctl", "reload") in calls


def test_unknown_mode_is_refused(home):
    with pytest.raises(wt.ThemeError):
        wt.set_mode("purple")


def test_mode_file_junk_means_off(home):
    root, _, _ = home
    (root / ".config/wallpaper-theme").mkdir(parents=True, exist_ok=True)
    (root / ".config/wallpaper-theme/mode").write_text("rainbow\n")
    assert wt.read_mode() == "off"


def test_colorless_needs_both_signs():
    assert wt.is_colorless("#ADC6FF", 0.0002)
    assert not wt.is_colorless("#adc6ff", 0.2)     # голубая картинка
    assert not wt.is_colorless("#30d7ff", 0.001)   # серая, но с цветным пятном


def test_grey_wallpaper_gets_the_monochrome_scheme(home, monkeypatch):
    tmp_path, _, _ = home
    monkeypatch.setattr(wt, "palette_from_image", _REAL_PALETTE_FROM_IMAGE)
    image = tmp_path / "grey.png"
    image.write_bytes(b"x")
    asked = []
    monkeypatch.setattr(wt, "_matugen", lambda img, scheme: asked.append(scheme) or
                        dict(PALETTE, primary="#adc6ff" if scheme == "vibrant" else "#c6c6c6"))
    monkeypatch.setattr(wt, "saturation", lambda img: 0.001)
    palette = wt.palette_from_image(image, "vivid")
    assert asked == ["vibrant", "monochrome"]
    assert palette["primary"] == "#c6c6c6" and palette["_colorless"]


def test_panel_gets_monochrome_for_grey_wallpaper(home, monkeypatch):
    root, _, _ = home
    wt.integrate()
    monkeypatch.setattr(wt, "palette_from_image", lambda image, mode: dict(PALETTE, _colorless=True))
    wt.set_mode("vivid")
    panel = json.loads((root / ".config/hyprpanel/config.json").read_text())
    assert panel["theme.matugen_settings.scheme_type"] == "monochrome"


def test_write_keeps_permissions(tmp_path):
    path = tmp_path / "secret.json"
    path.write_text("{}")
    path.chmod(0o600)
    wt._write(path, "{\"a\": 1}")
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.read_text() == "{\"a\": 1}"


def test_parallel_writes_do_not_collide(tmp_path):
    import threading
    path = tmp_path / "f.conf"
    errors = []

    def writer(n):
        for i in range(300):
            try:
                wt._write(path, f"{n}-{i}\n")
            except OSError as exc:
                errors.append(exc)
    threads = [threading.Thread(target=writer, args=(n,)) for n in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert not list(tmp_path.glob("*.wt-tmp"))


def test_deleted_state_files_come_back_even_when_off(home):
    root, _, _ = home
    wt.integrate()
    for f in (root / ".local/state/wallpaper-theme").glob("*.conf"):
        f.unlink()
    wt.refresh("all", "off")
    assert (root / ".local/state/wallpaper-theme/hyprland.conf").is_file()


def test_old_cache_hooks_are_replaced(home):
    root, _, _ = home
    conf = root / ".config/kitty/kitty.conf"
    conf.write_text("background #0a0a0a\ninclude /x/.cache/wallpaper-theme/kitty.conf\n")
    wt.integrate()
    text = conf.read_text()
    assert ".cache/wallpaper-theme" not in text
    assert text.count("wallpaper-theme") == 1


@pytest.mark.parametrize("name", ['a"b.png', "$(id).png", "`id`.png", "a\\b.png"])
def test_unsafe_wallpaper_name_is_not_passed_to_the_panel(home, name):
    root, _, _ = home
    wt.integrate()
    image = root / name
    image.write_bytes(b"x")
    (root / ".local/state/hypr-wallpaper/desktop.path").write_text(str(image))
    problems = wt.set_mode("vivid")
    panel = json.loads((root / ".config/hyprpanel/config.json").read_text())
    assert "theme.matugen" not in panel
    assert problems


def _panel_bytes(root):
    return (root / ".config/hyprpanel/config.json").read_bytes()


def test_off_twice_leaves_the_panel_config_alone(home):
    root, _, _ = home
    wt.integrate()
    before = _panel_bytes(root)
    wt.set_mode("vivid")
    wt.set_mode("off")
    wt.set_mode("off")
    assert _panel_bytes(root) == before


def test_off_without_ever_turning_on_leaves_the_panel_alone(home):
    root, _, _ = home
    wt.integrate()
    before = _panel_bytes(root)
    wt.set_mode("off")
    assert _panel_bytes(root) == before


def test_refresh_queued_behind_off_does_nothing(home):
    root, _, calls = home
    wt.integrate()
    wt.set_mode("vivid")
    wt.set_mode("off")
    before = _panel_bytes(root)
    calls.clear()
    assert wt.refresh("all") == []
    assert _panel_bytes(root) == before
    assert ("hyprctl", "reload") not in calls


def test_busy_lock_gives_up_in_time(home):
    import fcntl
    import time
    root, _, _ = home
    wt.OUT_DIR.mkdir(parents=True, exist_ok=True)
    with open(wt._lock_file(), "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        start = time.monotonic()
        with pytest.raises(wt.Busy):
            wt.refresh("lock", mode="vivid", wait=0.3)
        assert time.monotonic() - start < 1.5


def test_user_lines_mentioning_the_tool_survive(home):
    root, _, _ = home
    conf = root / ".config/hypr/hyprland.conf"
    conf.write_text(conf.read_text() + "bind = SUPER, T, exec, wallpaper-theme mode vivid\n")
    wt.integrate()
    wt.unintegrate()
    assert "bind = SUPER, T, exec, wallpaper-theme mode vivid" in conf.read_text()


def test_second_palette_comes_from_the_cache(home, monkeypatch):
    tmp_path, _, _ = home
    monkeypatch.setattr(wt, "palette_from_image", _REAL_PALETTE_FROM_IMAGE)
    image = tmp_path / "pic.png"
    image.write_bytes(b"x")
    calls = []
    monkeypatch.setattr(wt, "_matugen",
                        lambda img, scheme: calls.append(scheme) or dict(PALETTE, primary="#ff0000"))
    first = wt.palette_from_image(image, "vivid")
    second = wt.palette_from_image(image, "vivid")
    assert first == second and calls == ["vibrant"]


def test_palette_cache_depends_on_the_file_changing(home, monkeypatch):
    tmp_path, _, _ = home
    monkeypatch.setattr(wt, "palette_from_image", _REAL_PALETTE_FROM_IMAGE)
    image = tmp_path / "pic.png"
    image.write_bytes(b"x")
    colours = iter(["#ff0000", "#00ff00"])
    monkeypatch.setattr(wt, "_matugen", lambda img, scheme: dict(PALETTE, primary=next(colours)))
    assert wt.palette_from_image(image, "vivid")["primary"] == "#ff0000"
    image.write_bytes(b"xy")
    assert wt.palette_from_image(image, "vivid")["primary"] == "#00ff00"


def test_matugen_timeout_becomes_a_reported_problem(monkeypatch, tmp_path):
    import subprocess as sp

    def slow(*args, **kwargs):
        raise sp.TimeoutExpired(cmd="matugen", timeout=kwargs.get("timeout"))
    monkeypatch.setattr(wt.subprocess, "run", slow)
    with pytest.raises(wt.ThemeError):
        wt._matugen(tmp_path / "x.png", "vibrant")


def test_turning_on_requests_one_warm_and_off_none(home):
    _, _, calls = home
    wt.integrate()
    wt.set_mode("vivid")
    assert calls.count(("warm",)) == 1
    calls.clear()
    wt.set_mode("off")
    assert ("warm",) not in calls


def test_warm_without_a_wallpaper_folder_is_fine(home):
    assert wt.library_images() == []
    wt.MODE_FILE.parent.mkdir(parents=True, exist_ok=True)
    wt.MODE_FILE.write_text("vivid\n")
    assert wt.warm() == 0


def test_warm_stops_when_the_mode_changes(home, monkeypatch):
    root, _, _ = home
    folder = root / ".config/hypr/wallpapers"
    folder.mkdir(parents=True)
    for n in range(3):
        (folder / f"{n}.png").write_bytes(b"x" * (n + 1))
    wt.MODE_FILE.parent.mkdir(parents=True, exist_ok=True)
    wt.MODE_FILE.write_text("vivid\n")
    seen = []

    def palette(image, mode):
        seen.append(image.name)
        wt.MODE_FILE.write_text("off\n")  # пользователь выключил посреди прогрева
        return dict(PALETTE)
    monkeypatch.setattr(wt, "palette_from_image", palette)
    wt.warm()
    assert seen == ["0.png"]


def test_failed_saturation_is_not_cached(home, monkeypatch):
    tmp_path, _, _ = home
    monkeypatch.setattr(wt, "palette_from_image", _REAL_PALETTE_FROM_IMAGE)
    image = tmp_path / "grey.png"
    image.write_bytes(b"x")
    monkeypatch.setattr(wt, "_matugen", lambda img, scheme: dict(PALETTE, primary="#adc6ff"))
    monkeypatch.setattr(wt, "saturation", lambda img: None)
    wt.palette_from_image(image, "vivid")
    assert not wt.is_cached(image, "vivid")


def test_similar_named_user_folder_is_not_our_hook():
    text = "source = ~/x/my-wallpaper-theme/a.conf\n"
    assert wt.remove_hook(text) == text


def test_off_leaves_the_users_own_matugen_alone(home):
    root, _, _ = home
    conf = root / ".config/hyprpanel/config.json"
    conf.write_text(json.dumps({"theme.matugen": True}, indent=2))
    before = conf.read_bytes()
    wt.integrate()
    wt.set_mode("off")
    assert conf.read_bytes() == before


def test_lock_refresh_without_cached_palette_asks_for_a_warm(home, monkeypatch):
    root, _, calls = home
    wt.integrate()
    calls.clear()
    wt.refresh("lock", mode="vivid", wait=1.0)
    assert ("warm",) in calls


@pytest.mark.parametrize("lua", [False, True])
def test_borders_change_live_in_either_config_format(home, lua):
    """Hyprland 0.57+ reads hyprland.lua and has no `keyword`: borders go through eval,
    and the Lua file is written next to the .conf either way."""
    root, _, calls = home
    if lua:
        (root / ".config/hypr/hyprland.lua").write_text("-- lua\n")
    wt.integrate()
    wt.set_mode("vivid")
    out = root / ".local/state/wallpaper-theme"
    assert "adc6ff" in (out / "hyprland.lua").read_text()
    assert "adc6ff" in (out / "hyprland.conf").read_text()
    hypr = [c for c in calls if c and c[0] == "hyprctl" and c[1:] != ("-j", "version")]
    if lua:
        assert hypr == [("hyprctl", "eval", wt._hyprland_lua_call(PALETTE))]
    else:
        assert [c[1] for c in hypr] == ["keyword", "keyword"]
    calls.clear()
    wt.set_mode("off")
    assert [c for c in calls if c and c[0] == "hyprctl"] == [("hyprctl", "reload")]
    assert (out / "hyprland.lua").read_text().strip().startswith("-- wallpaper-theme")


@pytest.mark.parametrize(("reply", "lua_file", "want"), [
    ('{"version": "0.57.0"}', False, True),
    ('{"version": "0.56.2"}', True, False),   # hyprland.lua already there, session not yet
    ("", True, True),                         # no answer: the file decides
])
def test_live_borders_follow_the_session_not_the_file(home, monkeypatch, reply, lua_file, want):
    root, _, _ = home
    if lua_file:
        (root / ".config/hypr/hyprland.lua").write_text("-- lua\n")
    monkeypatch.setattr(wt, "_run", lambda *cmd: type("R", (), {"stdout": reply})())
    assert wt._session_reads_lua() is want


@pytest.mark.parametrize("bad", ['#adc6ff") os.execute("id") --', "red", "#ADC6FF0", 7])
def test_colours_must_be_rrggbb(bad):
    data = json.loads(MATUGEN_JSON)
    data["colors"]["primary"] = {"dark": bad} if isinstance(data["colors"]["primary"], dict) else bad
    with pytest.raises(wt.ThemeError):
        wt.parse_matugen(json.dumps(data))


def test_a_spoiled_cache_is_not_trusted(home):
    assert not wt._valid_palette({**PALETTE, "primary": '#000000"); os.execute("id'})
    assert wt._valid_palette(PALETTE)



# ─────────────────────────── темы оформления ───────────────────────────

import themes as th  # noqa: E402

PANEL_TEMPLATE = {
    "theme.bar.background": "#000000", "theme.bar.buttons.background": "#1a1a1a",
    "theme.bar.buttons.icon": "#ffffff", "theme.bar.buttons.clock.icon": "#090909",
    "theme.bar.menus.text": "#cccccc", "theme.bar.menus.menu.dashboard.shortcuts.recording":
    "#5cff5c", "theme.bar.buttons.style": "default",
}


@pytest.fixture
def themed(home, monkeypatch, tmp_path):
    root, files, calls = home
    panel_dir = tmp_path / "hyprpanel-themes"
    panel_dir.mkdir()
    (panel_dir / "monochrome_vivid.json").write_text(json.dumps(PANEL_TEMPLATE))
    (panel_dir / "nord_vivid.json").write_text(json.dumps(
        {"theme.bar.background": "#2e3440", "theme.bar.buttons.icon": "#88c0d0"}))
    monkeypatch.setattr(th, "HYPRPANEL_THEMES", panel_dir)
    shuffles = []
    script = tmp_path / "wallpaper.sh"
    script.write_text(f"#!/bin/sh\necho \"$@\" >> {tmp_path}/shuffled\n")
    script.chmod(0o755)
    monkeypatch.setattr(wt, "WALLPAPER_SH", script)
    wt.integrate()
    return root, files, calls, tmp_path / "shuffled", shuffles


def _out(root, name):
    return (root / ".local/state/wallpaper-theme" / name).read_text(encoding="utf-8")


def test_every_preset_palette_is_complete_and_readable():
    for theme_id, info in th.PRESETS.items():
        palette = info["palette"]
        assert wt._valid_palette(palette), theme_id
        # Текст на фоне и текст на акценте должны читаться (WCAG AA для текста — 4.5).
        assert th.contrast(palette["on_surface"], palette["surface_container_lowest"]) >= 7, theme_id
        assert th.contrast(palette["primary"], palette["on_primary"]) >= 4.5, theme_id


def test_derived_palette_is_valid_and_picks_a_readable_text_on_accent():
    p = th.derive_palette("#ffcc00", "#101010", "#eeeeee")
    assert wt._valid_palette(p)
    assert p["on_primary"] == "#101010"  # на жёлтом читается тёмное
    assert th.derive_palette("#2040a0", "#101010", "#eeeeee")["on_primary"] == "#eeeeee"
    with pytest.raises(th.ThemeError):
        th.derive_palette("red", "#000", "#fff")


def test_old_mode_file_becomes_the_system_theme(home):
    root, _, _ = home
    (root / ".config/wallpaper-theme").mkdir(parents=True, exist_ok=True)
    (root / ".config/wallpaper-theme/mode").write_text("tinted\n")
    assert th.read_state()["system"] == th.WALLPAPER_TINTED
    assert wt.read_mode() == "tinted"


def test_a_preset_recolours_everything_and_monochrome_restores_every_byte(themed):
    root, files, calls, _, _ = themed
    integrated = _snapshot(root, files)
    wt.set_theme("nord")
    nord = th.PRESETS["nord"]["palette"]
    assert nord["primary"] in _out(root, "rofi.rasi")
    assert nord["primary"] in _out(root, "kitty.conf")
    assert nord["primary"] in _out(root, "settings-hub.css")
    assert nord["primary"].lstrip("#") in _out(root, "hyprland.conf")
    assert nord["surface_container_lowest"] in (root / ".config/gtk-4.0/gtk.css").read_text()
    panel = json.loads((root / ".config/hyprpanel/config.json").read_text())
    assert panel["theme.bar.background"] == "#2e3440"  # готовая тема панели
    assert panel["theme.matugen"] is False
    assert wt.read_mode() == "theme"
    wt.set_theme(th.MONOCHROME)
    after = _snapshot(root, files)
    for rel in files:
        assert after[rel] == integrated[rel], rel
    assert (root / ".config/hyprpanel/config.json").stat().st_mode & 0o777 == 0o600
    assert not (root / ".local/state/wallpaper-theme/hyprpanel-original.json").exists()
    assert _out(root, "settings-hub.css").count("\n") == 1


def test_preset_then_wallpaper_then_off_still_restores_the_panel(themed):
    root, files, _, _, _ = themed
    integrated = _snapshot(root, files)
    wt.set_theme("nord")
    wt.set_theme(th.WALLPAPER_VIVID)
    panel = json.loads((root / ".config/hyprpanel/config.json").read_text())
    assert panel["theme.matugen"] is True
    assert panel["theme.bar.background"] == "#000"  # цвета темы сняты, matugen сам
    wt.set_mode("off")
    assert _snapshot(root, files)[".config/hyprpanel/config.json"] == \
        integrated[".config/hyprpanel/config.json"]


def test_a_custom_theme_builds_panel_colours_from_the_palette(themed):
    root, _, _, _, _ = themed
    theme_id = th.save_custom("Синяя", "#7aa2f7", "#1a1b26", "#c0caf5")
    wt.set_theme(theme_id)
    p = th.fixed_palette(theme_id)
    panel = json.loads((root / ".config/hyprpanel/config.json").read_text())
    assert panel["theme.bar.background"] == p["surface_container_lowest"]
    assert panel["theme.bar.buttons.icon"] == p["primary"]
    assert panel["theme.bar.buttons.clock.icon"] == p["on_primary"]
    assert panel["theme.bar.menus.menu.dashboard.shortcuts.recording"] == "#5cff5c"
    assert "theme.bar.buttons.style" not in panel  # не цвет — выбор пользователя


def test_one_program_can_have_its_own_theme(themed):
    root, _, _, _, _ = themed
    wt.set_theme("nord")
    wt.set_target("rofi", "dracula")
    assert th.PRESETS["dracula"]["palette"]["primary"] in _out(root, "rofi.rasi")
    assert th.PRESETS["nord"]["palette"]["primary"] in _out(root, "kitty.conf")
    wt.set_theme("gruvbox")  # тема системы меняется, отдельная остаётся
    assert th.PRESETS["dracula"]["palette"]["primary"] in _out(root, "rofi.rasi")
    wt.set_target("rofi", "system")
    assert th.PRESETS["gruvbox"]["palette"]["primary"] in _out(root, "rofi.rasi")
    wt.set_target("kitty", th.MONOCHROME)  # Monochrome у одной программы = её файл пуст
    assert _out(root, "kitty.conf").count("\n") == 1


def test_a_wallpaper_change_with_a_fixed_theme_touches_nothing(themed):
    _, _, calls, _, _ = themed
    wt.set_theme("nord")
    calls.clear()
    assert wt.refresh("desktop") == []
    assert [c for c in calls if c and c[0] == "hyprctl"] == []


def test_nothing_on_screen_is_reloaded_when_off_stays_off(themed):
    _, _, calls, _, _ = themed
    calls.clear()
    wt.refresh("all")
    assert ("hyprctl", "reload") not in calls


def test_theme_wallpapers_go_to_the_pool_and_are_put_up(themed):
    root, _, _, shuffled, _ = themed
    folder = th.theme_wall_dir("nord")
    folder.mkdir(parents=True)
    (folder / "nord-01.jpg").write_bytes(b"x")
    lib = root / ".config/hypr/wallpapers/blue.png"
    lib.write_bytes(b"x")
    th.set_assigned("nord", lib, True)
    wt.set_theme("nord")
    pool = (root / ".local/state/hypr-wallpaper/pool.list").read_text().split()
    assert pool == [str(folder / "nord-01.jpg"), str(lib)]
    assert shuffled.read_text().split() == ["shuffle", "desktop", "lock", "sddm"]
    wt.set_wallpapers(False)
    assert not (root / ".local/state/hypr-wallpaper/pool.list").exists()
    shuffled.unlink()
    wt.set_theme("dracula")  # без обоев у темы: обои не трогаем
    assert not shuffled.exists()


def test_a_theme_without_wallpapers_removes_the_pool(themed):
    root, _, _, shuffled, _ = themed
    (root / ".local/state/hypr-wallpaper/pool.list").write_text("/old.jpg\n")
    wt.set_theme("dracula")
    assert not (root / ".local/state/hypr-wallpaper/pool.list").exists()
    assert not shuffled.exists()


def test_custom_theme_save_use_and_delete(themed):
    root, _, _, _, _ = themed
    theme_id = th.save_custom("Моя тема", "#ff8800", "#101418", "#e8e8e8")
    assert theme_id == "custom-moya-tema"
    assert th.save_custom("Моя тема", "#ff8800", "#101418", "#e8e8e8") == "custom-moya-tema-2"
    wt.set_theme(theme_id)
    assert "#ff8800" in _out(root, "rofi.rasi")
    th.delete_custom(theme_id)
    assert th.read_state()["system"] == th.MONOCHROME  # удалённая тема не ломает оформление
    with pytest.raises(th.ThemeError):
        th.delete_custom("nord")


def test_low_contrast_is_refused_on_save_but_an_old_theme_stays_listed(themed):
    with pytest.raises(th.ThemeError):
        th.save_custom("Серая", "#ff8800", "#404040", "#505050")
    # Тема, сохранённая до проверки (или правленая руками), не пропадает молча.
    path = th._custom_dir() / "custom-old.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"name": "Old", "accent": "#ff8800",
                                "background": "#404040", "text": "#505050"}))
    assert "custom-old" in th.custom_themes()


def test_broken_state_file_falls_back_to_monochrome(home):
    root, _, _ = home
    path = root / ".config/wallpaper-theme/theme.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"system": "no-such", "targets": {"rofi": "nope", "bad": "nord"}}')
    state = th.read_state()
    assert state == {"system": th.MONOCHROME, "targets": {}, "wallpapers": True}
    path.write_text("{not json")
    assert th.read_state()["system"] == th.MONOCHROME


def test_unknown_theme_and_target_are_refused(themed):
    with pytest.raises(wt.ThemeError):
        wt.set_theme("purple")
    with pytest.raises(wt.ThemeError):
        wt.set_target("firefox", "nord")


def test_random_theme_never_picks_the_current_one(themed):
    wt.set_theme("nord")
    picked = []

    class Rng:
        def choice(self, items):
            picked.extend(items)
            return items[0]
    wt.random_theme(rng=Rng())
    assert "nord" not in picked and picked


def test_matching_ignores_the_dark_background_and_follows_the_colour():
    nordish = [(0.7, "#101010"), (0.3, "#88c0d0")]
    assert min(th.PRESETS, key=lambda t: th.match_score(nordish, t)) == "nord"
    greenish = [(0.6, "#0a0a0a"), (0.4, "#a7c080")]
    assert min(th.PRESETS, key=lambda t: th.match_score(greenish, t)) == "everforest"
    assert th.match_score([(1.0, "#111111")], "nord") == float("inf")


def test_odd_values_in_the_state_file_do_not_break_anything(themed):
    root, _, _, _, _ = themed
    path = root / ".config/wallpaper-theme/theme.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"system": ["nord"], "targets": {"rofi": {}, "kitty": 5}}')
    assert th.read_state() == {"system": th.MONOCHROME, "targets": {}, "wallpapers": True}
    assert wt.refresh("all") == []


def test_a_corrupt_panel_originals_file_is_set_aside(themed):
    root, files, _, _, _ = themed
    wt.set_theme("nord")
    (root / ".local/state/wallpaper-theme/hyprpanel-original.json").write_text("[1, 2]")
    problems = wt.set_theme(th.MONOCHROME, quiet=True)
    assert any("испорчен" in p for p in problems)
    assert (root / ".local/state/wallpaper-theme/hyprpanel-original.json.bad").exists()
    assert wt.refresh("all") == []  # дальше не падает на каждой смене обоев


def test_undo_keeps_the_pictures(themed):
    root, _, _, shuffled, _ = themed
    folder = th.theme_wall_dir("nord")
    folder.mkdir(parents=True)
    (folder / "n.jpg").write_bytes(b"x")
    wt.set_theme("nord", keep_wallpapers=True)
    assert not shuffled.exists()
    assert (root / ".local/state/hypr-wallpaper/pool.list").exists()  # случайные — из темы
    wt.set_wallpapers(True, keep_wallpapers=True)
    assert not shuffled.exists()


def test_unreadable_custom_colours_are_refused():
    with pytest.raises(th.ThemeError):
        th.derive_palette("#ff0000", "#222222", "#262626")


def test_monochrome_gets_no_automatic_pictures(monkeypatch, tmp_path):
    grey = tmp_path / "grey.png"
    grey.write_bytes(b"x")
    monkeypatch.setattr(wt, "saturation", lambda image: 0.0)
    assert th.suggest_assignments([grey]) == {}


def test_rama_follows_the_theme_and_monochrome_removes_its_file(themed):
    root = themed[0]
    rama = root / ".config" / "rama" / "theme.json"
    wt.set_theme("nord")
    colors = json.loads(rama.read_text())
    nord = th.PRESETS["nord"]["palette"]
    assert colors["fg"] == nord["on_surface"] and colors["s2"] == nord["surface_container"]
    assert set(colors) == {"bg", "s1", "s2", "s3", "fg", "dim", "faint"}
    assert all(re.fullmatch(r"#[0-9a-f]{6}", v) for v in colors.values())
    wt.set_theme(th.MONOCHROME)
    assert not rama.exists()  # «Рама» back to her own black and white


def test_rama_captions_stay_readable_in_every_preset():
    for theme_id, info in th.PRESETS.items():
        colors = json.loads(wt.render_rama(info["palette"]))
        assert th.contrast(colors["faint"], colors["bg"]) >= 4.5, theme_id
