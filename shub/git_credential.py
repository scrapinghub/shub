"""git-credential-shub: git calls this when it needs a password for the repository of
a Scrapy Cloud project.

It exchanges the API key that shub already has (``shub login``) for a short-lived
token that reaches that one repository, and keeps the token until shortly before it
expires. ``shub git setup`` tells git to use it; nobody runs it by hand.

git starts this on every command that talks to the server, twice (to ask for a
password, then to say whether it worked), so it is a program of its own instead of a
``shub`` subcommand, and it imports only what a call needs: nothing to hear that a
password worked, shub's configuration to know whose token to answer with, the rest to
ask for a new token.
"""

from __future__ import annotations

import hmac
import json
import os
import re
import sys
import time
from pathlib import Path

# The repository of project 2 of organization 1 is org-1/project-2, with or without .git.
_PROJECT_PATH = re.compile(r"^org-\d+/project-(\d+)(?:\.git)?$")
# A token is replaced this long before it expires, so that no command starts with one
# that expires under it.
_RENEW_BEFORE_S = 10 * 60
# For an answer that does not say when the token expires.
_FALLBACK_LIFETIME_S = 45 * 60
_TIMEOUT_S = 30


def _say(message: str) -> None:
    sys.stderr.write(f"shub git: {message}\n")


def cache_dir() -> Path:
    override = os.environ.get("SHUB_GIT_CACHE")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    else:
        base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "shub" / "git-credentials"


def _cache_file(endpoint: str, address: str, key: str) -> Path:
    """Where the token for a repository is kept: one file per repository and API key,
    so that a token got with one key is never used in place of another key's.
    """
    # A keyed hash: the name says nothing about the key.
    message = f"{endpoint}\n{address}".encode()
    name = hmac.new(key.encode(), message, "sha256").hexdigest()[:32]
    return cache_dir() / f"{name}.json"


def _read_cache(file: Path) -> dict | None:
    try:
        cached = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(cached, dict) or not cached.get("secret"):
        return None
    if float(cached.get("until") or 0) <= time.time():
        return None
    return cached


def _write_cache(file: Path, cached: dict) -> None:
    file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = file.with_name(f"{file.name}.{os.getpid()}")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(cached, f)
    temporary.replace(file)


def normalize_endpoint(url: str) -> str:
    return url.rstrip("/") + "/"


def _key_name(conf, endpoint: str) -> str | None:
    """The name under which shub has the API key for the endpoint at this URL, as shub
    itself picks it: the URL, else the name of an endpoint that points at it.
    """
    # The name is found by looking names up, not by reading them out of the keys,
    # so that code scanning can tell that a message that names it holds no key.
    endpoint = normalize_endpoint(endpoint)
    for url in (endpoint, endpoint.rstrip("/")):
        if url in conf.apikeys:
            return url
    for name, url in conf.endpoints.items():
        if normalize_endpoint(str(url)) == endpoint and name in conf.apikeys:
            return name
    return None


def apikey_for(conf, endpoint: str) -> str | None:
    name = _key_name(conf, endpoint)
    return None if name is None else str(conf.apikeys[name])


def key_origin(conf, endpoint: str) -> str:
    """Where the API key that shub has for the endpoint is set, so that a message can
    say where to replace it: the environment, a .env file, or a scrapinghub.yml.
    """
    from dotenv import dotenv_values, find_dotenv  # noqa: PLC0415

    from shub import config  # noqa: PLC0415

    name = _key_name(conf, endpoint)
    if name is None:
        return "nowhere"
    key = str(conf.apikeys[name])
    # SHUB_APIKEY, from the environment or else a .env file, goes before both files.
    if os.environ.get("SHUB_APIKEY") == key:
        dotenv = find_dotenv(usecwd=True)
        if dotenv and dotenv_values(dotenv).get("SHUB_APIKEY") == key:
            return f"SHUB_APIKEY in {dotenv}"
        return "the SHUB_APIKEY environment variable"
    global_conf = config.load_shub_config(load_local=False, load_env=False)
    if str(global_conf.apikeys.get(name)) == key:
        path = config.GLOBAL_SCRAPINGHUB_YML_PATH
    else:
        path = config.closest_file("scrapinghub.yml")
    return f"apikeys: {name} in {path}"


