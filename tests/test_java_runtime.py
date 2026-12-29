"""Tests for Java runtime discovery, Minecraft version mapping, JVM presets, and safe JAR detection."""

from pathlib import Path
import stat

import pytest

from leoworld_control_center.core.java_runtime import (
    build_jvm_args,
    describe_jvm_args,
    detect_server_jars,
    discover_java_runtimes,
    parse_java_version_output,
    required_java_major,
    select_java_runtime,
)
from leoworld_control_center.models.profile import (
    ServerProfile,
    validate_cpu_nice,
    validate_ram_bounds,
    validate_server_jar,
)


@pytest.mark.parametrize(
    "sample,expected_major,expected_vendor",
    [
        ('openjdk version "25.0.1" 2025-10-21\nOpenJDK Runtime Environment (build 25.0.1+8)', 25, "OpenJDK"),
        ('openjdk version "21.0.5" 2024-10-15 LTS\nOpenJDK Runtime Environment Temurin-21.0.5+11', 21, "Temurin"),
        ('java version "21.0.4" 2024-07-16 LTS\nJava(TM) SE Runtime Environment Oracle GraalVM 21.0.4+8.1', 21, "GraalVM"),
        ('openjdk version "17.0.12" 2024-07-16\nOpenJDK Runtime Environment (Red_Hat-17.0.12.0.7-1)', 17, "OpenJDK"),
        ('java version "1.8.0_421"\nJava(TM) SE Runtime Environment', 8, "Oracle"),
    ],
)
def test_parse_java_version_output_formats(sample, expected_major, expected_vendor):
    major, raw, vendor = parse_java_version_output(sample)
    assert major == expected_major
    assert raw
    assert vendor == expected_vendor


def test_parse_java_version_output_invalid():
    assert parse_java_version_output("not java at all") == (None, "", "")


@pytest.mark.parametrize(
    "mc_version,expected",
    [
        ("26.4", 25),
        ("26.1", 25),
        ("1.21.4", 21),
        ("1.20.6", 21),
        ("1.20.5", 21),
        ("1.20.4", 17),
        ("1.19.2", 17),
        ("1.18.2", 17),
        ("1.17.1", 16),
        ("1.16.5", 8),
        ("1.12.2", 8),
        ("custom-snapshot", None),
        ("", None),
    ],
)
def test_required_java_major(mc_version, expected):
    assert required_java_major(mc_version) == expected


def test_build_jvm_args_presets_and_fallbacks():
    base = ServerProfile(
        profile_id="smp",
        name="SMP",
        server_dir="/tmp/smp",
        runner_mode="managed_process",
        server_jar="server.jar",
        min_ram_mib=1024,
        max_ram_mib=4096,
        jvm_preset="host_play_zgc",
    )

    # Java 25 -> ZGC + SoftMaxHeapSize (80% of 4096 = 3277M), no deprecated ZGenerational
    args_25 = build_jvm_args(base, 25)
    assert "-Xms1024M" in args_25
    assert "-Xmx4096M" in args_25
    assert "-XX:+UseZGC" in args_25
    assert "-XX:+ZGenerational" not in args_25
    assert "-XX:SoftMaxHeapSize=3277M" in args_25

    # Java 21 -> ZGC + ZGenerational + SoftMaxHeapSize
    args_21 = build_jvm_args(base, 21)
    assert "-XX:+UseZGC" in args_21
    assert "-XX:+ZGenerational" in args_21
    assert "-XX:SoftMaxHeapSize=3277M" in args_21

    # Java 17 -> safe G1GC fallback with clear note
    args_17, note_17 = describe_jvm_args(base, 17)
    assert "-XX:+UseZGC" not in args_17
    assert "-XX:+UseG1GC" in args_17
    assert "Java 17" in note_17

    # Small heap (<2048M) omits SoftMaxHeapSize
    small_zgc = ServerProfile.from_mapping({**base.to_dict(), "max_ram_mib": 1536})
    assert all(not a.startswith("-XX:SoftMaxHeapSize=") for a in build_jvm_args(small_zgc, 25))

    # Aikar G1GC preset
    aikar = ServerProfile.from_mapping({**base.to_dict(), "jvm_preset": "aikar_g1gc"})
    aikar_args = build_jvm_args(aikar, 21)
    assert "-XX:+UseG1GC" in aikar_args
    assert "-XX:G1HeapRegionSize=8M" in aikar_args
    assert "-XX:MaxTenuringThreshold=1" in aikar_args

    # Minimal preset
    minimal = ServerProfile.from_mapping({**base.to_dict(), "jvm_preset": "minimal"})
    assert build_jvm_args(minimal, 25) == ["-Xms1024M", "-Xmx4096M"]


