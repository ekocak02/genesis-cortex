"""Read a single JSON request and write one response."""

import argparse
import json
from math import isfinite
import re
import sys

from . import _COMMANDS, _CONFIRMABLE, __version__, run


MAX_INPUT_BYTES = 64 * 1024 * 1024


class UsageError(ValueError):
    """An invalid CLI invocation."""


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's default diagnostic includes raw values from argv.
        raise UsageError("Invalid arguments")


class Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            raise UsageError("Repeated argument")
        setattr(namespace, self.dest, values)


def _parser():
    parser = Parser(prog="genesis-cortex", allow_abbrev=False,
                    description="Read, retrieve, and propose changes to caller-provided Cortex records.",
                    epilog="Commands except demo take one JSON object from stdin and return JSON. "
                           "Approval applies to the exact proposal and state. The CLI does not write either back.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in _COMMANDS:
        child = subparsers.add_parser(command, allow_abbrev=False)
        if command in _CONFIRMABLE:
            child.add_argument("--confirm", action=Once, metavar="SHA256",
                               help="approval digest from a preview of the same request")
        if command == "search":
            child.add_argument("--jina-model", action=Once, metavar="LOCAL_DIR",
                               help="use a local Jina model instead of the default lexical search")
            child.add_argument("--trust-local-model-code", action="store_true",
                               help="explicitly allow Python code in the selected local model directory")
    return parser


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError("Non-finite JSON number")


def _finite_float(value):
    number = float(value)
    if not isfinite(number):
        _invalid_constant(value)
    return number


def _validate_strings(value):
    if isinstance(value, str):
        value.encode("utf-8")
    elif isinstance(value, list):
        for item in value:
            _validate_strings(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            key.encode("utf-8")
            _validate_strings(item)


def _read(stream):
    raw = stream.read(MAX_INPUT_BYTES + 1)
    if len(raw) > MAX_INPUT_BYTES:
        raise ValueError("Input exceeds size limit")
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique,
                      parse_constant=_invalid_constant, parse_float=_finite_float)
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object")
    _validate_strings(data)
    return data


def _options(args):
    confirm = getattr(args, "confirm", None)
    if confirm is not None and re.fullmatch(r"[0-9a-f]{64}", confirm) is None:
        raise UsageError("Invalid confirmation")
    model = getattr(args, "jina_model", None)
    trust = getattr(args, "trust_local_model_code", False)
    if (model is not None) != trust or model == "":
        raise UsageError("Both local model options are required together")
    return confirm, model


def main(argv=None):
    try:
        args = _parser().parse_args(argv)
        confirm, model = _options(args)
        data = {} if args.command == "demo" else _read(sys.stdin.buffer)
        encoder = None
        if model is not None:
            from .jina import GPUEncoder
            encoder = GPUEncoder(model, trust_local_code=True)
        result = run(args.command, data, confirm=confirm, encoder=encoder)
        encoded = (json.dumps(result, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    except UsageError:
        print("genesis-cortex: invalid arguments; see --help", file=sys.stderr)
        return 2
    except (ValueError, RecursionError):
        print("genesis-cortex: invalid request", file=sys.stderr)
        return 1
    except Exception:
        # An optional backend may include user paths or text in its exception.
        print("genesis-cortex: request failed", file=sys.stderr)
        return 1
    sys.stdout.buffer.write(encoded)
    return 0


if __name__ == "__main__":
    sys.exit(main())
