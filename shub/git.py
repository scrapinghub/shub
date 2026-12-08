from __future__ import annotations

import shlex
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path
from urllib.parse import urlparse

import click
import requests

from shub import login
from shub.config import (
    GLOBAL_SCRAPINGHUB_YML_PATH,
    ShubConfig,
    _get_apikey_name,
    load_shub_config,
)
from shub.exceptions import (
    BadParameterException,
    InvalidAuthException,
    NotFoundException,
    SubcommandException,
)
from shub.git_credential import apikey_for, key_origin, normalize_endpoint
from shub.utils import closest_file, update_yaml_dict

HELP = """
Use git with the repositories of your Scrapy Cloud projects.
"""

SHORT_HELP = "Use git with Scrapy Cloud project repositories"

SETUP_HELP = """
Set up git on this machine for the repositories of your Scrapy Cloud projects.

Run it once. After it, plain git commands (clone, fetch, pull, push) work on the
repository of every project your account can reach, for you, for git apps and for
coding agents, with nothing to type and no token to copy:

    git clone <the project's git address>

It tells git, for the address of Zyte's git service only, to ask shub for
passwords. shub answers with a short-lived token for the one repository git
asked about, which it gets with your API key. If you are not logged in yet, you
are asked for the API key, as in 'shub login'.

git is told where this shub is installed, so install shub where it stays before
you run the setup, for example with 'pipx install shub' or 'uv tool install
shub'. A shub that runs from a temporary environment ('uvx shub', 'uv run --with
shub') may be gone when git needs it. Run the setup again after installing shub
somewhere else, for example in a new virtual environment or for another Python:
until then git finds nothing to ask, and asks you for a password.

Use --remove to undo it.
"""

SETUP_SHORT_HELP = "Set up git for project repositories (run once)"

HELPER = "git-credential-shub"

# The public address of Zyte's git service is not settled yet. Until it is, the
# address is given with --git-url or SHUB_GIT_URL.
DEFAULT_GIT_URL = None


@click.group(help=HELP, short_help=SHORT_HELP)
def cli():
    pass


def _git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(  # noqa: S603
        ["git", *args],  # noqa: S607
        check=False,
        capture_output=True,
        text=True,
    )


def _git_config(*args: str) -> None:
    done = _git("config", "--global", *args)
    if done.returncode != 0:
        raise SubcommandException(
            f"git config {' '.join(args)} failed: {done.stderr.strip()}"
        )


