import logging
from datetime import datetime, timezone

import click

from shub.utils import _escape_control_chars, get_job, job_resource_iter

HELP = """
Given a job ID, fetch the log of that job from Scrapy Cloud and print it.

A job ID consists of the Scrapinghub project ID, the numerical spider ID, and
the job ID, separated by forward slashes, e.g.:

    shub log 12345/2/15

You can also provide the Scrapinghub job URL instead:

    shub log https://app.zyte.com/p/12345/2/15

You can omit the project ID if you have a default target defined in your
scrapinghub.yml:

    shub log 2/15

Or use any target defined in your scrapinghub.yml:

    shub log production/2/15

If the job is still running, you can watch the log as it is being written by
providing the -f flag:

    shub log -f 2/15
"""

SHORT_HELP = "Fetch log from Scrapy Cloud"


@click.command(help=HELP, short_help=SHORT_HELP)
@click.argument("job_id")
@click.option(
    "-f", "--follow", help="output new log entries as they are produced", is_flag=True
)
@click.option("-n", "--tail", help="output last N log entries only", type=int)
@click.option(
    "--json", "json_", help="output log entries in JSON", is_flag=True, default=False
)
def cli(job_id, follow, tail, json_):
    job = get_job(job_id)
    for item in job_resource_iter(
        job, job.logs, follow=follow, tail=tail, output_json=json_
    ):
        if json_:
            click.echo(item)
        else:
            click.echo(
                "{} {} {}".format(
                    datetime.fromtimestamp(item["time"] / 1000, timezone.utc).replace(
                        tzinfo=None
                    ),
                    logging.getLevelName(int(item["level"])),
                    _escape_control_chars(str(item["message"]), keep="\t\n"),
                )
            )
