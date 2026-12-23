# SPDX-License-Identifier: AGPL-3.0-only
"""The owner's acceptance of a real outside service. Run it on the PADOS computer when the service exists.

  python scripts/acceptance/external_acceptance.py oidc --provider entra
  python scripts/acceptance/external_acceptance.py gateway --provider company-gateway --model MODEL
  python scripts/acceptance/external_acceptance.py api-provider --provider model-api --model MODEL
  python scripts/acceptance/external_acceptance.py clamav
  python scripts/acceptance/external_acceptance.py webauthn --authenticator physical --device-make M --device-model N
  python scripts/acceptance/external_acceptance.py corpus --folder DIR --questions FILE --database-url URL

Each run writes one JSON evidence file (default folder: runtime/local/external-acceptance, which Git ignores).
Result and exit code: LIVE_PASS 0, FAIL 1, NOT_CONFIGURED 3, SIMULATED_PASS 4. A loopback address, a name reserved for
tests or any other stand-in can only give SIMULATED_PASS. docs/operations/EXTERNAL_ACCEPTANCE_RUNBOOK.md explains it.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

sys.path[:0] = [folder for folder in (str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[2]))
                if folder not in sys.path]

import external_people as people  # noqa: E402
import external_services as services  # noqa: E402
import httpx  # noqa: E402
import typer  # noqa: E402
from external_evidence import (  # noqa: E402
    CALL_SECONDS,
    EXIT_CODES,
    ROOT,
    Check,
    Context,
    Finding,
    NotConfigured,
    Refused,
    evidence,
)

from pados.config import get_settings  # noqa: E402
from pados.connectivity.storage import atomic_write_json  # noqa: E402
from pados.identity import cli  # noqa: E402

DEFAULT_OUT = ROOT / "runtime" / "local" / "external-acceptance"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--home", type=Path, help="the folder of an installed PADOS (reads its settings)")
    parser.add_argument("--base-url", help="address of the running PADOS on this computer")
    parser.add_argument("--token-file", type=Path, help="control token file")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="folder for the evidence file")
    parser.add_argument("--wait-seconds", type=float, default=300.0, help="how long to wait for the person")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("oidc").add_argument("--provider", required=True)
    for name in ("gateway", "api-provider"):
        connection = commands.add_parser(name)
        connection.add_argument("--provider", required=True)
        connection.add_argument("--model", help="needed when the service does not say which models are loaded")
    commands.add_parser("clamav")
    device = commands.add_parser("webauthn")
    device.add_argument("--authenticator", choices=("physical", "software"), required=True)
    device.add_argument("--device-make", required=True)
    device.add_argument("--device-model", required=True)
    corpus = commands.add_parser("corpus")
    corpus.add_argument("--folder", type=Path, required=True)
    corpus.add_argument("--questions", type=Path, required=True)
    corpus.add_argument("--database-url", required=True)
    corpus.add_argument("--min-success-at-5", type=float, default=services.MIN_SUCCESS)
    return parser


def _run(context: Context, args: argparse.Namespace) -> Finding:
    if args.command == "oidc":
        return people.oidc(context, provider_id=args.provider, wait_seconds=args.wait_seconds)
    if args.command in {"gateway", "api-provider"}:
        return services.connection(context, provider_id=args.provider, model=args.model,
                                   openai=args.command == "api-provider")
    if args.command == "clamav":
        return services.clamav(context)
    if args.command == "webauthn":
        return people.webauthn(context, authenticator=args.authenticator, make=args.device_make[:80],
                               model=args.device_model[:80], wait_seconds=args.wait_seconds)
    return services.corpus(context, folder=args.folder, questions_file=args.questions, database_url=args.database_url,
                           min_success=args.min_success_at_5)


def accept(context: Context, args: argparse.Namespace) -> dict[str, Any]:
    """Run one subcommand and write its evidence, whatever the result is."""
    started = context.clock()
    finding: Finding | None = None
    missing: tuple[str, ...] = ()
    try:
        finding = _run(context, args)
    except NotConfigured as error:
        missing = error.codes
    except Refused as error:
        finding = Finding((Check("run", "FAIL", error.code),))
    document = evidence(args.command, started, context.clock(), finding, missing)
    path = args.out / f"{args.command}-{started:%Y%m%dT%H%M%SZ}.json"
    atomic_write_json(path, document)
    for item in document["checks"]:
        context.say(f"{item['status']:5} {item['name']} {item['code'] or ''}".rstrip())
    for code in (*missing, *document.get("stand_ins", ())):
        context.say(f"      {code}")
    context.say(f"{document['result']}  evidence: {path}")
    return document


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.home is not None:
        from pados.install.envfile import bootstrap

        bootstrap(args.home)
    try:
        base_url = cli._base_url(args.base_url)
    except typer.Exit:  # the closed code was printed
        return EXIT_CODES["FAIL"]

    def token() -> str:
        try:
            return cli._control_value(args.token_file)
        except typer.Exit:
            raise NotConfigured("CONTROL_TOKEN_NOT_FOUND") from None

    with cli.client_factory(base_url) as api:
        api.timeout = httpx.Timeout(CALL_SECONDS)
        document = accept(Context(get_settings(), api, token), args)
    return EXIT_CODES[document["result"]]


if __name__ == "__main__":
    raise SystemExit(main())
