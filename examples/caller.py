"""Compare the compatibility and ranked Python and JSON interfaces."""
import json
import subprocess
import sys

from genesis_cortex import __version__, run

EXPECTED = "0.3.0"


def via_cli(command, data):
    cli = [sys.executable, "-B", "-m", "genesis_cortex"]
    version = subprocess.check_output([*cli, "--version"], timeout=10).decode().strip()
    if version != f"genesis-cortex {EXPECTED}":
        raise RuntimeError("Unsupported Cortex CLI version")
    result = subprocess.run([*cli, command], input=json.dumps(data).encode("utf-8"),
                            stdout=subprocess.PIPE, check=True, timeout=10)
    return json.loads(result.stdout)


def main():
    if __version__ != EXPECTED:
        raise RuntimeError("Unsupported Cortex API version")
    data = {
        "documents": {"garden": "Seeds arrived."},
        "locations": [{"source": "garden", "line": 1}],
        "claims": [{"source": "garden", "line": 1, "quote": "Seeds arrived"}],
    }
    result = run("verify", data)
    if result != via_cli("verify", data) or result["status"] != "quote_verified":
        raise RuntimeError("Unexpected verification result")
    print(json.dumps(result))

    request = {
        "documents": {"garden": "Seeds arrived."},
        "query": "seeds",
        "today": "2026-04-04",
        "ranking": "lexical",
        "audience": "owner",
        "access": {"garden": ["owner"]},
    }
    ranked = run("search", request)
    if ranked != via_cli("search", request) or ranked["action"] != "inspect_sources":
        raise RuntimeError("Unexpected ranked search result")
    proof = dict(request=request, result=ranked, claims=data["claims"])
    verified = run("verify", proof)
    if verified != via_cli("verify", proof) or verified["status"] != "quote_verified":
        raise RuntimeError("Unexpected ranked verification result")
    print(json.dumps(verified))


if __name__ == "__main__":
    main()
