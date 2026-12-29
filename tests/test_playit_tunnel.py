"""Offline tests for PlayitTunnelService, IPC parsing, safety gate, and InviteFriendsDialog tunnel controls."""

from pathlib import Path
import stat
import sys
import textwrap

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from leoworld_control_center.core.playit_tunnel import (
    PlayitTunnelService,
    evaluate_tunnel_safety_gate,
    find_playit_binary,
    parse_playit_ipc_line,
)
from leoworld_control_center.core.server_config import ServerConfigInfo
from leoworld_control_center.models.tunnel import TunnelState, TunnelStatus
from leoworld_control_center.ui.components.invite_dialog import InviteFriendsDialog
from leoworld_control_center.ui.pages.overview_page import OverviewPage


def _write_mock_playit(path: Path, body: str) -> Path:
    script = f"#!{sys.executable}\n" + textwrap.dedent(body)
    path.write_text(script, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def _wait_until(predicate, timeout_ms: int = 5000) -> bool:
    app = QApplication.instance() or QApplication([])
    loop = QEventLoop()
    timer = QTimer()
    timer.setInterval(20)
    elapsed = [0]

    def tick():
        elapsed[0] += 20
        if predicate() or elapsed[0] >= timeout_ms:
            timer.stop()
            loop.quit()

    timer.timeout.connect(tick)
    timer.start()
    loop.exec()
    app.processEvents()
    return predicate()


def test_evaluate_tunnel_safety_gate():
    unsafe = ServerConfigInfo(
        server_dir="/tmp/s",
        properties_path="/tmp/s/server.properties",
        exists=True,
        online_mode=False,
        whitelist=False,
    )
    allowed, reason = evaluate_tunnel_safety_gate(unsafe)
    assert allowed is False
    assert "Friends-Only Mode" in reason

    safe_offline = ServerConfigInfo(
        server_dir="/tmp/s",
        properties_path="/tmp/s/server.properties",
        exists=True,
        online_mode=False,
        whitelist=True,
    )
    assert evaluate_tunnel_safety_gate(safe_offline)[0] is True

    online = ServerConfigInfo(
        server_dir="/tmp/s",
        properties_path="/tmp/s/server.properties",
        exists=True,
        online_mode=True,
        whitelist=False,
    )
    assert evaluate_tunnel_safety_gate(online)[0] is True


def test_parse_playit_ipc_line_strips_secrets_and_guards_urls():
    parsed = parse_playit_ipc_line(
        '{"event":"claim_required","claim_url":"https://playit.gg/claim/abc","secret_key":"TOPSECRET","token":"tskey-123"}'
    )
    assert parsed is not None
    assert parsed["event"] == "claim_required"
    assert parsed["claim_url"] == "https://playit.gg/claim/abc"
    assert "TOPSECRET" not in str(parsed)
    assert "tskey-123" not in str(parsed)

    # Non-https claim URL rejected
    bad_url = parse_playit_ipc_line('{"event":"claim_required","claim_url":"http://evil.test"}')
    assert bad_url is not None and bad_url["claim_url"] == ""

    assert parse_playit_ipc_line("not json") is None


def test_find_playit_binary_rejects_flag_injection(tmp_path):
    assert find_playit_binary("-malicious") == ""
    assert find_playit_binary(str(tmp_path / "missing")) == ""
    fake_bin = _write_mock_playit(tmp_path / "playitd", "import sys\nsys.exit(0)\n")
    assert find_playit_binary(str(fake_bin)) == str(fake_bin)


def test_playit_tunnel_service_ipc_lifecycle_and_never_reads_secret(tmp_path):
    _app = QApplication.instance() or QApplication([])
    mock_bin = _write_mock_playit(
        tmp_path / "playitd",
        """
        import json, sys
        print(json.dumps({"event": "claim_required", "claim_url": "https://playit.gg/claim/demo"}), flush=True)
        print(json.dumps({"event": "connected", "public_address": "demo.joinmc.link:25565", "secret_token": "DO_NOT_LEAK"}), flush=True)
        # Wait for EOF on stdin (closeWriteChannel graceful shutdown)
        sys.stdin.read()
        sys.exit(0)
        """,
    )
    tunnels_root = tmp_path / "tunnels"
    secret_dir = tunnels_root / "prof-1"
    secret_dir.mkdir(parents=True)
    secret_file = secret_dir / "playit.toml"
    secret_file.write_text('secret_key = "SUPER_SECRET_VALUE"\n', encoding="utf-8")

    svc = PlayitTunnelService(
        tunnels_root=tunnels_root,
        configured_binary=str(mock_bin),
        stop_timeout_ms=2000,
    )
    seen_states: list[TunnelStatus] = []
    svc.status_changed.connect(seen_states.append)

    # Blocked when offline-mode + whitelist off
    unsafe = ServerConfigInfo(
        server_dir=str(tmp_path),
        properties_path=str(tmp_path / "server.properties"),
        exists=True,
        online_mode=False,
        whitelist=False,
    )
    assert svc.start_tunnel("prof-1", server_config=unsafe) is False
    assert svc.status.state == TunnelState.ERROR

    # Allowed when whitelist is on
    safe = ServerConfigInfo(
        server_dir=str(tmp_path),
        properties_path=str(tmp_path / "server.properties"),
        exists=True,
        online_mode=False,
        whitelist=True,
    )
    assert svc.start_tunnel("prof-1", server_config=safe) is True
    assert _wait_until(lambda: svc.status.state == TunnelState.CONNECTED)
    assert svc.status.public_address == "demo.joinmc.link:25565"
    assert any(s.state == TunnelState.CLAIM_REQUIRED for s in seen_states)
    assert all("SUPER_SECRET_VALUE" not in repr(s) for s in seen_states)
    assert all("DO_NOT_LEAK" not in repr(s) for s in seen_states)

    # Graceful shutdown closes stdin
    svc.stop_tunnel()
    assert _wait_until(lambda: not svc.is_running)
    assert svc.status.state == TunnelState.STOPPED
    svc.cleanup()


def test_invite_dialog_and_overview_reflect_tunnel_state_and_safety_gate():
    _app = QApplication.instance() or QApplication([])
    ov = OverviewPage()
    ov.update_tunnel_status(
        TunnelStatus(
            state=TunnelState.CONNECTED,
            binary_path="/usr/bin/playitd",
            public_address="friends.joinmc.link:25565",
        ),
        allowed=True,
    )
    assert ov.tunnel_active_badge.isHidden() is False
    assert ov._join_address == "friends.joinmc.link:25565"
    assert ov._join_mode == "Public Tunnel (playit.gg)"

    dlg_blocked = InviteFriendsDialog(
        join_address="127.0.0.1:25565",
        join_mode="Local-Only",
        online_mode=False,
        whitelist_enabled=False,
        tunnel_status=TunnelStatus(state=TunnelState.STOPPED, binary_path="/usr/bin/playitd"),
        tunnel_allowed=False,
        tunnel_block_reason="Enable Friends-Only Mode first.",
    )
    assert dlg_blocked.start_tunnel_button.isEnabled() is False
    assert dlg_blocked.tunnel_gate_label.isHidden() is False

    dlg_live = ov.build_invite_dialog()
    assert dlg_live.mode_badge.text() == "Public Tunnel (playit.gg)"
    assert dlg_live.copy_tunnel_button.isHidden() is False
    assert dlg_live.local_only_note.isHidden() is True