def _checked_git_url(git_url: str | None) -> str:
    git_url = (git_url or DEFAULT_GIT_URL or "").rstrip("/")
    if not git_url:
        raise BadParameterException(
            "Give the address of Zyte's git service with --git-url (or SHUB_GIT_URL).",
            param_hint="--git-url",
        )
    parsed = urlparse(git_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.username:
        raise BadParameterException(
            "Expected an address like https://git.example.com", param_hint="--git-url"
        )
    return git_url


def _script_directories() -> list[Path]:
    """Where the programs that are installed with this shub can be: next to the shub
    that is running, next to its Python, and where Python installs programs, for
    this installation and for the user's own packages.
    """
    schemes = (sysconfig.get_default_scheme(), sysconfig.get_preferred_scheme("user"))
    return [
        Path(sys.argv[0]).resolve().parent,
        Path(sys.executable).parent,
        *(Path(sysconfig.get_path("scripts", scheme)) for scheme in schemes),
    ]


def _helper_program() -> Path:
    """The helper program that is installed with this shub. git is told its full
    path, so that git apps that do not have shub on their PATH find it too.
    """
    for directory in _script_directories():
        for filename in (HELPER, f"{HELPER}.exe"):
            if (directory / filename).is_file():
                return directory / filename
    # No other way to run it is offered, such as through "python -m": Python would
    # then also import from the directory that git runs it in, the repository.
    raise NotFoundException(
        f"Could not find the {HELPER} program, which is installed together with "
        "shub. Install shub with pip, pipx or 'uv tool install', and run this again."
    )


def _helper_command(program: Path, endpoint: str) -> str:
    # "!" makes git run the rest as a shell command, also on Windows, where git
    # brings its own shell.
    return f"!{shlex.quote(program.as_posix())} --endpoint {shlex.quote(endpoint)}"


def _endpoint(conf, endpoint: str | None) -> tuple[str, str]:
    """The URL of the API endpoint to get tokens from, and where it is set, for
    setup to say: a scrapinghub.yml of the directory it runs in may set it.
    """
    if endpoint and endpoint.startswith(("http://", "https://")):
        return normalize_endpoint(endpoint), "given with --endpoint"
    name = endpoint or "default"
    if name not in conf.endpoints:
        raise NotFoundException(
            f"Could not find endpoint {name}. Give its URL, or define it in "
            "your scrapinghub.yml."
        )
    url = conf.endpoints[name]
    global_conf = load_shub_config(load_local=False, load_env=False)
    if global_conf.endpoints.get(name) != url:
        origin = f"endpoint '{name}' in {closest_file('scrapinghub.yml')}"
    elif name == "default" and url == ShubConfig.DEFAULT_ENDPOINT:
        origin = "shub's default"
    else:
        origin = f"endpoint '{name}' in {GLOBAL_SCRAPINGHUB_YML_PATH}"
    return normalize_endpoint(url), origin


def _ensure_apikey(conf, endpoint: str) -> None:
    key = apikey_for(conf, endpoint)
    if key:
        try:
            valid = login._is_valid_apikey(key, endpoint=endpoint)
        except requests.RequestException:
            click.echo(f"Could not reach {endpoint} to check the API key; continuing.")
            return
        if not valid:
            raise InvalidAuthException(
                f"{endpoint} refused the API key that shub has for it, from "
                f"{key_origin(conf, endpoint)}. Replace it there, or remove it "
                "and run this again to be asked for a new one."
            )
        return
    key = login._get_apikey(endpoint=endpoint)
    global_conf = load_shub_config(load_local=False, load_env=False)
    with update_yaml_dict(GLOBAL_SCRAPINGHUB_YML_PATH) as global_yml:
        global_yml.setdefault("apikeys", {})
        global_yml["apikeys"][_get_apikey_name(global_conf, endpoint)] = key


@cli.command(help=SETUP_HELP, short_help=SETUP_SHORT_HELP)
@click.option(
    "--git-url",
    envvar="SHUB_GIT_URL",
    help="Address of Zyte's git service, e.g. https://git.example.com",
)
@click.option(
    "--endpoint",
    help="API endpoint to get tokens from: a URL, or a name from your "
    "scrapinghub.yml. Defaults to your default endpoint.",
)
@click.option("--remove", is_flag=True, help="Undo the setup.")
def setup(git_url, endpoint, remove):
    if not shutil.which("git"):
        raise NotFoundException("git is not installed, or not on your PATH.")
    git_url = _checked_git_url(git_url)
    section = f"credential.{git_url}"

    if remove:
        _git("config", "--global", "--remove-section", section)
        click.echo(f"git no longer asks shub for passwords to {git_url}.")
        return

    program = _helper_program()
    endpoint, origin = _endpoint(load_shub_config(), endpoint)
    _ensure_apikey(load_shub_config(), endpoint)

    # An empty value first: for this address git asks shub alone, and not also the
    # machine's keychain, which keeps one password per host and not one per
    # repository.
    _git_config("--replace-all", f"{section}.helper", "")
    _git_config("--add", f"{section}.helper", _helper_command(program, endpoint))
    # git must say which repository it wants a password for.
    _git_config(f"{section}.useHttpPath", "true")
    click.echo(
        f"Done. git now reaches the repositories of your projects under {git_url}"
    )
    # What git was tied to, since both may come from where this was run.
    click.echo(f"It asks {program}, which gets tokens from {endpoint} ({origin}).")