def _expiry(answer: dict, now: float) -> tuple[float, float | None]:
    """Until when to use the token, and when it expires if the answer says so."""
    from datetime import datetime  # noqa: PLC0415

    try:
        expires = datetime.fromisoformat(
            str(answer["expires_at"]).replace("Z", "+00:00")
        ).timestamp()
    except (KeyError, ValueError):
        return now + _FALLBACK_LIFETIME_S, None
    until = expires - _RENEW_BEFORE_S
    return (until if until > now else expires), expires


def _key_is_known(endpoint: str, key: str) -> bool:
    """Whether Scrapy Cloud knows the API key at all, asked as ``shub login`` asks.
    True when that cannot be found out."""
    from urllib.parse import urljoin  # noqa: PLC0415

    import requests  # noqa: PLC0415

    try:
        # The key as the user name, as for the token itself: not in a URL, which
        # servers and proxies log.
        response = requests.get(
            urljoin(endpoint, "v2/users/me"), auth=(key, ""), timeout=_TIMEOUT_S
        )
    except requests.RequestException:
        return True
    return response.status_code not in {401, 403}


def _configured_key(endpoint: str, *, quiet: bool = False) -> tuple | None:
    """shub's configuration, and the API key in it for the endpoint. None, with the
    reason said unless *quiet*, when there is no key to use.
    """
    from shub.config import load_shub_config  # noqa: PLC0415
    from shub.exceptions import ShubException  # noqa: PLC0415

    try:
        conf = load_shub_config()
    except ShubException as e:
        if not quiet:
            _say(f"could not read shub's configuration: {e.format_message()}")
        return None
    key = apikey_for(conf, endpoint)
    if not key:
        if not quiet:
            _say(f"no API key for {endpoint}; run 'shub git setup' again")
        return None
    return conf, key


def _said(response) -> str:
    """What Scrapy Cloud says about a refusal, as one short line of plain text to show.
    Empty when it says nothing.
    """
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        return ""
    if not isinstance(detail, str):
        return ""
    # Shown on a terminal: nothing but printable characters, and not much of them.
    plain = "".join(c if c.isprintable() else " " for c in detail)
    return " ".join(plain.split())[:200]


def _new_token(
    conf, key: str, endpoint: str, project: str, address: str
) -> dict | None:
    """Ask Scrapy Cloud for a token to the project's repository. None, with the reason
    said, when there is none to have.
    """
    # Imported here: a command that finds its token in the cache does not pay for them.
    from urllib.parse import urljoin  # noqa: PLC0415

    import requests  # noqa: PLC0415

    url = urljoin(endpoint, f"projects/{project}/repo/credentials")
    try:
        # Write access, which includes reading. A member who can only read the
        # project gets no git access at all: Scrapy Cloud refuses them (403).
        response = requests.post(
            url,
            auth=(key, ""),
            json={"capabilities": ["push"]},
            timeout=_TIMEOUT_S,
        )
    except requests.RequestException as e:
        _say(f"could not reach {endpoint} ({type(e).__name__})")
        return None

    status = response.status_code
    if status == 403 and not _key_is_known(endpoint, key):
        # Scrapy Cloud answers 403, not 401, to a key it does not know.
        status = 401
    if status == 401:
        _say(
            f"{endpoint} refused the API key that shub has for it, from "
            f"{key_origin(conf, endpoint)}; replace it there, or remove it and "
            "run 'shub git setup' again"
        )
        return None
    if status != 200:
        # A 403 has more than one cause, so what Scrapy Cloud says goes first.
        said = _said(response)
        says = f' (Scrapy Cloud says: "{said}")' if said else ""
        reasons = {
            403: f"no git access to project {project} with this API key{says}; a "
            "member who can only read a project has none",
            404: f"project {project} has no repository yet, or this account cannot "
            "see it",
            429: f"too many git tokens are live for project {project}: every machine "
            "or container that has none kept asks for a new one, and each stays live "
            "until it expires; try again later",
        }
        _say(
            reasons.get(
                status,
                f"Scrapy Cloud answered {status} for project {project}{says}",
            )
        )
        return None
    try:
        answer = response.json()
    except ValueError:
        answer = None
    if not isinstance(answer, dict) or not answer.get("secret"):
        _say("Scrapy Cloud answered without a token")
        return None
    # Only the repository's own address gets its token, whatever address git asked for.
    remote = str(answer.get("remote_url") or "")
    if remote.removesuffix(".git") != address:
        _say(
            f"project {project} lives at {remote or 'an unknown address'}, not at {address}"
        )
        return None
    now = time.time()
    until, expires = _expiry(answer, now)
    return {
        "username": str(answer.get("username") or "zyte"),
        "secret": str(answer["secret"]),
        "until": until,
        "expires": expires,
    }


