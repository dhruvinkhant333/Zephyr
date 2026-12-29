"""Tests for read-only host memory parsing, Host+Play headroom, and server readiness."""

from leoworld_control_center.core.host_resources import (
    DEFAULT_HOST_PLAY_MIN_AVAILABLE_BYTES,
    classify_server_readiness,
    evaluate_host_play_headroom,
    parse_meminfo,
    read_host_memory,
)
from leoworld_control_center.models.performance import HostMemoryStatus
from leoworld_control_center.models.server_status import (
    ServerProcessHealth,
    ServerReadiness,
    ServerStatus,
)


def test_parse_meminfo_valid_and_units():
    sample = (
        "MemTotal:       16384000 kB\n"
        "MemFree:         2048000 kB\n"
        "MemAvailable:    8192000 kB\n"
        "Buffers:          102400 kB\n"
    )
    mem = parse_meminfo(sample)
    assert mem.is_available is True
    assert mem.error == ""
    assert mem.total_bytes == 16384000 * 1024
    assert mem.available_bytes == 8192000 * 1024
    assert mem.used_bytes == 8192000 * 1024
    assert mem.used_percent == 50.0
    assert mem.total_gib is not None and mem.total_gib > 15.0

    # MiB and B units also handled
    mem_mixed = parse_meminfo("MemTotal: 8192 MiB\nMemAvailable: 2048 MiB\n")
    assert mem_mixed.total_bytes == 8192 * 1024 * 1024
    assert mem_mixed.available_bytes == 2048 * 1024 * 1024

    mem_bytes = parse_meminfo("MemTotal: 1000 B\nMemAvailable: 250 B\n")
    assert mem_bytes.total_bytes == 1000
    assert mem_bytes.available_bytes == 250


def test_parse_meminfo_missing_or_invalid_values():
    missing = parse_meminfo("MemTotal: 16384000 kB\n")
    assert missing.is_available is False
    assert missing.available_bytes is None
    assert "missing" in missing.error.lower()

    zero_total = parse_meminfo("MemTotal: 0 kB\nMemAvailable: 0 kB\n")
    assert zero_total.is_available is False
    assert "invalid" in zero_total.error.lower()


def test_read_host_memory_injected_path_and_missing_file(tmp_path):
    meminfo = tmp_path / "meminfo"
    meminfo.write_text(
        "MemTotal:       32768000 kB\nMemAvailable:   12288000 kB\n",
        encoding="utf-8",
    )
    mem = read_host_memory(meminfo)
    assert mem.is_available is True
    assert mem.total_bytes == 32768000 * 1024
    assert mem.available_bytes == 12288000 * 1024

    missing = read_host_memory(tmp_path / "does-not-exist")
    assert missing.is_available is False
    assert "unable to read" in missing.error.lower()


def test_evaluate_host_play_headroom_thresholds():
    plenty = HostMemoryStatus(
        total_bytes=16 * 1024 ** 3,
        available_bytes=6 * 1024 ** 3,
    )
    ok = evaluate_host_play_headroom(plenty)
    assert ok.sufficient is True
    assert ok.min_available_bytes == DEFAULT_HOST_PLAY_MIN_AVAILABLE_BYTES
    assert ok.warning == ""

    tight = HostMemoryStatus(
        total_bytes=16 * 1024 ** 3,
        available_bytes=2 * 1024 ** 3,
    )
    low = evaluate_host_play_headroom(tight)
    assert low.sufficient is False
    assert "2.00 GiB" in low.warning
    assert "4.00 GiB" in low.warning

    # Custom threshold allows tighter budget
    custom = evaluate_host_play_headroom(tight, min_available_bytes=1 * 1024 ** 3)
    assert custom.sufficient is True
    assert custom.warning == ""

    # Unavailable memory returns None (never fabricates ok/warning)
    unknown = evaluate_host_play_headroom(HostMemoryStatus(error="unreadable"))
    assert unknown.sufficient is None
    assert unknown.warning == "unreadable"


def test_classify_server_readiness_all_states():
    assert classify_server_readiness(None) == ServerReadiness.UNKNOWN
    assert (
        classify_server_readiness(ServerStatus(active_state="weird"))
        == ServerReadiness.UNKNOWN
    )
    assert (
        classify_server_readiness(ServerStatus(active_state="inactive"))
        == ServerReadiness.STOPPED
    )
    assert (
        classify_server_readiness(ServerStatus(active_state="deactivating"))
        == ServerReadiness.STOPPING
    )
    assert (
        classify_server_readiness(ServerStatus(active_state="failed"))
        == ServerReadiness.FAILED
    )
    assert (
        classify_server_readiness(ServerStatus(active_state="activating"))
        == ServerReadiness.STARTING_LOADING_WORLD
    )
    assert (
        classify_server_readiness(ServerStatus(active_state="reloading"))
        == ServerReadiness.STARTING_LOADING_WORLD
    )
    # Active without SLP or listening port is still loading the world
    assert (
        classify_server_readiness(ServerStatus(active_state="active"))
        == ServerReadiness.STARTING_LOADING_WORLD
    )
    assert (
        classify_server_readiness(
            ServerStatus(active_state="active"),
            ServerProcessHealth(slp_available=False),
            port_listening=False,
        )
        == ServerReadiness.STARTING_LOADING_WORLD
    )
    # Ready once SLP succeeds or port is confirmed listening
    assert (
        classify_server_readiness(
            ServerStatus(active_state="active"),
            ServerProcessHealth(slp_available=True),
        )
        == ServerReadiness.READY_FOR_PLAYERS
    )
    assert (
        classify_server_readiness(
            ServerStatus(active_state="active"),
            ServerProcessHealth(slp_available=False),
            port_listening=True,
        )
        == ServerReadiness.READY_FOR_PLAYERS
    )
