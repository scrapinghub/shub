=======
Changes
=======

2.19.1 (unreleased)
===================

-   Reverted a 2.19.0 change that made ``shub deploy`` and ``shub build-egg``
    leave out files that git considers ignored when building the egg. It
    silently broke projects that rely on gitignored files being deployed,
    e.g. files with secrets. The egg is once again built from the working
    directory as-is. To build the egg only from the files committed to git
    ``HEAD``, use ``--from-head``.

2.19.0 (2026-12-08)
===================

-   Backward-incompatible changes:

    -   shub no longer reads deploy targets from the ``[deploy]`` sections of
        ``scrapy.cfg``, and no longer migrates them, or API keys from
        ``~/.netrc``, to ``scrapinghub.yml``. This migration from shub 1.x
        configuration was done automatically by earlier shub versions.

    -   ``shub.utils.get_job()`` now returns a `python-scrapinghub
        <https://python-scrapinghub.readthedocs.io/en/latest/>`__ job instead
        of a python-hubstorage job.

    -   Removed leftover support for running shub as a PyInstaller-frozen
        binary.

-   Dependency changes:

    -   pip 21.2 or later is now required.

    -   click 8.0 or later is now required.

    -   ``tqdm`` is no longer pinned to 4.55.1: later versions can now be
        used.

-   Deprecation removals:

    -   The ``shub deploy-egg`` and ``shub deploy-reqs`` commands. Define the
        eggs and the requirements file of your project in ``scrapinghub.yml``
        instead.

    -   The ``-d/--debug`` option of ``shub image`` subcommands. Use
        ``-v/--verbose`` instead.

    -   The ``--async`` option of ``shub image deploy`` and ``shub image
        upload``.

    -   The ``--base-deps`` option of ``shub image init``. Use ``--add-deps``
        instead.

    -   Support for the ``images`` section of ``scrapinghub.yml``, which is
        now ignored. Use the global ``image`` setting, or the ``image``
        setting of each project, instead.

    -   The fallback to the ``list-spiders`` command in custom Docker images.
        Custom Docker images must now provide the ``shub-image-info``
        command.

    -   ``ShubConfig.get_target()`` and ``shub.config.get_target()``. Use
        ``ShubConfig.get_target_conf()`` and
        ``shub.config.get_target_conf()`` instead.

    -   Calling ``shub.utils.update_yaml_dict()`` without a path.

-   Deprecations:

    -   ``shub deploy --build-egg``, in favor of the new ``shub build-egg``
        command. The option keeps working, and now behaves like the new
        command: it ignores the target argument, it no longer requires a
        configured target and API key, and, if the target uses a custom
        Docker image, it no longer uploads that image instead of building an
        egg. Also, ``deploy_cmd()`` no longer has a ``build_egg`` parameter.

    -   Calling ``ShubConfig.save()`` without a path. Pass
        ``shub.config.GLOBAL_SCRAPINGHUB_YML_PATH`` to save to the global
        configuration file.

-   New ``shub build-egg FILENAME`` command to build the egg of the project
    and write it to ``FILENAME``, without deploying it. It does not require a
    configured target or API key.

-   ``shub deploy`` now builds the egg from a copy of the working directory
    that leaves out anything git considers ignored (e.g. via
    ``.gitignore``), when run inside a git repository. This keeps build
    artifacts, local secrets, and stray virtualenvs out of the deploy by
    default. Uncommitted changes to tracked files, and new untracked files
    that aren't gitignored, are still included. Projects that aren't inside
    a git repository, or where ``git`` isn't available, keep the previous
    behavior of deploying the working directory as-is.

-   New ``--from-head`` option of ``shub deploy`` and ``shub build-egg`` to
    build the egg only from the files committed to git ``HEAD``, leaving out
    uncommitted changes and untracked files.

-   ``shub deploy`` and ``shub build-egg`` can now be run from any
    subdirectory of a Scrapy project, not only from the directory that
    contains ``scrapy.cfg``.

-   When ``shub deploy`` creates a new ``scrapinghub.yml`` for a project that
    does not use a custom Docker image, it now sets ``stack`` to the latest
    Scrapy stack released in the `scrapinghub-stack-scrapy
    <https://github.com/scrapinghub/scrapinghub-stack-scrapy/tags>`__
    repository, frozen to its release date (e.g. ``scrapy:2.18-20260824``).
    If that repository cannot be reached, e.g. while offline, the latest stack
    at the time of this release is used instead. Previously, no stack was set,
    so Scrapy Cloud used its default stack, which can be much older. Existing
    ``scrapinghub.yml`` files are not modified, and a default stack already
    configured elsewhere (e.g. in ``~/.scrapinghub.yml``) is respected.

-   New ``shub list-stacks`` command to list the Scrapy Cloud stacks that you
    can set as the ``stack`` of your project, newest first: the latest
    release of each Scrapy version, or every release with ``--all``.

-   New ``shub jobs`` command to list the latest jobs of a project or of a
    spider, so that you can find a job key without opening the web interface.
    It supports ``--limit``, ``--filter`` (by state, tag, or spider
    argument), and ``--orderby``. It fails with an error, instead of listing
    no jobs, if the project does not exist or your account cannot access it.

-   New ``shub find-jobs`` command to find the finished jobs of a project, or
    of a spider, with at least one request, item or log entry matching the
    given filters.

-   New ``shub git setup`` command to set up git, once per machine, for the
    repositories of your Scrapy Cloud projects. Afterwards, plain git
    commands, such as ``git clone`` or ``git push``, work on them with
    nothing to type and no token to copy: for the address of Zyte's git
    service only, git asks the new ``git-credential-shub`` credential helper
    for a short-lived token to the repository, which it gets with your API
    key. The address of the git service must be given with ``--git-url`` or
    the ``SHUB_GIT_URL`` environment variable. Use ``--remove`` to undo the
    setup.

