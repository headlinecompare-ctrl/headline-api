"""Lambda: apply the API's database migrations. Invoked by the deploy pipeline.

Creating a role and granting it read access to the collector's and analyzer's tables
needs the RDS master credentials. RDS generates and rotates them in Secrets Manager;
Terraform never sees the password.

Two functions share this job, so no Secrets Manager VPC endpoint (~$7/month) is needed:

* ``handler`` (outside the VPC) reads the master secret over the public AWS API and
  synchronously invokes the runner, passing the credentials in the invocation payload.
  Synchronous payloads are not stored or logged by Lambda.
* ``runner`` (inside the VPC) connects to PostgreSQL with them and applies the migrations.
  It never logs its event.
"""

from __future__ import annotations

import json
import logging
import os

import boto3
from botocore.config import Config

from headline_api import db

log = logging.getLogger()
log.setLevel(logging.INFO)


class MigrationError(RuntimeError):
    pass


def handler(_event, _context):
    secret = json.loads(
        boto3.client("secretsmanager").get_secret_value(SecretId=os.environ["MASTER_SECRET_ARN"])[
            "SecretString"
        ]
    )
    lam = boto3.client(
        "lambda", config=Config(read_timeout=900, retries={"max_attempts": 0})
    )  # a migration must never be sent twice by a client-side retry
    resp = lam.invoke(
        FunctionName=os.environ["RUNNER_FUNCTION"],
        InvocationType="RequestResponse",
        Payload=json.dumps({"username": secret["username"], "password": secret["password"]}),
    )
    body = json.loads(resp["Payload"].read() or b"null")
    if resp.get("FunctionError"):
        # The runner's error report (type, message, trace) never contains the credentials.
        raise MigrationError(json.dumps(body)[:4000])
    log.info("migrations complete: %s", body)
    return body


def runner(event, _context):
    conn = db.connect_admin(
        host=os.environ["DB_HOST"],
        port=int(os.environ.get("DB_PORT", "5432")),
        dbname=os.environ["DB_NAME"],
        user=event["username"],
        password=event["password"],
    )
    conn.autocommit = True  # each migration manages its own transaction
    try:
        applied = db.migrate(conn)
    finally:
        conn.close()
    log.info("migrations complete: %s", applied)
    return {"applied": applied}