def _read_request(stream) -> dict[str, str]:
    """What git asks about: one key=value per line, up to an empty line or the end."""
    request = {}
    for raw in stream:
        line = raw.rstrip("\r\n")
        if not line:
            break
        name, _, value = line.partition("=")
        request[name] = value
    return request


def _answer(cached: dict) -> None:
    lines = [f"username={cached['username']}", f"password={cached['secret']}"]
    if cached.get("expires"):
        lines.append(f"password_expiry_utc={int(cached['expires'])}")
    # Bytes, so that Windows does not turn the line ends into ones git keeps in the
    # password.
    sys.stdout.buffer.write(("\n".join(lines) + "\n").encode())
    sys.stdout.buffer.flush()


def _forget(file: Path, refused: str | None) -> None:
    """git says that a token was refused, and which one. The token that is kept is
    forgotten if it is that one, and the next command gets a new one. If another
    command has replaced it since, the new token stays.
    """
    kept = _read_cache(file)
    if kept is None or not refused or kept["secret"] == refused:
        file.unlink(missing_ok=True)


def run(argv: list[str], stdin) -> int:
    endpoint = None
    args = list(argv)
    if len(args) >= 2 and args[0] == "--endpoint":
        endpoint = normalize_endpoint(args[1])
        args = args[2:]
    operation = args[0] if args else ""
    # "store" says the password worked: nothing to do, the token is already kept.
    if operation not in {"get", "erase"}:
        return 0

    request = _read_request(stdin)
    protocol, host, path = (request.get(k, "") for k in ("protocol", "host", "path"))
    if protocol not in {"http", "https"} or not host:
        return 0
    if not path:
        if operation == "get":
            _say(
                "git did not say which repository it wants; run 'shub git setup' again"
            )
        return 0
    match = _PROJECT_PATH.match(path)
    if not match:
        return 0  # not a project's repository: not ours to answer
    project = match.group(1)
    address = f"{protocol}://{host}/{path.removesuffix('.git')}"

    if endpoint is None:
        from shub.config import ShubConfig  # noqa: PLC0415

        endpoint = normalize_endpoint(ShubConfig.DEFAULT_ENDPOINT)
    configured = _configured_key(endpoint, quiet=operation == "erase")
    if configured is None:
        return 0
    conf, key = configured
    file = _cache_file(endpoint, address, key)

    if operation == "erase":
        _forget(file, request.get("password"))
        return 0

    cached = _read_cache(file)
    if cached is None:
        cached = _new_token(conf, key, endpoint, project, address)
        if cached is None:
            return 0
        try:
            _write_cache(file, cached)
        except OSError as e:
            _say(
                f"could not keep the token for later ({e}). Until it can be kept, "
                "every git command asks Scrapy Cloud for a new token, and only a few "
                "may be live for a project at a time; set SHUB_GIT_CACHE to a "
                "directory that can be written"
            )
    _answer(cached)
    return 0


def main() -> None:
    sys.exit(run(sys.argv[1:], sys.stdin))


if __name__ == "__main__":
    main()
