"""Worker accounts: each enabled T3 provider instance is one login of a provider, and all logins of one provider form
its account pool (see quota.py).

An Antigravity instance is told apart by its name: T3 stores its login in a folder named after it, beside the settings
file. It has no main login among them; the terminal's own agy login counts only when none of them can be used.

Shared by quota.py and launch-worker. Settings files can hold API keys, so only these values are taken from them:
- T3's provider instances: driver, enabled, config.homePath and the CODEX_HOME / CLAUDE_CONFIG_DIR environment values;
- T3's usage sources: key, kind, enabled and url, never the managementKey;
- Claude Code's settings.json: env.ANTHROPIC_BASE_URL; Codex's config.toml: openai_base_url.
Of an address only the host and the port are kept, as the rest can hold a login.
"""
import hashlib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

import agy_home

DEFAULT_SETTINGS = Path.home() / ".t3/userdata/settings.json"
DRIVERS = {"codex": "codex", "claudeAgent": "claude", "antigravity": "agy"}
HOME_VARS = {"codex": "CODEX_HOME", "claude": "CLAUDE_CONFIG_DIR"}
DEFAULT_HOMES = {"codex": "~/.codex", "claude": "~/.claude"}
ROUTE_PROVIDERS = {"codex": "codex", "claude": "claude", "agy": "agy"}
# Ported from Firstmate bin/fm-worker-account-lib.sh (MIT, Kun Chen).
CLAUDE_SHED = ["CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY",
               "CLAUDE_CODE_USE_ANTHROPIC_AWS", "CLAUDE_CODE_USE_MANTLE", "ANTHROPIC_AUTH_TOKEN",
               "ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_PROFILE",
               "ANTHROPIC_FEDERATION_RULE_ID"]
OFFICIAL_HOSTS = {"api.anthropic.com", "api.openai.com", "chatgpt.com"}
DEFAULT_PORTS = {"http": 80, "https": 443}
HOST = re.compile(r"[\w.:-]{1,253}")
# Enough of TOML to find a string at the top level: texts, comments, brackets, "=", line ends, and anything else.
TOML_TOKEN = re.compile(r'''"""(?:\\.|[^\\])*?"""|\'{3}.*?\'{3}|"(?:\\.|[^"\\\n])*"|'[^'\n]*'|#[^\n]*|[\[\]{}=\n]'''
                        r'''|[^\s"'#\[\]{}=]+|.''', re.DOTALL)
TERMINAL_LOGIN = "agy terminal login"


@dataclass
class Account:
    name: Optional[str]  # None for a main login that no T3 instance uses
    provider: str
    home: str  # for agy, T3's folder with the stored login
    main: bool
    refused: Optional[str] = None  # why no worker can start on it


def read_text(path):
    """The file's text, or None when it cannot be read."""
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, ValueError):
        return None


def read_object(path):
    """The JSON object in the file, or {} when there is none."""
    try:
        doc = json.loads(read_text(path) or "")
    except (ValueError, RecursionError):
        return {}
    return doc if isinstance(doc, dict) else {}


def top_level_string(toml, key):
    """The string at `key` outside every table, or None. Python 3.9 has no TOML parser."""
    statement, depth = [], 0
    for match in TOML_TOKEN.finditer(toml + "\n"):
        token = match.group()
        if token == "\n" and depth <= 0:
            if len(statement) == 3 and statement[0].strip("\"'") == key and statement[1] == "=":
                value = statement[2]
                quote = next((quote for quote in ('"""', "'''", '"', "'") if value.startswith(quote)), None)
                return value[len(quote):-len(quote)] if quote else None
            statement, depth = [], 0
        elif token[0] != "#" and not token.isspace():
            if token == "[" and not statement:
                return None  # the first table
            depth += {"[": 1, "{": 1, "]": -1, "}": -1}.get(token, 0)
            statement.append(token)
    return None


