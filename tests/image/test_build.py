import re
from pathlib import Path
from unittest import mock

import pytest
from click.testing import CliRunner

from shub import exceptions as shub_exceptions
from shub.image.build import cli
from tests.utils import clean_progress_output, format_expected_progress

from .utils import with_docker_platform


@pytest.fixture
def test_mock():
    """Mock for shub image test command"""
    with mock.patch("shub.image.build.test_cmd") as m:
        yield m


def test_cli(docker_client_mock, project_dir, test_mock):
    docker_client_mock.build.return_value = [
        {"stream": "all is ok"},
        {"stream": "Successfully built 12345"},
    ]
    runner = CliRunner()
    result = runner.invoke(cli, ["dev", "-v"])
    assert result.exit_code == 0
    docker_client_mock.build.assert_called_with(
        **with_docker_platform(
            {
                "decode": True,
                "path": project_dir,
                "tag": "registry.io/user/project:1.0",
                "dockerfile": "Dockerfile",
                "nocache": False,
                "rm": True,
                "buildargs": {},
            }
        )
    )
    test_mock.assert_called_with("dev", None)


def test_cli_with_nocache(docker_client_mock, project_dir, test_mock):
    docker_client_mock.build.return_value = [
        {"stream": "all is ok"},
        {"stream": "Successfully built 12345"},
    ]
    runner = CliRunner()
    result = runner.invoke(cli, ["dev", "-v", "--no-cache"])
    assert result.exit_code == 0
    docker_client_mock.build.assert_called_with(
        **with_docker_platform(
            {
                "decode": True,
                "path": project_dir,
                "tag": "registry.io/user/project:1.0",
                "dockerfile": "Dockerfile",
                "nocache": True,
                "rm": True,
                "buildargs": {},
            }
        )
    )
    test_mock.assert_called_with("dev", None)


def test_cli_with_buildargs(docker_client_mock, project_dir, test_mock):
    docker_client_mock.build.return_value = [
        {"stream": "all is ok"},
        {"stream": "Successfully built 12345"},
    ]
    runner = CliRunner()
    result = runner.invoke(
        cli,
        [
            "dev",
            "-v",
            "-b",
            "AWS_KEY=asdasdeg",
            "-b",
            "AWS_SEC=ashthku",
            "-b",
            "PARAM=query=4",
        ],
    )
    assert result.exit_code == 0
    docker_client_mock.build.assert_called_with(
        **with_docker_platform(
            {
                "decode": True,
                "path": project_dir,
                "tag": "registry.io/user/project:1.0",
                "dockerfile": "Dockerfile",
                "nocache": False,
                "rm": True,
                "buildargs": {
                    "AWS_KEY": "asdasdeg",
                    "AWS_SEC": "ashthku",
                    "PARAM": "query=4",
                },
            }
        )
    )
    test_mock.assert_called_with("dev", None)


def test_cli_with_progress(docker_client_mock, project_dir, test_mock):
    docker_client_mock.build.return_value = [
        {"stream": "Step 1/3 : FROM some_image"},
        {"stream": "some internal actions"},
        {"stream": "Step 2/3 : RUN cmd1"},
        {"stream": "some other actions"},
        {"stream": "Step 3/3 : RUN cmd2"},
        {"stream": "Successfully built 12345"},
    ]
    runner = CliRunner()
    result = runner.invoke(cli, ["dev"])
    assert result.exit_code == 0
    expected = format_expected_progress(
        r"Building registry\.io/user/project:1\.0\."
        r"Steps:   0%\| +\| 0/1"
        r"Steps: 100%\|█+\| 3/3"
        r"The image registry\.io/user/project:1\.0 build is completed\."
    )
    assert re.search(clean_progress_output(result.output), expected)


def test_cli_custom_version(docker_client_mock, project_dir, test_mock):
    docker_client_mock.build.return_value = [
        {"stream": "all is ok"},
        {"stream": "Successfully built 12345"},
    ]
    runner = CliRunner()
    result = runner.invoke(cli, ["dev", "--version", "test"])
    assert result.exit_code == 0
    docker_client_mock.build.assert_called_with(
        **with_docker_platform(
            {
                "decode": True,
                "path": project_dir,
                "tag": "registry.io/user/project:test",
                "dockerfile": "Dockerfile",
                "nocache": False,
                "rm": True,
                "buildargs": {},
            }
        )
    )
    test_mock.assert_called_with("dev", "test")


