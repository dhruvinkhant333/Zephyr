"""Tests for safe atomic config/whitelist writer and Host+Play settings validation."""

from datetime import datetime
import json
import os
from pathlib import Path

import pytest

from leoworld_control_center.core.config_writer import (
    apply_config_plan,
    plan_laptop_host_play_preset,
    plan_server_properties_edit,
    plan_whitelist_add,
    plan_whitelist_remove,
)
from leoworld_control_center.core.players import compute_offline_uuid
from leoworld_control_center.models.config_edits import (
    LAPTOP_HOST_PLAY_PRESET,
    SafeServerTuning,
)
from leoworld_control_center.models.settings import AppSettings


FIXED_NOW = datetime(2026, 12, 29, 18, 30, 0)


def _write_sample_props(server_dir: Path, extra: str = "") -> Path:
    props = server_dir / "server.properties"
    content = (
        "# Minecraft server properties\r\n"
        "# Keep this comment intact\r\n"
        "server-ip=127.0.0.1\r\n"
        "server-port=25565\r\n"
        "online-mode=false\r\n"
        "max-players=5\r\n"
        "view-distance=10\r\n"
        "simulation-distance=10\r\n"
        "difficulty=normal\r\n"
        "white-list=false\r\n"
        "motd=Hello LeoWorld\r\n"
        f"{extra}"
    )
    props.write_bytes(content.encode("utf-8"))
    return props


def test_server_properties_edit_preserves_comments_unrelated_keys_and_creates_backup(tmp_path):
    props = _write_sample_props(tmp_path)
    orig_text = props.read_text(encoding="utf-8")

    plan = plan_server_properties_edit(
        tmp_path,
        SafeServerTuning(
            max_players=8,
            view_distance=8,
            simulation_distance=6,
            difficulty="hard",
            white_list=True,
            enforce_whitelist=True,  # absent in original -> appended cleanly
        ),
        hardware_profile="laptop_host_play",
    )
    assert plan.has_changes is True
    assert plan.requires_restart is True
    assert "max-players: 5  ->  8" in plan.diff_text
    assert "enforce-whitelist: <unset>  ->  true" in plan.diff_text
    assert any("Restart" in w for w in plan.warnings)

    result = apply_config_plan(tmp_path, plan, now_fn=lambda: FIXED_NOW)
    assert result.success is True
    assert result.verified is True
    assert result.backup_path
    backup = Path(result.backup_path)
    assert backup.exists()
    assert backup.name.startswith("server.properties.pre-change-20261229-183000")
    assert backup.read_text(encoding="utf-8") == orig_text

    updated = props.read_text(encoding="utf-8")
    assert "# Minecraft server properties" in updated
    assert "# Keep this comment intact" in updated
    assert "server-ip=127.0.0.1" in updated
    assert "server-port=25565" in updated
    assert "motd=Hello LeoWorld" in updated
    assert "max-players=8" in updated
    assert "view-distance=8" in updated
    assert "simulation-distance=6" in updated
    assert "difficulty=hard" in updated
    assert "white-list=true" in updated
    assert "enforce-whitelist=true" in updated
    assert list(tmp_path.glob(".server.properties-*.tmp")) == []


def test_laptop_host_play_preset_and_max_players_warning(tmp_path):
    _write_sample_props(tmp_path)

    preset_plan = plan_laptop_host_play_preset(tmp_path)
    assert preset_plan.has_changes is True
    keys = {d.key: d.proposed for d in preset_plan.diffs}
    assert keys == {
        "max-players": str(LAPTOP_HOST_PLAY_PRESET.max_players),
        "view-distance": str(LAPTOP_HOST_PLAY_PRESET.view_distance),
        "simulation-distance": str(LAPTOP_HOST_PLAY_PRESET.simulation_distance),
    }

    high_plan = plan_server_properties_edit(
        tmp_path,
        SafeServerTuning(max_players=12),
        hardware_profile="laptop_host_play",
    )
    assert any("exceeds the recommended 8 players" in w for w in high_plan.warnings)

    dedi_plan = plan_server_properties_edit(
        tmp_path,
        SafeServerTuning(max_players=12),
        hardware_profile="dedicated_high_spec",
    )
    assert not any("exceeds the recommended" in w for w in dedi_plan.warnings)


def test_server_properties_rejects_invalid_values_and_missing_file(tmp_path):
    with pytest.raises(ValueError, match="does not exist"):
        plan_server_properties_edit(tmp_path, SafeServerTuning(max_players=6))

    _write_sample_props(tmp_path)
    for bad in (
        SafeServerTuning(max_players=0),
        SafeServerTuning(max_players=101),
        SafeServerTuning(max_players=True),  # type: ignore[arg-type]
        SafeServerTuning(view_distance=3),
        SafeServerTuning(view_distance=17),
        SafeServerTuning(simulation_distance=3),
        SafeServerTuning(simulation_distance=13),
        SafeServerTuning(difficulty="impossible"),
    ):
        with pytest.raises(ValueError):
            plan_server_properties_edit(tmp_path, bad)


