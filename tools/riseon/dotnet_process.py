"""Environment for the .NET CLI that never writes user-wide state."""
import os
from pathlib import Path

from .user_state import cache_directory

# Every fresh DOTNET_CLI_HOME replays the first-run experience. On Windows that
# appends the home's tools folder to the user PATH in the registry, so repeated
# isolated runs grow PATH past the 32,767 character limit and break process start.
ISOLATION = {
    "DOTNET_ADD_GLOBAL_TOOLS_TO_PATH": "false",
    "DOTNET_GENERATE_ASPNET_CERTIFICATE": "false",
    "DOTNET_NOLOGO": "1",
    "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
}


def dotnet_env(base=None, **values):
    env = dict(os.environ if base is None else base)
    env.update(values)
    home = Path(env.get("DOTNET_CLI_HOME") or cache_directory() / "dotnet-home").expanduser().absolute()
    # On Unix, .NET's folder lookup can return empty for a nonexistent HOME.
    # NuGet then writes relative .local/share state into the command checkout.
    home.mkdir(parents=True, exist_ok=True)
    env["DOTNET_CLI_HOME"] = str(home)
    # NuGet uses APPDATA on Windows and HOME on Unix for its first config file.
    env["APPDATA"] = str(home / "AppData/Roaming")
    env["HOME"] = str(home)
    env.setdefault("NUGET_PACKAGES", str(home / ".nuget/packages"))
    env["NUGET_HTTP_CACHE_PATH"] = str(home / ".nuget/http-cache")
    env["NUGET_PLUGINS_CACHE_PATH"] = str(home / ".nuget/plugins-cache")
    env.update(ISOLATION)
    return env
