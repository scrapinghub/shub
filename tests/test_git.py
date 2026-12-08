import io
import json
import os
import runpy
import shlex
import sys
import sysconfig
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import pytest
import requests
import yaml
from click.testing import CliRunner

from shub import git, git_credential
from shub.config import ShubConfig, load_shub_config
from shub.exceptions import BadConfigException, NotFoundException

ENDPOINT = "https://dash.example/api/"
GIT_URL = "https://git.example"
ADDRESS = f"{GIT_URL}/org-1/project-2"
KEY = 32 * "1"
REQUEST = "protocol=https\nhost=git.example\npath=org-1/project-2.git\n\n"
# What git says after a failed login: the same, with the token that was refused.
REFUSED = REQUEST.rstrip("\n") + "\nusername=bot-2\npassword={}\n\n"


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
            if isinstance(self.conf, Exception):
                load = mock.Mock(side_effect=self.conf)
            else:
                load = mock.Mock(return_value=self.conf)
            with (
                mock.patch("requests.post", self.post),
                mock.patch("requests.get", self.get),
                mock.patch("shub.config.load_shub_config", load),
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
    if os.name != "nt":  # Windows has no Unix file modes
        assert file.stat().st_mode & 0o777 == 0o600
    cached = json.loads(file.read_text())
    assert 49 * 60 < cached["until"] - time.time() <= 50 * 60

    cached["until"] = time.time() - 1
    file.write_text(json.dumps(cached))
    helper.post.return_value = _response(secret="token-2")
    answer, _ = helper("get")
    assert answer["password"] == "token-2"


@pytest.mark.parametrize("content", ["not json", "[]", '{"secret": ""}'])
def test_a_broken_cache_file_is_replaced(helper, tmp_path, content):
    helper("get")
    (file,) = (tmp_path / "cache").iterdir()
    file.write_text(content)
    helper.post.return_value = _response(secret="token-2")
    assert helper("get")[0]["password"] == "token-2"


def test_an_answer_without_an_expiry_is_kept_45_minutes(helper, tmp_path):
    helper.post.return_value = _response(expires_at=None)
    answer, _ = helper("get")
    assert answer["password"] == "token-1"
    assert "password_expiry_utc" not in answer
    (file,) = (tmp_path / "cache").iterdir()
    assert 44 * 60 < json.loads(file.read_text())["until"] - time.time() <= 45 * 60


def test_a_token_that_cannot_be_kept_is_still_answered(helper, tmp_path, monkeypatch):
    not_a_directory = tmp_path / "file"
    not_a_directory.write_text("")
    monkeypatch.setenv("SHUB_GIT_CACHE", str(not_a_directory / "cache"))
    answer, err = helper("get")
    assert answer["password"] == "token-1"
    assert "could not keep the token for later" in err
    # what it costs, and what to do about it
    assert "every git command asks Scrapy Cloud for a new token" in err
    assert "set SHUB_GIT_CACHE to a directory that can be written" in err
    assert helper("get")[0]["password"] == "token-1"
    assert helper.post.call_count == 2


def test_nothing_but_the_token_file_is_left_in_the_cache(helper, tmp_path):
    helper("get")
    (file,) = (tmp_path / "cache").iterdir()
    assert file.suffix == ".json"
    # also when the file cannot be put in place
    helper("erase")
    with mock.patch.object(Path, "replace", side_effect=OSError("no room")):
        answer, err = helper("get")
    assert answer["password"] == "token-1"
    assert "could not keep the token for later (no room)" in err
    assert list((tmp_path / "cache").iterdir()) == []


@pytest.mark.skipif(os.name == "nt", reason="Windows has no Unix owners and modes")
def test_the_cache_directory_is_made_the_users_alone(helper, tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir()
    cache.chmod(0o777)
    assert helper("get")[1] == ""
    assert cache.stat().st_mode & 0o777 == 0o700
    # a directory of somebody else is not written to
    helper("erase")
    mine = os.getuid()
    monkeypatch.setattr(os, "getuid", lambda: mine + 1)
    answer, err = helper("get")
    assert answer["password"] == "token-1"
    assert (
        f"could not keep the token for later ({cache} belongs to another user)" in err
    )
    assert list(cache.iterdir()) == []


def test_where_there_are_no_unix_owners_the_cache_directory_is_left_as_it_is(
    tmp_path, monkeypatch
):
    monkeypatch.delattr(os, "getuid", raising=False)
    with mock.patch.object(Path, "stat") as stat:
        git_credential._keep_private(tmp_path)
    assert not stat.called


def test_the_cache_is_where_the_platform_keeps_caches(monkeypatch, tmp_path):
    monkeypatch.delenv("SHUB_GIT_CACHE", raising=False)
    tail = Path("shub", "git-credentials")
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    assert git_credential.cache_dir() == tmp_path / tail
    monkeypatch.delenv("XDG_CACHE_HOME")
    assert git_credential.cache_dir() == Path.home() / ".cache" / tail
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert git_credential.cache_dir() == tmp_path / tail
    monkeypatch.delenv("LOCALAPPDATA")
    assert git_credential.cache_dir() == Path.home() / "AppData" / "Local" / tail


def test_erase_forgets_the_token_and_store_does_nothing(helper, tmp_path):
    helper("get")
    assert helper("store") == ({}, "")
    assert len(list((tmp_path / "cache").iterdir())) == 1
    assert helper("erase") == ({}, "")
    assert list((tmp_path / "cache").iterdir()) == []
    assert helper("erase") == ({}, "")
    assert helper("erase", request="protocol=https\nhost=git.example\n") == ({}, "")


def test_erase_forgets_only_the_token_that_was_refused(helper, tmp_path):
    helper("get")
    # git says which token was refused. Another command has got a new one since.
    assert helper("erase", request=REFUSED.format("token-0")) == ({}, "")
    assert len(list((tmp_path / "cache").iterdir())) == 1
    assert helper("get")[0]["password"] == "token-1"
    assert helper.post.call_count == 1
    assert helper("erase", request=REFUSED.format("token-1")) == ({}, "")
    assert list((tmp_path / "cache").iterdir()) == []


def test_erase_for_another_address_leaves_the_token(helper, tmp_path):
    helper("get")
    elsewhere = REFUSED.format("token-1").replace("git.example", "evil.example")
    assert helper("erase", request=elsewhere) == ({}, "")
    assert helper("erase", request=elsewhere.replace("org-1", "org-9")) == ({}, "")
    assert len(list((tmp_path / "cache").iterdir())) == 1
    assert helper("get")[0]["password"] == "token-1"
    assert helper.post.call_count == 1


def test_erase_forgets_a_token_that_is_of_no_use_anyway(helper, tmp_path):
    helper("get")
    (file,) = (tmp_path / "cache").iterdir()
    cached = json.loads(file.read_text())
    cached["until"] = time.time() - 1
    file.write_text(json.dumps(cached))
    helper("erase", request=REFUSED.format("token-0"))
    assert list((tmp_path / "cache").iterdir()) == []


def test_erase_without_a_key_says_and_does_nothing(helper, tmp_path):
    helper("get")
    helper.conf = _conf()
    assert helper("erase") == ({}, "")
    helper.conf = BadConfigException("broken")
    assert helper("erase") == ({}, "")
    assert len(list((tmp_path / "cache").iterdir())) == 1


def test_each_api_key_has_its_own_token(helper, tmp_path):
    other = _conf({ENDPOINT: 32 * "2"})
    assert helper("get")[0]["password"] == "token-1"
    # Another key, as after logging in as someone else or in a project with a key of
    # its own: not the token that the first key got.
    mine, helper.conf = helper.conf, other
    helper.post.return_value = _response(secret="token-2")
    assert helper("get")[0]["password"] == "token-2"
    assert helper.post.call_args.kwargs["auth"] == (32 * "2", "")
    helper.conf = mine
    assert helper("get")[0]["password"] == "token-1"
    assert helper.post.call_count == 2
    names = [file.name for file in (tmp_path / "cache").iterdir()]
    assert len(names) == 2
    assert not any(KEY in name or 32 * "2" in name for name in names)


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
    assert "a member who can only read a project has none" in err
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
        (401, "refused the API key"),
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


@pytest.mark.parametrize(
    ("status", "detail", "says"),
    [
        (
            403,
            "This repository is elsewhere.",
            (
                "no git access to project 2 with this API key "
                '(Scrapy Cloud says: "This repository is elsewhere."); a member'
            ),
        ),
        (
            503,
            "The git service is down.",
            'answered 503 for project 2 (Scrapy Cloud says: "The git service is down.")',
        ),
        # one line of plain text, whatever the answer holds
        (403, "no\x1b[2Jaccess\r\n  here", '(Scrapy Cloud says: "no [2Jaccess here")'),
        (403, 300 * "a", f'(Scrapy Cloud says: "{200 * "a"}")'),
        (403, "", "with this API key; a member"),
        (403, ["a list"], "with this API key; a member"),
        # what the helper says about these is enough
        (404, "Not found.", "cannot see it\n"),
        (429, "Too many.", "try again later\n"),
    ],
)
def test_a_refusal_says_what_scrapy_cloud_says_about_it(helper, status, detail, says):
    helper.post.return_value = _response(status, detail=detail)
    answer, err = helper("get")
    assert answer == {}
    assert says in err
    assert len(err.splitlines()) == 1


def test_a_refusal_that_is_not_json_is_said_by_its_status(helper):
    for body in (ValueError(), ["not", "a", "dict"]):
        helper.post.return_value = _response(500)
        helper.post.return_value.json = mock.Mock(side_effect=[body])
        assert helper("get")[1] == "shub git: Scrapy Cloud answered 500 for project 2\n"


def test_a_403_for_a_key_scrapy_cloud_does_not_know_says_the_key_was_refused(helper):
    helper.post.return_value = _response(403)
    helper.post.side_effect = None
    helper.get.return_value = mock.Mock(status_code=403)
    answer, err = helper("get")
    assert answer == {}
    assert (
        f"{ENDPOINT} refused the API key that shub has for it, from "
        f"apikeys: {ENDPOINT} in "
    ) in err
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
    assert err == (
        "shub git: project 2 lives at https://git.example/org-1/project-2, "
        "not at https://evil.example/org-1/project-2\n"
    )


def test_a_wrong_address_costs_one_token_which_the_right_address_uses(helper):
    # the right project under a wrong organization, as often as one likes
    for org in ("org-7", "org-8", "org-7"):
        answer, err = helper("get", request=REQUEST.replace("org-1", org))
        assert answer == {}
        assert f"not at https://git.example/{org}/project-2" in err
    assert helper.post.call_count == 1
    assert helper("get")[0]["password"] == "token-1"
    assert helper.post.call_count == 1


def test_an_answer_without_the_repositorys_address_gives_no_token(helper):
    helper.post.return_value = _response(remote_url=None)
    answer, err = helper("get")
    assert answer == {}
    assert "project 2 lives at an unknown address, not at" in err


def test_an_address_is_shown_as_plain_text(helper):
    helper.post.return_value = _response(
        remote_url="https://git.example/\x1b[2Jx\n.git"
    )
    answer, err = helper("get")
    assert answer == {}
    assert err.startswith("shub git: project 2 lives at https://git.example/ [2Jx, not")
    assert len(err.splitlines()) == 1


@pytest.mark.parametrize(
    "fields",
    [
        {"secret": "token-1\nhost=evil.example"},
        {"username": "bot-2\nquit=1"},
        {"secret": "token\x00"},
        {"username": "bot\r"},
    ],
)
def test_a_token_that_would_tell_git_more_than_a_token_is_not_passed_on(
    helper, tmp_path, fields
):
    helper.post.return_value = _response(**fields)
    answer, err = helper("get")
    assert answer == {}
    assert err == "shub git: Scrapy Cloud answered with a token that git cannot take\n"
    assert not (tmp_path / "cache").exists()


def test_no_key_and_no_connection_are_said(helper):
    helper.conf = _conf()
    assert "no API key" in helper("get")[1]
    assert not helper.post.called
    helper.conf = _conf({ENDPOINT: KEY})
    helper.post.side_effect = requests.ConnectionError()
    assert "could not reach" in helper("get")[1]


def test_an_unreadable_configuration_is_said(helper):
    helper.conf = BadConfigException("broken")
    answer, err = helper("get")
    assert answer == {}
    assert "could not read shub's configuration: broken" in err
    assert not helper.post.called


def test_an_answer_without_a_token_is_said(helper):
    helper.post.return_value.json.side_effect = ValueError()
    assert "answered without a token" in helper("get")[1]
    helper.post.return_value = _response(secret="")
    assert "answered without a token" in helper("get")[1]


# runpy warns that the module is imported already.
@pytest.mark.filterwarnings("ignore::RuntimeWarning")
def test_git_runs_the_module_as_a_program(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["git-credential-shub", "store"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(REQUEST))
    with pytest.raises(SystemExit) as exit_:
        runpy.run_module("shub.git_credential", run_name="__main__")
    assert exit_.value.code == 0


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
    assert git_credential.apikey_for(_conf({ENDPOINT[:-1]: KEY}), ENDPOINT) == KEY
    assert git_credential.apikey_for(_conf({ENDPOINT: KEY}), other) is None
    named = _conf({"default": "prod", "staging": KEY}, {"staging": ENDPOINT})
    assert git_credential.apikey_for(named, ENDPOINT) == KEY
    assert git_credential.apikey_for(named, other) is None


def test_key_origin_says_where_the_key_is_set(tmp_path, monkeypatch):
    home, repo = tmp_path / "home", tmp_path / "repo"
    home.mkdir()
    repo.mkdir()
    global_yml = home / ".scrapinghub.yml"
    monkeypatch.setattr("shub.config.GLOBAL_SCRAPINGHUB_YML_PATH", str(global_yml))
    # Set, then removed, so that monkeypatch also undoes what shub sets from .env.
    monkeypatch.setenv("SHUB_APIKEY", "")
    monkeypatch.delenv("SHUB_APIKEY")
    monkeypatch.chdir(repo)
    global_yml.write_text(yaml.safe_dump({"apikeys": {"default": KEY}}))

    def origin(endpoint="https://app.zyte.com/api/"):
        return git_credential.key_origin(load_shub_config(), endpoint)

    assert origin() == f"apikeys: default in {global_yml}"
    assert origin(ENDPOINT) == "nowhere"
    (repo / "scrapinghub.yml").write_text(yaml.safe_dump({"apikeys": {ENDPOINT: KEY}}))
    local_yml = Path.cwd() / "scrapinghub.yml"
    assert origin(ENDPOINT) == f"apikeys: {ENDPOINT} in {local_yml}"
    (repo / ".env").write_text(f"SHUB_APIKEY={2 * KEY}\n")
    assert origin() == f"SHUB_APIKEY in {Path.cwd() / '.env'}"
    monkeypatch.setenv("SHUB_APIKEY", 3 * KEY)
    assert origin() == "the SHUB_APIKEY environment variable"


def test_git_is_run_as_a_program_without_a_shell():
    with mock.patch("subprocess.run") as run:
        git._git("config", "--global", "a.b", "c")
    run.assert_called_once_with(
        ["git", "config", "--global", "a.b", "c"],
        check=False,
        capture_output=True,
        text=True,
    )


def test_the_helper_program_is_looked_for_where_shub_is_installed(
    tmp_path, monkeypatch
):
    places = [tmp_path / name for name in ("shub", "python", "scripts", "user")]
    for place in places:
        place.mkdir()
    places = [place.resolve() for place in places]
    monkeypatch.setattr(sys, "argv", [str(places[0] / "shub")])
    monkeypatch.setattr(sys, "executable", str(places[1] / "python"))
    schemes = {
        sysconfig.get_default_scheme(): places[2],
        sysconfig.get_preferred_scheme("user"): places[3],
    }
    monkeypatch.setattr(
        sysconfig, "get_path", lambda name, scheme: str(schemes[scheme])
    )
    assert git._script_directories() == places

    # Found nowhere: there is no other way to run it, and setup says so.
    with pytest.raises(NotFoundException, match="Could not find the git-credential"):
        git._helper_program()
    # the first place that has it, under the name that Windows gives it too
    for place, filename in zip(
        reversed(places),
        ("git-credential-shub", "git-credential-shub.exe") * 2,
        strict=True,
    ):
        (place / filename).write_text("")
        assert git._helper_program() == place / filename


def test_git_is_told_the_helper_by_its_full_path():
    program = Path("/opt/my tools/bin/git-credential-shub")
    assert git._helper_command(program, ENDPOINT) == (
        f"!'/opt/my tools/bin/git-credential-shub' --endpoint {ENDPOINT}"
    )
    # nothing of an endpoint is left to the shell that git runs it in
    assert git._helper_command(program, "https://x/$(id)/").endswith(
        " --endpoint 'https://x/$(id)/'"
    )


@pytest.fixture
def setup(tmp_path, monkeypatch):
    """Run ``shub git setup`` with its own home; ``setup.git`` lists what it told git."""
    yml = tmp_path / ".scrapinghub.yml"
    monkeypatch.setattr("shub.config.GLOBAL_SCRAPINGHUB_YML_PATH", str(yml))
    monkeypatch.setattr("shub.git.GLOBAL_SCRAPINGHUB_YML_PATH", str(yml))
    monkeypatch.delenv("SHUB_APIKEY", raising=False)
    monkeypatch.delenv("SHUB_GIT_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    scripts = tmp_path / "bin"
    scripts.mkdir()
    (scripts / "git-credential-shub").write_text("")

    class Setup:
        program = scripts / "git-credential-shub"
        git: list = []  # noqa: RUF012
        # the check of the key; return_value False refuses it
        check = mock.Mock(return_value=True)
        git_installed = True
        git_fails = False

        def __call__(self, *args, user_input=None):
            def told(*git_args):
                self.git.append(git_args)
                if self.git_fails:
                    return mock.Mock(returncode=1, stderr="cannot lock config")
                return mock.Mock(returncode=0, stderr="")

            which = "/usr/bin/git" if self.git_installed else None
            with (
                mock.patch("shub.git._git", told),
                mock.patch("shub.git._script_directories", return_value=[scripts]),
                mock.patch("shub.git.shutil.which", return_value=which),
                mock.patch("shub.login._is_valid_apikey", self.check),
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
    program = shlex.quote(setup.program.as_posix())
    assert add[4] == f"!{program} --endpoint https://app.zyte.com/api/"
    assert path == ("config", "--global", f"{section}.useHttpPath", "true")
    assert setup.read() == {"apikeys": {"default": KEY}}
    # what git was tied to
    assert result.output.splitlines()[-1] == (
        f"It asks {setup.program}, which gets tokens from https://app.zyte.com/api/ "
        "(shub's default)."
    )


def test_setup_says_where_the_endpoint_is_set(setup, tmp_path):
    def says(*args):
        result = setup("--git-url", GIT_URL, *args)
        assert result.exit_code == 0, result.output
        return result.output.splitlines()[-1].split("which gets tokens from ")[1]

    global_yml = tmp_path / ".scrapinghub.yml"
    setup.write(
        {
            "apikeys": {"default": KEY, "staging": KEY},
            "endpoints": {"staging": ENDPOINT},
        }
    )
    assert says("--endpoint", ENDPOINT) == f"{ENDPOINT} (given with --endpoint)."
    assert says("--endpoint", "staging") == (
        f"{ENDPOINT} (endpoint 'staging' in {global_yml})."
    )
    # a scrapinghub.yml of the directory that setup runs in decides too
    other = "https://other.example/api/"
    local_yml = Path.cwd() / "scrapinghub.yml"
    local_yml.write_text(
        yaml.safe_dump({"endpoints": {"default": other}, "apikeys": {other: KEY}})
    )
    assert says() == f"{other} (endpoint 'default' in {local_yml})."


def test_setup_without_the_helper_program_changes_nothing(setup):
    setup.write({"apikeys": {"default": KEY}})
    setup.program.unlink()
    result = setup("--git-url", GIT_URL)
    assert result.exit_code != 0
    assert "Could not find the git-credential-shub program" in result.output
    assert not setup.check.called
    assert setup.git == []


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


def test_setup_with_a_refused_key_changes_nothing(setup, tmp_path):
    setup.write({"apikeys": {"default": KEY}})
    setup.check.return_value = False
    result = setup("--git-url", GIT_URL)
    assert result.exit_code != 0
    assert "refused the API key" in result.output
    # where to replace it, not "shub login", which only knows the default endpoint
    assert f"from apikeys: default in {tmp_path / '.scrapinghub.yml'}" in result.output
    assert setup.git == []


def test_setup_goes_on_when_the_key_cannot_be_checked(setup):
    setup.write({"apikeys": {"default": KEY}})
    setup.check.side_effect = requests.ConnectionError()
    result = setup("--git-url", GIT_URL)
    assert result.exit_code == 0, result.output
    assert "Could not reach https://app.zyte.com/api/ to check" in result.output
    assert len(setup.git) == 3


def test_setup_says_what_git_could_not_do(setup):
    setup.write({"apikeys": {"default": KEY}})
    setup.git_fails = True
    result = setup("--git-url", GIT_URL)
    assert result.exit_code != 0
    assert "cannot lock config" in result.output
    setup.git_installed = False
    result = setup("--git-url", GIT_URL)
    assert result.exit_code != 0
    assert "git is not installed" in result.output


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