def test_discover_and_select_java_runtimes_deduplicates_symlinks(tmp_path):
    j21 = tmp_path / "jdk21" / "java"
    j21.parent.mkdir(parents=True)
    j21.write_text("#!/bin/sh\n", encoding="utf-8")
    j21.chmod(j21.stat().st_mode | stat.S_IXUSR)

    j25 = tmp_path / "jdk25" / "java"
    j25.parent.mkdir(parents=True)
    j25.write_text("#!/bin/sh\n", encoding="utf-8")
    j25.chmod(j25.stat().st_mode | stat.S_IXUSR)

    alias = tmp_path / "java-link"
    alias.symlink_to(j21)

    outputs = {
        str(j21): 'openjdk version "21.0.5" 2024-10-15\nOpenJDK Temurin',
        str(j25): 'openjdk version "25.0.1" 2025-10-21\nOpenJDK',
    }

    found = discover_java_runtimes(
        candidate_paths=[(str(j21), "system_jvm"), (str(alias), "path"), (str(j25), "zephyr")],
        version_runner=lambda path: outputs.get(path, ""),
    )
    assert len(found) == 2
    assert found[0].major_version == 25
    assert found[1].major_version == 21

    picked_21 = select_java_runtime(found, mc_version="1.21.4")
    assert picked_21 is not None and picked_21.major_version == 21
    picked_25 = select_java_runtime(found, mc_version="26.4")
    assert picked_25 is not None and picked_25.major_version == 25


def test_detect_server_jars_prioritizes_and_rejects_symlinks(tmp_path):
    (tmp_path / "fabric-installer-1.0.jar").write_bytes(b"jar")
    (tmp_path / "server.jar").write_bytes(b"jar")
    (tmp_path / "paper-1.21.4.jar").write_bytes(b"jar")
    (tmp_path / "fabric-server-launch.jar").write_bytes(b"jar")

    outside = tmp_path.parent / f"{tmp_path.name}-outside.jar"
    outside.write_bytes(b"jar")
    (tmp_path / "escape.jar").symlink_to(outside)

    detected = detect_server_jars(tmp_path)
    assert detected[0] == "fabric-server-launch.jar"
    assert "paper-1.21.4.jar" in detected
    assert "server.jar" in detected
    assert "fabric-installer-1.0.jar" not in detected
    assert "escape.jar" not in detected

    outside.unlink(missing_ok=True)


def test_profile_batch4b_validators_and_backward_compat():
    assert validate_server_jar("fabric-server-launch.jar") == "fabric-server-launch.jar"
    for bad in ("../evil.jar", "/abs/server.jar", "sub\\server.jar", "notajar.txt"):
        with pytest.raises(ValueError):
            validate_server_jar(bad)

    assert validate_ram_bounds(1024, 4096) == (1024, 4096)
    with pytest.raises(ValueError):
        validate_ram_bounds(4096, 2048)
    with pytest.raises(ValueError):
        validate_ram_bounds(256, 2048)
    with pytest.raises(ValueError):
        validate_cpu_nice(20)
    with pytest.raises(ValueError):
        validate_cpu_nice(-1)

    # Legacy dict without new fields still loads cleanly
    legacy = ServerProfile.from_mapping({
        "profile_id": "legacy",
        "name": "Legacy",
        "server_dir": "/tmp/legacy",
    })
    assert legacy.server_jar == ""
    assert legacy.min_ram_mib == 1024
    assert legacy.max_ram_mib == 4096
    assert legacy.jvm_preset == "host_play_zgc"
    assert legacy.cpu_nice == 5
