from urllib.parse import urljoin, urlparse

import click
import requests

from shub.config import (
    GLOBAL_SCRAPINGHUB_YML_PATH,
    ShubConfig,
    _get_apikey_name,
    load_shub_config,
)
from shub.exceptions import AlreadyLoggedInException
from shub.utils import update_yaml_dict

HELP = """
Add your Scrapinghub API key to your global configuration file
(~/.scrapinghub.yml). This is necessary to gain access to projects associated
with your Scrapinghub account.

You can find your API key in Scrapinghub's dashboard:
https://app.zyte.com/account/apikey
"""

SHORT_HELP = "Save your Scrapinghub API key"


@click.command(help=HELP, short_help=SHORT_HELP)
def cli():
    global_conf = load_shub_config(load_local=False, load_env=False)
    conf = load_shub_config()
    endpoint = conf.endpoints["default"]
    apikey_name = _get_apikey_name(global_conf, endpoint)
    if apikey_name in global_conf.apikeys:
        raise AlreadyLoggedInException

    key = _get_apikey(
        suggestion=conf.apikeys.get("default"),
        endpoint=endpoint,
    )
    with update_yaml_dict(GLOBAL_SCRAPINGHUB_YML_PATH) as conf:
        conf.setdefault("apikeys", {})
        conf["apikeys"][apikey_name] = key


def _apikey_page(endpoint=None):
    """The dashboard page that shows the API key of an account at *endpoint*."""
    parts = urlparse(endpoint or "")
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        parts = urlparse(ShubConfig.DEFAULT_ENDPOINT)
    return f"{parts.scheme}://{parts.netloc}/o/settings/apikey"


def _get_apikey(suggestion="", endpoint=None):
    suggestion_txt = f" ({suggestion})" if suggestion else ""
    click.echo(f"Enter your API key from {_apikey_page(endpoint)}")
    while True:
        key = input(f"API key{suggestion_txt}: ") or suggestion
        click.echo("Validating API key...")
        if _is_valid_apikey(key, endpoint=endpoint):
            click.echo("API key is OK, you are logged in now.")
            return key
        click.echo("API key failed, try again.")


def _is_valid_apikey(key, endpoint=None):
    endpoint = endpoint or ShubConfig.DEFAULT_ENDPOINT
    validate_api_key_endpoint = urljoin(endpoint, "v2/users/me")
    # The key as the user name, not in the URL, which servers and proxies log.
    r = requests.get(validate_api_key_endpoint, auth=(key, ""))  # noqa: S113
    return r.status_code == 200
