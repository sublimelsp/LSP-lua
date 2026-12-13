from __future__ import annotations

from LSP.plugin import LspPlugin
from LSP.plugin import notification_handler
from LSP.plugin import OnPreStartContext
from LSP.plugin import Session
from lsp_utils import download_and_extract_github_asset
from lsp_utils import InstallDirectory
from lsp_utils import PlatformAssets
from lsp_utils import select_platform_asset
from typing import Any
import functools
import re
import shutil
import sublime
import weakref

REPOSITORY = "LuaLS/lua-language-server"
ASSETS: PlatformAssets = {
    "linux-arm64": "linux-arm64.tar.gz",
    "linux-x64": "linux-x64.tar.gz",
    "osx-arm64": "darwin-arm64.tar.gz",
    "osx-x64": "darwin-x64.tar.gz",
    # There's no Windows ARM64 build. The x64 one runs emulated.
    "windows-arm64": "win32-x64.zip",
    "windows-x32": "win32-ia32.zip",
    "windows-x64": "win32-x64.zip",
}
BINARY = "bin/lua-language-server"


class Lua(LspPlugin):
    @classmethod
    def on_pre_start_async(cls, context: OnPreStartContext) -> None:
        configuration = context.configuration
        server_version = str(configuration.root_settings.get("server_version"))
        platform_arch = select_platform_asset(ASSETS)
        asset = f"lua-language-server-{server_version}-{platform_arch}"
        install_dir = InstallDirectory(cls.plugin_storage_path, "server", server_version, asset)
        server_dir = install_dir.install(
            lambda path: download_and_extract_github_asset(
                REPOSITORY, server_version, asset, path, executables=[BINARY]
            )
        )
        cls.remove_legacy_installation()
        locale = str(configuration.root_settings.get("locale"))
        context.variables.update({
            "server_dir": str(server_dir),
            "platform_arch": platform_arch,
            "locale": locale,
            "language": locale,
            "version": str(configuration.settings.get("Lua.runtime.version") or "Lua 5.4"),
            "encoding": str(configuration.settings.get("Lua.runtime.fileEncoding") or "utf8"),
            "3rd": str(server_dir / "meta" / "3rd"),
        })

    @classmethod
    def remove_legacy_installation(cls) -> None:
        """Remove the server that previous releases extracted directly into the package storage."""
        storage_path = cls.plugin_storage_path
        version_file = storage_path / "VERSION"
        if not version_file.is_file():
            return
        install_dir_pattern = re.compile(r"server-[0-9a-f]{8}")
        removed_all = True
        for path in storage_path.iterdir():
            if path == version_file or install_dir_pattern.fullmatch(path.name):
                continue
            try:
                if path.is_dir():
                    shutil.rmtree(path)
                else:
                    path.unlink()
            except OSError:
                removed_all = False
        # The VERSION file goes last, so that files still locked by a running server (on Windows) are retried on the
        # next start.
        if removed_all:
            version_file.unlink()

    def __init__(self, weaksession: weakref.ref[Session]) -> None:
        super().__init__(weaksession)
        self._settings_change_count = 0
        self._queued_changes: list[dict[str, Any]] = []

    @notification_handler("$/command")
    def on_command(self, params: Any) -> None:
        if not isinstance(params, dict):
            return print(f"{self.name}: cannot handle command: expected dict, got {type(params)}")
        command = params["command"]
        if command == "lua.config":
            self._queued_changes.extend(params["data"])
            self._settings_change_count += 1
            current_count = self._settings_change_count
            sublime.set_timeout_async(functools.partial(self._handle_config_commands_async, current_count), 200)
        else:
            sublime.error_message(f"LSP-lua: unrecognized command: {command}")

    def _handle_config_commands_async(self, settings_change_count: int) -> None:
        if self._settings_change_count != settings_change_count:
            return
        commands, self._queued_changes = self._queued_changes, []
        session = self.weaksession()
        if not session:
            return
        base, settings = self._get_server_settings(session.window)
        if base is None or settings is None:
            return
        for command in commands:
            action = command["action"]
            key = command["key"]
            value = command["value"]
            if action == "set":
                settings[key] = value
            elif action == "add":
                values = settings.get(key)
                if not isinstance(values, list):
                    values = []
                values.append(value)
                settings[key] = values
            else:
                print("LSP-lua: unrecognized action:", action)
        session.window.set_project_data(base)
        if not session.window.project_file_name():
            sublime.message_dialog((  # noqa: UP034
                "The server settings have been applied in the Window, "
                "but this Window is not backed by a .sublime-project. "
                "Click on Project > Save Project As... to store the settings."
            ))

    def _get_server_settings(self, window: sublime.Window) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        data = window.project_data()
        if not isinstance(data, dict):
            return None, None
        if "settings" not in data:
            data["settings"] = {}
        if "LSP" not in data["settings"]:
            data["settings"]["LSP"] = {}
        if "LSP-lua" not in data["settings"]["LSP"]:
            data["settings"]["LSP"]["LSP-lua"] = {}
        if "settings" not in data["settings"]["LSP"]["LSP-lua"]:
            data["settings"]["LSP"]["LSP-lua"]["settings"] = {}
        return data, data["settings"]["LSP"]["LSP-lua"]["settings"]


def plugin_loaded() -> None:
    Lua.register()


def plugin_unloaded() -> None:
    Lua.unregister()
