from PySide6.QtWidgets import QGridLayout, QLabel

from zephyr.ui.components import Card, InfoBanner, KeyValueGrid, StatusBadge
from zephyr.ui.pages.base import BasePage


def _body_label(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    return label


def _muted_label(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("muted")
    label.setWordWrap(True)
    return label


class GuidePage(BasePage):
    """Read-only, beginner-friendly in-app user guide visible in Simple and Advanced modes."""

    def __init__(self, parent=None):
        super().__init__(
            "User Guide",
            "Plain-language help for starting, sharing, backing up, and fixing your Minecraft server.",
            parent,
        )

        self.intro_banner = InfoBanner(
            "New to hosting? You only need Simple Mode (Overview, Players, Backups, Settings, and this Guide) "
            "for everyday play. Nothing on this page changes your server.",
            "info",
        )
        self.page_layout.addWidget(self.intro_banner)

        # 1. Quick Start
        self.quick_start_card = Card(
            "1. QUICK START",
            accessory=StatusBadge("First Time", "success"),
        )
        self.quick_start_card.body_layout.addWidget(
            _body_label(
                "• Use the + button in the top-left sidebar (next to the server dropdown) to either "
                "Create a New Server or Import an Existing Server folder."
            )
        )
        self.quick_start_card.body_layout.addWidget(
            _body_label(
                "• Switch between servers anytime using the dropdown at the top of the sidebar. "
                "Stop the running server before switching so you never leave an extra copy running."
            )
        )
        self.quick_start_card.body_layout.addWidget(
            _body_label(
                "• Before your first launch, double-check that your server folder has the Minecraft "
                "EULA accepted (eula=true in eula.txt) and a server JAR selected in Settings."
            )
        )
        self.quick_start_card.body_layout.addWidget(
            _muted_label(
                "Tip: When creating a new server, Zephyr can also grab a matching Java version for you "
                "automatically so you do not have to hunt for downloads."
            )
        )
        self.page_layout.addWidget(self.quick_start_card)

        # 2. Daily Play Flow
        self.daily_flow_card = Card(
            "2. DAILY PLAY FLOW",
            accessory=StatusBadge("Everyday", "info"),
        )
        daily_steps = KeyValueGrid()
        daily_steps.add_row(
            "start",
            "Step 1 — Start",
            "Open Overview and click Start Session. Confirm the prompt and give the world a few seconds to load.",
        )
        daily_steps.add_row(
            "ready",
            "Step 2 — Join",
            "Wait until the badge turns green and says Ready for Players. Click Copy Join Address and paste it into Minecraft Multiplayer.",
        )
        daily_steps.add_row(
            "save",
            "Step 3 — Save (Optional)",
            "While playing, you can click Save World on Overview to trigger a quick world save without stopping.",
        )
        daily_steps.add_row(
            "stop",
            "Step 4 — Stop Cleanly",
            "When you are done, always click Stop Session on Overview and wait for it to finish. "
            "Do not force-close the app window so your world saves cleanly with zero lost progress.",
        )
        self.daily_flow_card.body_layout.addWidget(daily_steps)
        self.page_layout.addWidget(self.daily_flow_card)

        # 3. Playing with Friends
        self.friends_card = Card(
            "3. PLAYING WITH FRIENDS",
            accessory=StatusBadge("Safety First", "warning"),
        )
        self.friends_card.body_layout.addWidget(
            _body_label(
                "• Click Invite Friends on Overview to see your join address and safe sharing options. "
                "By default, your server is Local-Only — only Minecraft running on this computer can connect."
            )
        )
        self.friends_card.body_layout.addWidget(
            _body_label(
                "• Easiest way: click Invite Friends on Overview and use the built-in playit.gg Tunnel "
                "(Recommended · 1-Click · Auto-Off). No terminal, no sudo, and it shuts off automatically "
                "when you stop the server."
            )
        )
        self.friends_card.body_layout.addWidget(
            _body_label(
                "• Optional private VPN: if you prefer Tailscale, you only need it on while playing with friends. "
                "Use the Copy Turn ON Command / Copy Turn OFF Command buttons in Invite Friends or the Network tab "
                "to paste into a terminal anytime."
            )
        )
        self.friends_card.body_layout.addWidget(
            _body_label(
                "• Add every friend's exact Minecraft username in the Players tab (Allowed Friends / Whitelist). "
                "Capitalization matters! In offline mode, usernames are not verified by Microsoft, so keeping "
                "the whitelist turned ON prevents strangers from joining with your name or griefing your world."
            )
        )
        self.friends_card.body_layout.addWidget(
            _muted_label(
                "Safety check: Zephyr blocks public playit.gg tunnels on offline-mode servers until "
                "the Friends-Only whitelist is enabled."
            )
        )
        self.friends_card.body_layout.addWidget(
            _muted_label(
                "Privacy note: Zephyr never starts, stops, or modifies Tailscale — it only reads status "
                "when Strict Privacy Mode is off. Turn on Strict Privacy Mode in Settings to disable "
                "all Tailscale checks and hide Tailnet addresses."
            )
        )
        self.page_layout.addWidget(self.friends_card)

        # 4. Backups & Safe Restore
        self.backups_card = Card(
            "4. BACKUPS & SAFE RESTORE",
            accessory=StatusBadge("Protected", "success"),
        )
        backup_grid = KeyValueGrid()
        backup_grid.add_row(
            "now",
            "Back Up Now",
            "Saves a fresh snapshot copy of your server right away. The server must be stopped first so files are consistent.",
        )
        backup_grid.add_row(
            "on_stop",
            "Backup on Stop",
            "Toggle this on Overview if you want Zephyr to automatically save a backup every time you finish a session and stop the server.",
        )
        backup_grid.add_row(
            "restore",
            "Restore Selected...",
            "Select a verified snapshot on the Backups tab (or Restore tab in Advanced Mode) to roll back your world. "
            "The server must be stopped first. Zephyr automatically saves a safety copy of your current world "
            "before restoring and puts it right back if anything goes wrong.",
        )
        self.backups_card.body_layout.addWidget(backup_grid)
        self.page_layout.addWidget(self.backups_card)

        # 5. Simple Mode vs Advanced Mode
        self.modes_card = Card("5. SIMPLE MODE VS. ADVANCED MODE")
        self.modes_card.body_layout.addWidget(
            _muted_label(
                "Use the Advanced Mode checkbox near the bottom-left of the sidebar whenever you want deeper tools. "
                "Everything you need for normal hosting is already visible in Simple Mode."
            )
        )
        tabs_grid = QGridLayout()
        tabs_grid.setSpacing(12)
        tabs_grid.setColumnStretch(0, 1)
        tabs_grid.setColumnStretch(1, 1)

        simple_card = Card("SIMPLE MODE (EVERYDAY)")
        simple_kv = KeyValueGrid()
        simple_kv.add_row("overview", "Overview", "Start/stop, readiness badge, free RAM, join address, and invites.")
        simple_kv.add_row("players", "Players", "See who is online and add/remove allowed friends.")
        simple_kv.add_row("backups", "Backups", "Create snapshots, check backup health, and run safe restore.")
        simple_kv.add_row("settings", "Settings", "Memory/JAR tuning, theme, backups, auto-stop, and alerts.")
        simple_kv.add_row("guide", "User Guide", "This plain-language help page (always visible).")
        simple_card.body_layout.addWidget(simple_kv)

        adv_card = Card("ADVANCED MODE (POWER TOOLS)")
        adv_kv = KeyValueGrid()
        adv_kv.add_row("server", "Server", "Detailed process health, start/stop times, and exit codes.")
        adv_kv.add_row("performance", "Performance", "Live CPU/memory history charts and overload warnings.")
        adv_kv.add_row("console", "Live Console", "Live server messages, quick actions, and crash diagnosis.")
        adv_kv.add_row("restore", "Restore", "Detailed safety checklist and manual recovery commands.")
        adv_kv.add_row("storage", "Storage", "Disk space breakdown for your server and backup folders.")
        adv_kv.add_row("network", "Network", "Local port listener, firewall, and Tailscale status.")
        adv_card.body_layout.addWidget(adv_kv)

        tabs_grid.addWidget(simple_card, 0, 0)
        tabs_grid.addWidget(adv_card, 0, 1)
        self.modes_card.body_layout.addLayout(tabs_grid)
        self.page_layout.addWidget(self.modes_card)

        # 6. Quick Troubleshooting
        self.troubleshooting_card = Card("6. QUICK TROUBLESHOOTING")
        fixes = KeyValueGrid()
        fixes.add_row(
            "port",
            "Port 25565 already in use",
            "Another Minecraft server (or an older session) is still running. Check if a previous window is open, "
            "wait a few seconds after stopping, or pick a different port for this server.",
        )
        fixes.add_row(
            "ram",
            "Low free RAM warning",
            "Hosting and playing on the same laptop uses memory for both. Close heavy browser tabs or extra apps "
            "before clicking Start Session so your game stays smooth.",
        )
        fixes.add_row(
            "warmup",
            "Server takes a few seconds to start",
            "Loading worlds and mods can briefly push CPU high during the first 30 seconds — this is completely normal. "
            "Zephyr pauses CPU overload warnings during warm-up and updates the badge to Ready for Players once loading finishes.",
        )
        fixes.add_row(
            "friend",
            "Friend cannot connect",
            "Confirm the server shows Ready for Players, your friend is using the exact address from Invite Friends "
            "(not 127.0.0.1, which only works on your PC), and their exact-case username is on your Players whitelist.",
        )
        fixes.add_row(
            "crash",
            "Server stopped unexpectedly",
            "Click Diagnose Issue on Overview (or inside Live Console) to get a plain-language summary of what went wrong "
            "without digging through raw log files.",
        )
        self.troubleshooting_card.body_layout.addWidget(fixes)
        self.page_layout.addWidget(self.troubleshooting_card)
        self.page_layout.addStretch()