def test_cli_no_dockerfile(docker_client_mock, project_dir):
    docker_client_mock.build.return_value = [
        {"error": "Minor", "errorDetail": "Testing output"},
        {"stream": "Successfully built 12345"},
    ]
    Path(project_dir, "Dockerfile").unlink()
    runner = CliRunner()
    result = runner.invoke(cli, ["dev"])
    assert result.exit_code == shub_exceptions.NotFoundException.exit_code


@pytest.mark.usefixtures("project_dir")
def test_cli_fail(docker_client_mock):
    docker_client_mock.build.return_value = [{"error": "Minor", "errorDetail": "Test"}]
    runner = CliRunner()
    result = runner.invoke(cli, ["dev"])
    assert result.exit_code == shub_exceptions.RemoteErrorException.exit_code


@pytest.mark.parametrize("skip_tests_flag", ["-S", "--skip-tests"])
def test_cli_skip_tests(docker_client_mock, test_mock, project_dir, skip_tests_flag):
    docker_client_mock.build.return_value = [
        {"stream": "all is ok"},
        {"stream": "Successfully built 12345"},
    ]
    runner = CliRunner()
    result = runner.invoke(cli, ["dev", skip_tests_flag])
    assert result.exit_code == 0
    docker_client_mock.build.assert_called_with(
        **with_docker_platform(
            {
                "decode": True,
                "path": project_dir,
                "tag": "registry.io/user/project:1.0",
                "dockerfile": "Dockerfile",
                "nocache": False,
                "rm": True,
                "buildargs": {},
            }
        )
    )
    assert test_mock.call_count == 0


@pytest.mark.parametrize("file_param", ["-f", "--file"])
def test_cli_custom_dockerfile(docker_client_mock, project_dir, test_mock, file_param):
    docker_client_mock.build.return_value = [
        {"stream": "all is ok"},
        {"stream": "Successfully built 12345"},
    ]
    runner = CliRunner()
    result = runner.invoke(cli, ["dev", file_param, "Dockerfile"])
    assert result.exit_code == 0
    docker_client_mock.build.assert_called_with(
        **with_docker_platform(
            {
                "decode": True,
                "path": project_dir,
                "tag": "registry.io/user/project:1.0",
                "dockerfile": "Dockerfile",
                "nocache": False,
                "rm": True,
                "buildargs": {},
            }
        )
    )
    test_mock.assert_called_with("dev", None)


@pytest.mark.usefixtures("project_dir")
@pytest.mark.parametrize("file_param", ["-f", "--file"])
def test_cli_missing_custom_dockerfile(docker_client_mock, file_param):
    docker_client_mock.build.return_value = [
        {"error": "Minor", "errorDetail": "Testing output"},
        {"stream": "Successfully built 12345"},
    ]
    runner = CliRunner()
    result = runner.invoke(cli, ["dev", file_param, "Dockerfile-missing"])
    assert result.exit_code == shub_exceptions.NotFoundException.exit_code


def test_cli_dockerfile_setting(docker_client_mock, project_dir, test_mock):
    config_path = Path(project_dir, "scrapinghub.yml")
    with config_path.open() as f:
        config = f.read()
    with config_path.open("w") as f:
        f.write(
            config.replace(
                "image: registry.io/user/project\n",
                "image: registry.io/user/project\n    dockerfile: Dockerfile-dev\n",
            )
        )
    with Path(project_dir, "Dockerfile-dev").open("w") as f:
        f.write("FROM python:3.10")
    docker_client_mock.build.return_value = [{"stream": "Successfully built 12345"}]
    runner = CliRunner()
    result = runner.invoke(cli, ["dev"])
    assert result.exit_code == 0
    assert docker_client_mock.build.call_args.kwargs["dockerfile"] == "Dockerfile-dev"
    result = runner.invoke(cli, ["dev", "-f", "Dockerfile"])
    assert result.exit_code == 0
    assert docker_client_mock.build.call_args.kwargs["dockerfile"] == "Dockerfile"