-   New ``-i/--inherit-from`` option of ``shub schedule`` to reuse the spider
    arguments, job-specific settings, environment variables and tags of a
    previous job. Add ``--inherit-args``, ``--inherit-settings``,
    ``--inherit-environment`` or ``--inherit-tags`` to inherit only some of
    them. Values passed through other options take precedence over inherited
    ones.

-   Shell completion now completes spider names in ``shub schedule``. See the
    quickstart for how to enable shell completion.

-   The ``requirements.file`` setting of ``scrapinghub.yml`` can now point to
    a ``setup.py`` file (``install_requires``), or to a ``pyproject.toml``
    file with a ``[project]`` table and no ``[tool.poetry]`` table
    (``dependencies``).

-   New ``dockerfile`` project setting of ``scrapinghub.yml`` to set the
    Dockerfile to build the custom Docker image of the project from. It
    defaults to ``Dockerfile``, and the ``-f/--file`` option of ``shub image
    build`` and ``shub image upload`` still takes precedence over it.

-   API keys in ``scrapinghub.yml`` can now be keyed by endpoint URL, which
    takes precedence over the endpoint name unless a project sets
    ``apikey``. ``shub login`` saves the API key this way, and ``shub
    logout`` removes it, when the ``scrapinghub.yml`` of the current project
    sets a different default endpoint than ``~/.scrapinghub.yml``.

-   ``shub login`` now sends the API key to validate it as the user name of
    HTTP basic authentication, instead of in the URL, where servers and
    proxies may log it. Its API key prompt now links to the API key page of
    the endpoint in use, instead of always to that of ``app.zyte.com``.

-   ``shub image deploy``, ``shub image push`` and ``shub image upload`` no
    longer require a prior ``shub login`` when ``--apikey`` is given.

-   shub now finds the settings module of your project the way Scrapy does:
    the ``SCRAPY_SETTINGS_MODULE`` environment variable takes precedence over
    ``scrapy.cfg``, and the ``SCRAPY_PROJECT`` environment variable selects
    the entry of the ``[settings]`` section of ``scrapy.cfg`` instead of
    ``default``. This lets ``shub deploy`` and ``shub image init`` work when
    ``scrapy.cfg`` has no ``[settings]`` section or uses a non-default project
    name.

-   ``shub image init --project`` now writes the settings module of the given
    project to the generated Dockerfile, instead of that of the ``default``
    project, and takes precedence over ``SCRAPY_SETTINGS_MODULE``.

-   The Scrapy settings module must now be a dotted Python module path, such
    as ``myproject.settings``, and anything else is reported as a
    configuration error. Previously, it was written as-is to the
    ``setup.py`` and Dockerfile that shub generates, so a value with line
    breaks or quotes could add arbitrary lines to them.

-   When a deploy fails, shub now shows the errors that Scrapy Cloud reports
    for each field, and, if the project is rejected, a hint to check the
    project ID and that your API key has access to it.

-   ``shub deploy --egg`` now fails with an error for targets that use a
    custom Docker image, instead of ignoring the egg.

-   ``shub image upload`` now uses the same version for its build, push and
    deploy steps when ``--version`` is not given.

-   ``GIT`` and ``HG`` deploy versions are now stripped of unsupported
    characters, such as ``/`` in branch names, as ``AUTO`` versions already
    were.

-   ``shub image push`` now passes the registry credentials to Docker
    directly, so that a stale entry for the registry in the Docker credential
    store no longer gets in the way.

-   Deploying a project with a ``Pipfile`` now runs ``pipenv requirements``
    to build the requirements file, instead of using pipenv internals, so
    the ``pipenv`` command must be installed.

-   ``shub migrate-eggs`` now aborts if you do not confirm the eggs
    directory, instead of migrating the eggs anyway.

-   ``shub bootstrap`` now rejects example projects whose path is absolute
    or contains ``..``, which could make it move a directory from outside the
    downloaded archive.

2.18.1 (2026-07-08)
===================

-   ``shub.config.load_shub_config()`` now also reads ``SHUB_APIKEY`` from the
    nearest ``.env`` file, not just the ``shub`` CLI. Previously this only
    worked when invoking the ``shub`` command.

2.18.0 (2026-06-19)
===================

-   Load the ``SHUB_APIKEY`` environment variable from a ``.env`` file via
    `python-dotenv`. Use the new ``--dotenv-path`` option to point ``shub`` at
    a file other than the default ``.env``.

2.17.1 (2026-04-21)
===================

-   Prioritize the `SHUB_APIKEY` environment variable over the local
    `scrapinghub.yml` configuration.

-   Update references from "Scrapinghub" to "Zyte" in the scheduling
    documentation.

2.17.0 (2026-04-07)
===================

-   Drop support for Python 3.9.

-   Made the documentation more LLM-friendly, with markdown versions of every
    page and :file:`llms.txt` and :file:`llms-full.txt` files.

2.16.0 (2025-11-05)
===================

-   Drop support for Python 3.6, 3.7 & 3.8.

-   Add support for Python 3.13 & 3.14.

-   Fix ``shub image upload`` documentation.

-   Add support for current Poetry versions.

-   Fix link to get apikey in ``shub login`` command.

-   Modernize generated Dockerfile (``shub image init`` command).


2.15.4 (2024-02-08)
===================

-   Support Docker server 25+.


2.15.3 (2024-01-23)
===================

-   Fix ``shub image deploy`` failing on Python 3.8 and 3.9.


2.15.2 (2024-01-17)
===================

-   Add support for Python 3.12.

-   Remove remnants of Python 2 support.

-   Start a changelog.
