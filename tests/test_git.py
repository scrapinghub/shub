import io
import json
import time
from datetime import datetime, timedelta, timezone
from unittest import mock

import pytest
import requests
import yaml
from click.testing import CliRunner

from shub import git, git_credential
from shub.config import ShubConfig

ENDPOINT = "https://dash.example/api/"
GIT_URL = "https://git.example"
ADDRESS = f"{GIT_URL}/org-1/project-2"
KEY = 32 * "1"
REQUEST = "protocol=https\nhost=git.example\npath=org-1/project-2.git\n\n"


def _conf(apikeys=None, endpoints=None):
    conf = ShubConfig()
    conf.apikeys.update(apikeys or {})
    conf.endpoints.update(endpoints or {})
    return conf


def _response(status=200, **body):
    response = mock.Mock(status_code=status)
    if status == 200:
        body.setdefault("username", "bot-2")
        body.setdefault("secret", "token-1")
        body.setdefault("remote_url", f"{ADDRESS}.git")
        body.setdefault(
            "expires_at",
            (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        )
    response.json.return_value = body
    return response


@pytest.fixture
def helper(tmp_path, monkeypatch, capfdbinary):
    """Run the helper as git does; answers come from ``helper.post``."""
    monkeypatch.setenv("SHUB_GIT_CACHE", str(tmp_path / "cache"))

    class Helper:
        conf = _conf({ENDPOINT: KEY})
        post = mock.Mock(return_value=_response())
        # the answer to "who am I", asked only after a 403: is the key known at all
        get = mock.Mock(return_value=mock.Mock(status_code=200))

        def __call__(self, operation, request=REQUEST, endpoint=ENDPOINT):
            argv = ["--endpoint", endpoint, operation] if endpoint else [operation]
            with (
                mock.patch("requests.post", self.post),
                mock.patch("requests.get", self.get),
                mock.patch("shub.config.load_shub_config", return_value=self.conf),
            ):
                assert git_credential.run(argv, io.StringIO(request)) == 0
            out, err = capfdbinary.readouterr()
            answer = dict(
                line.split("=", 1) for line in out.decode().splitlines() if line
            )
            return answer, err.decode()

    return Helper()


def test_get_answers_with_a_token_for_the_repository(helper):
    answer, err = helper("get")
    assert answer["username"] == "bot-2"
    assert answer["password"] == "token-1"
    assert int(answer["password_expiry_utc"]) > time.time()
    assert err == ""
    (call,) = helper.post.call_args_list
    assert call.args == ("https://dash.example/api/projects/2/repo/credentials",)
    assert call.kwargs["auth"] == (KEY, "")
    assert call.kwargs["json"] == {"capabilities": ["push"]}


def test_the_token_is_kept_until_shortly_before_it_expires(helper, tmp_path):
    helper("get")
    helper("get", request=REQUEST.replace(".git", ""))
    assert helper.post.call_count == 1
    (file,) = (tmp_path / "cache").iterdir()
    assert file.stat().st_mode & 0o777 == 0o600
    cached = json.loads(file.read_text())
    assert 49 * 60 < cached["until"] - time.time() <= 50 * 60

    cached["until"] = time.time() - 1
    file.write_text(json.dumps(cached))
    helper.post.return_value = _response(secret="token-2")
    answer, _ = helper("get")
    assert answer["password"] == "token-2"


def test_erase_forgets_the_token_and_store_does_nothing(helper, tmp_path):
    helper("get")
    assert helper("store") == ({}, "")
    assert len(list((tmp_path / "cache").iterdir())) == 1
    assert helper("erase") == ({}, "")
    assert list((tmp_path / "cache").iterdir()) == []
    assert helper("erase") == ({}, "")


def test_each_repository_has_its_own_token(helper):
    helper("get")
    helper.post.return_value = _response(
        secret="token-3", remote_url=f"{GIT_URL}/org-1/project-3.git"
    )
    answer, _ = helper("get", request=REQUEST.replace("project-2", "project-3"))
    assert answer["password"] == "token-3"
    assert helper("get")[0]["password"] == "token-1"


def test_a_member_who_can_only_read_gets_no_token(helper):
    # Scrapy Cloud refuses them the write token, and nothing less is asked for.
    helper.post.return_value = _response(403)
    answer, err = helper("get")
    assert answer == {}
    assert "it takes a member who may change the project" in err
    asked = [c.kwargs["json"]["capabilities"] for c in helper.post.call_args_list]
    assert asked == [["push"]]


@pytest.mark.parametrize(
    ("request_text", "says"),
    [
        ("protocol=https\nhost=git.example\npath=someone/else.git\n", ""),
        ("protocol=ssh\nhost=git.example\npath=org-1/project-2.git\n", ""),
        ("protocol=https\nhost=git.example\n", "shub git setup"),
    ],
)
def test_what_is_not_a_project_repository_is_left_alone(helper, request_text, says):
    answer, err = helper("get", request=request_text)
    assert answer == {}
    assert says in err
    assert not helper.post.called


@pytest.mark.parametrize(
    ("status", "says"),
    [
        (401, "was refused"),
        (403, "no git access to project 2"),
        (404, "has no repository yet"),
        (429, "too many git tokens"),
        (500, "answered 500"),
    ],
)
def test_a_refusal_is_said_and_nothing_is_answered(helper, tmp_path, status, says):
    helper.post.return_value = _response(status)
    helper.post.side_effect = None
    answer, err = helper("get")
    assert answer == {}
    assert says in err
    assert not (tmp_path / "cache").exists()


def test_a_403_for_a_key_scrapy_cloud_does_not_know_says_the_key_was_refused(helper):
    helper.post.return_value = _response(403)
    helper.post.side_effect = None
    helper.get.return_value = mock.Mock(status_code=403)
    answer, err = helper("get")
    assert answer == {}
    assert f"the API key shub has for {ENDPOINT} was refused" in err
    assert "no git access to project" not in err
    (asked,) = helper.get.call_args_list
    assert asked.args == (f"{ENDPOINT}v2/users/me",)
    # the key as the user name, never in the URL
    assert asked.kwargs["auth"] == (KEY, "")
    assert "params" not in asked.kwargs
    # when that cannot be found out, the 403 is taken as it is
    helper.get.side_effect = requests.ConnectionError()
    assert "no git access to project 2" in helper("get")[1]


def test_a_token_goes_only_to_the_repositorys_own_address(helper):
    request = REQUEST.replace("git.example", "evil.example")
    answer, err = helper("get", request=request)
    assert answer == {}
    assert "not at https://evil.example/org-1/project-2" in err


def test_no_key_and_no_connection_are_said(helper):
    helper.conf = _conf()
    assert "no API key" in helper("get")[1]
    assert not helper.post.called
    helper.conf = _conf({ENDPOINT: KEY})
    helper.post.side_effect = requests.ConnectionError()
    assert "could not reach" in helper("get")[1]


def test_without_an_endpoint_the_default_one_is_asked(helper):
    default = "https://app.zyte.com/api/"
    helper.conf = _conf({"default": KEY})
    helper("get", endpoint=None)
    (call,) = helper.post.call_args_list
    assert call.args == (f"{default}projects/2/repo/credentials",)


def test_apikey_for_picks_the_key_as_shub_does():
    other = "https://other.example/api/"
    assert git_credential.apikey_for(_conf(), ENDPOINT) is None
    assert git_credential.apikey_for(_conf({"default": KEY}), ENDPOINT) is None
    assert (
        git_credential.apikey_for(_conf({"default": KEY}), "https://app.zyte.com/api")
        == KEY
    )
    assert git_credential.apikey_for(_conf({ENDPOINT: KEY}), ENDPOINT) == KEY
    assert git_credential.apikey_for(_conf({ENDPOINT: KEY}), other) is None
    named = _conf({"default": "prod", "staging": KEY}, {"staging": ENDPOINT})
    assert git_credential.apikey_for(named, ENDPOINT) == KEY
    assert git_credential.apikey_for(named, other) is None


@pytest.fixture
def setup(tmp_path, monkeypatch):
    """Run ``shub git setup`` with its own home; ``setup.git`` lists what it told git."""
    yml = tmp_path / ".scrapinghub.yml"
    monkeypatch.setattr("shub.config.GLOBAL_SCRAPINGHUB_YML_PATH", str(yml))
    monkeypatch.setattr("shub.git.GLOBAL_SCRAPINGHUB_YML_PATH", str(yml))
    monkeypatch.delenv("SHUB_APIKEY", raising=False)
    monkeypatch.delenv("SHUB_GIT_URL", raising=False)
    monkeypatch.chdir(tmp_path)

    class Setup:
        git: list = []  # noqa: RUF012
        valid = True

        def __call__(self, *args, user_input=None):
            def told(*git_args):
                self.git.append(git_args)
                return mock.Mock(returncode=0, stderr="")

            with (
                mock.patch("shub.git._git", told),
                mock.patch("shub.git.shutil.which", return_value="/usr/bin/git"),
                mock.patch("shub.login._is_valid_apikey", return_value=self.valid),
            ):
                return CliRunner().invoke(git.cli, ["setup", *args], input=user_input)

        def write(self, conf):
            yml.write_text(yaml.safe_dump(conf))

        def read(self):
            return yaml.safe_load(yml.read_text()) if yml.exists() else {}

    return Setup()


def test_setup_with_a_key_tells_git_and_asks_nothing(setup):
    setup.write({"apikeys": {"default": KEY}})
    result = setup("--git-url", GIT_URL + "/")
    assert result.exit_code == 0, result.output
    section = "credential.https://git.example"
    reset, add, path = setup.git
    assert reset == ("config", "--global", "--replace-all", f"{section}.helper", "")
    assert add[:4] == ("config", "--global", "--add", f"{section}.helper")
    assert add[4].startswith("!")
    assert add[4].endswith(" --endpoint https://app.zyte.com/api/")
    assert path == ("config", "--global", f"{section}.useHttpPath", "true")
    assert setup.read() == {"apikeys": {"default": KEY}}


def test_setup_without_a_key_asks_and_saves_it_as_login_does(setup):
    result = setup("--git-url", GIT_URL, "--endpoint", ENDPOINT, user_input=KEY + "\n")
    assert result.exit_code == 0, result.output
    assert setup.read() == {"apikeys": {ENDPOINT: KEY}}
    assert setup.git[1][4].endswith(f" --endpoint {ENDPOINT}")


def test_setup_names_the_key_page_of_the_endpoint_it_asks(setup):
    result = setup("--git-url", GIT_URL, "--endpoint", ENDPOINT, user_input=KEY + "\n")
    assert (
        "Enter your API key from https://dash.example/o/settings/apikey"
        in result.output
    )
    result = setup("--git-url", GIT_URL, user_input=KEY + "\n")
    assert (
        "Enter your API key from https://app.zyte.com/o/settings/apikey"
        in result.output
    )


def test_setup_takes_an_endpoint_by_its_name(setup):
    setup.write({"apikeys": {"staging": KEY}, "endpoints": {"staging": ENDPOINT}})
    result = setup("--git-url", GIT_URL, "--endpoint", "staging")
    assert result.exit_code == 0, result.output
    assert setup.git[1][4].endswith(f" --endpoint {ENDPOINT}")
    assert setup("--git-url", GIT_URL, "--endpoint", "nowhere").exit_code != 0


def test_setup_with_a_refused_key_changes_nothing(setup):
    setup.write({"apikeys": {"default": KEY}})
    setup.valid = False
    result = setup("--git-url", GIT_URL)
    assert result.exit_code != 0
    assert "refused the API key" in result.output
    assert setup.git == []


@pytest.mark.parametrize("git_url", [None, "git.example", "https://me@git.example"])
def test_setup_needs_a_plain_git_address(setup, git_url):
    result = setup(*(["--git-url", git_url] if git_url else []))
    assert result.exit_code != 0
    assert "--git-url" in result.output
    assert setup.git == []


def test_setup_remove_undoes_it(setup):
    result = setup("--git-url", GIT_URL, "--remove")
    assert result.exit_code == 0, result.output
    assert setup.git == [
        ("config", "--global", "--remove-section", "credential.https://git.example")
    ]
