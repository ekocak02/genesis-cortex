"""Compare the Python and JSON interfaces with the same synthetic request."""
import json
import subprocess
import sys

from genesis_cortex import __version__, run

EXPECTED = "0.2.0"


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


if __name__ == "__main__":
    main()