def test_whitelist_add_remove_exact_case_and_conflict_warning(tmp_path):
    _write_sample_props(tmp_path)
    wl_path = tmp_path / "whitelist.json"
    lower_uuid = compute_offline_uuid("playerone")
    wl_path.write_text(
        json.dumps([{"uuid": lower_uuid, "name": "playerone"}], indent=2) + "\n",
        encoding="utf-8",
    )

    # Adding exact-case PlayerOne warns about case conflict and preserves playerone
    add_plan = plan_whitelist_add(tmp_path, "PlayerOne")
    assert add_plan.has_changes is True
    assert any("Different casing" in w for w in add_plan.warnings)
    res = apply_config_plan(tmp_path, add_plan, now_fn=lambda: FIXED_NOW)
    assert res.success is True
    assert res.verified is True
    assert Path(res.backup_path).exists()

    entries = json.loads(wl_path.read_text(encoding="utf-8"))
    assert len(entries) == 2
    by_name = {e["name"]: e["uuid"] for e in entries}
    assert by_name["playerone"] == lower_uuid
    assert by_name["PlayerOne"] == compute_offline_uuid("PlayerOne")

    # Duplicate exact-case add is a no-op
    dup_plan = plan_whitelist_add(tmp_path, "PlayerOne")
    assert dup_plan.has_changes is False

    # Removing non-matching casing leaves existing entries untouched with warning
    miss_plan = plan_whitelist_remove(tmp_path, "PLAYERONE")
    assert miss_plan.has_changes is False
    assert any("Different casing" in w for w in miss_plan.warnings)

    # Removing exact-case PlayerOne leaves playerone intact
    rm_plan = plan_whitelist_remove(tmp_path, "PlayerOne")
    assert rm_plan.has_changes is True
    rm_res = apply_config_plan(tmp_path, rm_plan, now_fn=lambda: FIXED_NOW)
    assert rm_res.success is True
    remaining = json.loads(wl_path.read_text(encoding="utf-8"))
    assert remaining == [{"uuid": lower_uuid, "name": "playerone"}]


def test_whitelist_online_mode_and_invalid_inputs_rejected(tmp_path):
    props = tmp_path / "server.properties"
    props.write_text("online-mode=true\nserver-ip=127.0.0.1\n", encoding="utf-8")

    with pytest.raises(ValueError, match="online-mode=true"):
        plan_whitelist_add(tmp_path, "PlayerOne")

    # Explicit valid UUID works in online-mode=true
    ok_plan = plan_whitelist_add(
        tmp_path,
        "PlayerOne",
        explicit_uuid="12345678-1234-5678-1234-567812345678",
    )
    assert ok_plan.has_changes is True

    with pytest.raises(ValueError, match="Username must be"):
        plan_whitelist_add(tmp_path, "bad name; rm -rf")

    # Malformed whitelist.json rejected
    (tmp_path / "whitelist.json").write_text("{not-json", encoding="utf-8")
    with pytest.raises(ValueError, match="malformed JSON"):
        plan_whitelist_add(tmp_path, "PlayerOne", online_mode=False)


def test_rejects_symlinks_traversal_and_forbidden_auth_files(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    real_props = outside / "server.properties"
    real_props.write_text("max-players=5\n", encoding="utf-8")

    server_dir = tmp_path / "server"
    server_dir.mkdir()

    # Symlinked server.properties rejected
    os.symlink(real_props, server_dir / "server.properties")
    with pytest.raises(ValueError, match="symlink"):
        plan_server_properties_edit(server_dir, SafeServerTuning(max_players=8))

    # Symlinked whitelist.json rejected
    real_wl = outside / "whitelist.json"
    real_wl.write_text("[]\n", encoding="utf-8")
    os.symlink(real_wl, server_dir / "whitelist.json")
    with pytest.raises(ValueError, match="symlink"):
        plan_whitelist_add(server_dir, "FriendOne", online_mode=False)

    # Symlinked server_dir rejected
    sym_dir = tmp_path / "sym-server"
    os.symlink(server_dir, sym_dir)
    with pytest.raises(ValueError, match="symlinked server directory"):
        plan_server_properties_edit(sym_dir, SafeServerTuning(max_players=8))

    # Auth secret file path rejected in apply_config_plan
    secret_file = server_dir / "offline-utils-auth.json"
    secret_file.write_text('{"never":"read"}\n', encoding="utf-8")
    fake_plan = plan_whitelist_add(outside, "FriendOne", online_mode=False)
    # Tamper target path to forbidden filename
    from dataclasses import replace

    tampered = replace(fake_plan, target_path=str(secret_file))
    res = apply_config_plan(server_dir, tampered)
    assert res.success is False
    assert "forbidden" in res.message.lower()


def test_settings_host_play_defaults_backward_compat_and_validation():
    legacy = {
        "theme": "slate",
        "refresh_interval_seconds": 10,
    }
    migrated = AppSettings.from_mapping(legacy)
    assert migrated.ui_mode == "simple"
    assert migrated.hardware_profile == "laptop_host_play"
    assert migrated.host_ram_warn_gib == 4

    custom = AppSettings.from_mapping({
        "ui_mode": "advanced",
        "hardware_profile": "dedicated_high_spec",
        "host_ram_warn_gib": 6,
    })
    assert custom.ui_mode == "advanced"
    assert custom.hardware_profile == "dedicated_high_spec"
    assert custom.host_ram_warn_gib == 6
    assert custom.to_dict()["ui_mode"] == "advanced"
    assert custom.to_dict()["hardware_profile"] == "dedicated_high_spec"
    assert custom.to_dict()["host_ram_warn_gib"] == 6

    invalid = AppSettings.from_mapping({
        "ui_mode": "expert",
        "hardware_profile": "toaster",
        "host_ram_warn_gib": True,
    })
    assert invalid.ui_mode == "simple"
    assert invalid.hardware_profile == "laptop_host_play"
    assert invalid.host_ram_warn_gib == 4