def endpoint(url):
    """(host, port) of an http address, or None when it is not one."""
    try:
        parts = urlsplit(url.strip())
        host, port = (parts.hostname or "").rstrip("."), parts.port or DEFAULT_PORTS.get(parts.scheme)
    except ValueError:
        return None
    return (host, port) if parts.scheme in DEFAULT_PORTS and HOST.fullmatch(host) else None


def cpa_endpoint(account):
    """(host, port) of the CLIProxyAPI that this account's CLI uses, or None for a direct login."""
    url = None
    if account.provider == "claude":
        env = read_object(Path(account.home) / "settings.json").get("env")
        url = env.get("ANTHROPIC_BASE_URL") if isinstance(env, dict) else None
        if not isinstance(url, str):  # Claude Code's settings win over the shell
            url = os.environ.get("ANTHROPIC_BASE_URL")
    elif account.provider == "codex":
        url = top_level_string(read_text(Path(account.home) / "config.toml") or "", "openai_base_url")
    found = endpoint(url) if url else None
    return None if found is None or found[0] in OFFICIAL_HOSTS else found


def load_sources(settings_path):
    """{key: (host, port)} of T3's usage sources, with None for one that is not an enabled CLIProxyAPI."""
    sources = read_object(settings_path).get("usageLimitSources")
    found = {}
    for key, source in (sources.items() if isinstance(sources, dict) else ()):
        usable = (isinstance(source, dict) and source.get("kind") == "cliproxy" and source.get("enabled", True) is True
                  and isinstance(source.get("url"), str))
        found[key] = endpoint(source["url"]) if usable else None
    return found


def normal(path):
    return os.path.normpath(os.path.expanduser(path))


def main_home(provider):
    var = HOME_VARS.get(provider)
    return normal(os.environ.get(var) or DEFAULT_HOMES[provider]) if var else normal(DEFAULT_HOMES[provider])


def main_login(provider, found):
    """The provider's main login: its T3 instance among `found`, or one without a name. For agy that is the terminal's
    login, and None when T3 has an account with a usable stored login."""
    if provider == "agy" and any(a.provider == provider and not a.refused for a in found):
        return None
    home = main_home(provider) if provider in DEFAULT_HOMES else ""
    return next((a for a in found if a.main and a.provider == provider), Account(None, provider, home, True))


def instance_home(provider, instance):
    """The instance's folder: config.homePath, else its CODEX_HOME / CLAUDE_CONFIG_DIR value, else the default."""
    config = instance.get("config")
    home = config.get("homePath") if isinstance(config, dict) else None
    if not (isinstance(home, str) and home):
        home = None
        var = HOME_VARS.get(provider)
        environment = instance.get("environment")
        for entry in environment if isinstance(environment, list) else []:
            if var and isinstance(entry, dict) and entry.get("name") == var:
                value = entry.get("value")
                if isinstance(value, str) and value:
                    home = value
                    break
    return normal(home or DEFAULT_HOMES[provider])


def antigravity_account(name, settings_path):
    folder = (Path(settings_path).parent / "providers/antigravity" / hashlib.sha256(name.encode()).hexdigest()
              / "antigravity-acp")
    return Account(name, "agy", str(folder), False, None if agy_home.has_login(folder) else agy_home.LOGIN_NOT_FOUND)


def load_accounts(settings_path):
    """Return (accounts, notes); accounts is None when the settings cannot be read."""
    instances = read_object(settings_path).get("providerInstances")
    if not isinstance(instances, dict):
        return None, [f"T3 settings not found at {settings_path}: only the main logins are used"]
    accounts, homes = [], set()
    for name, instance in instances.items():
        if not isinstance(instance, dict) or instance.get("enabled") is False:
            continue
        driver = instance.get("driver")
        provider = DRIVERS.get(driver) if isinstance(driver, str) else None
        if provider is None:
            continue
        if provider == "agy":
            accounts.append(antigravity_account(name, settings_path))
            continue
        home = instance_home(provider, instance)
        if (provider, home) in homes:
            continue
        homes.add((provider, home))
        accounts.append(Account(name, provider, home, home == main_home(provider)))
    return accounts, []
