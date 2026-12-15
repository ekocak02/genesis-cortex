"""Network opt-in embedding adapter for a caller's OpenAI-compatible endpoint."""

from contextlib import closing
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from ipaddress import ip_address
import json
from math import isfinite
import os
import re
from socket import SHUT_RDWR
import ssl
from threading import Timer
from time import monotonic
from urllib.parse import unquote, urlsplit


_PROVIDER = "openai-compatible"
_ENVIRONMENT_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")
_DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_RESPONSE_LENGTH = re.compile(r"[0-9]{1,12}")


def _require(condition, code, message):
    if not condition:
        raise _ProviderError(code, message)


def _json_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("Duplicate JSON key")
        value[key] = item
    return value


def _invalid_constant(_):
    raise ValueError("Invalid JSON number")


def _interrupt(transport):
    try:
        transport.shutdown(SHUT_RDWR)
    except OSError:
        pass


def _read_response(response):
    _require(200 <= response.status < 300, "unavailable", "The provider rejected the request.")
    _require(response.getheader("Content-Encoding", "identity").lower() == "identity",
             "unavailable", "The provider used an unsupported response encoding.")
    lengths = response.headers.get_all("Content-Length", [])
    transfer = response.getheader("Transfer-Encoding")
    _require(len(lengths) <= 1 and (transfer is None or (transfer.lower() == "chunked" and not lengths)),
             "unavailable", "The provider returned invalid response framing.")
    length = None
    if lengths:
        _require(_RESPONSE_LENGTH.fullmatch(lengths[0]), "unavailable", "The provider returned an invalid response length.")
        length = int(lengths[0])
        _require(length <= _MAX_RESPONSE_BYTES, "limit", "The provider response exceeds the size limit.")
    raw = response.read(_MAX_RESPONSE_BYTES + 1)
    _require(len(raw) <= _MAX_RESPONSE_BYTES, "limit", "The provider response exceeds the size limit.")
    _require(length is None or length == len(raw), "unavailable", "The provider returned an incomplete response.")
    return raw


@dataclass(frozen=True)
class _Endpoint:
    scheme: str
    host: str
    port: int
    authority: str
    prefix: str
    key_env: str | None
    timeout: float

    def post(self, resource, body, content_type):
        headers = {"Host": self.authority, "Content-Type": content_type, "Accept": "application/json",
                   "Accept-Encoding": "identity", "Connection": "close"}
        if self.key_env is not None:
            key = os.environ.get(self.key_env)
            _require(key and len(key) <= 4096 and all("!" <= char <= "~" for char in key), "unavailable",
                     "The configured provider credential is missing or invalid.")
            headers["Authorization"] = "Bearer " + key

        try:
            raw = self._post(resource, body, headers)
        except _ProviderError:
            raise
        except (OSError, HTTPException, ValueError):
            raise _ProviderError("unavailable", "The provider connection failed or timed out.") from None
        try:
            response = json.loads(raw.decode("utf-8"), object_pairs_hook=_json_object, parse_constant=_invalid_constant)
        except (ValueError, RecursionError):
            raise _ProviderError("unavailable", "The provider returned an invalid JSON response.") from None
        _require(type(response) is dict, "unavailable", "The provider returned an invalid JSON response.")
        return response

    def _post(self, resource, body, headers):
        # HTTPConnection connects directly, without environment proxy discovery or redirects.
        if self.scheme == "https":
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.load_default_certs()
            connection = HTTPSConnection(self.host, self.port, timeout=self.timeout, context=context)
        else:
            connection = HTTPConnection(self.host, self.port, timeout=self.timeout)
        deadline = monotonic() + self.timeout
        with closing(connection):
            connection.connect()
            transport = connection.sock
            remaining = deadline - monotonic()
            _require(remaining > 0, "unavailable", "The provider connection timed out.")
            transport.settimeout(remaining)
            timer = Timer(remaining, _interrupt, (transport,))
            timer.daemon = True
            timer.start()
            try:
                connection.request("POST", self.prefix + resource, body=body, headers=headers)
                with closing(connection.getresponse()) as response:
                    raw = _read_response(response)
                _require(monotonic() <= deadline, "unavailable", "The provider connection timed out.")
                return raw
            finally:
                timer.cancel()
                timer.join()


def _endpoint(value, key_env, timeout):
    bad_endpoint = "Expected an explicit HTTPS or loopback HTTP API base URL."
    _require(type(value) is str and 0 < len(value) <= 2048 and all("!" <= char <= "~" for char in value)
             and not any(char in value for char in "\\?#"), "invalid_request", bad_endpoint)
    try:
        url = urlsplit(value)
        explicit_port = url.port
        host = url.hostname
        path = unquote(url.path, errors="strict")
    except ValueError:
        raise _ProviderError("invalid_request", bad_endpoint) from None
    _require(url.scheme in ("https", "http") and host and url.username is None and url.password is None
             and explicit_port != 0 and "%" not in host, "invalid_request", bad_endpoint)
    _require(not re.search(r"%(?![A-Fa-f0-9]{2})", url.path) and "//" not in path
             and "\\" not in path and all(ord(char) >= 32 and ord(char) != 127 for char in path)
             and not {".", ".."}.intersection(path.split("/")), "invalid_request", bad_endpoint)
    try:
        address = ip_address(host)
    except ValueError:
        address = None
        _require("[" not in url.netloc and len(host) <= 253
                 and all(_DNS_LABEL.fullmatch(label) for label in host.split(".")), "invalid_request", bad_endpoint)
    if url.scheme == "http":
        _require(host == "localhost" or (address is not None and address.is_loopback), "invalid_request", bad_endpoint)
    _require(key_env is None or (type(key_env) is str and _ENVIRONMENT_NAME.fullmatch(key_env)),
             "invalid_request", "Invalid provider credential environment name.")
    _require(type(timeout) in (int, float) and 0 < timeout <= 120,
             "invalid_request", "Provider timeout must be greater than zero and at most 120 seconds.")
    authority = f"[{host}]" if address is not None and address.version == 6 else host
    port_pattern = r":[0-9]+" if explicit_port is not None else ""
    _require(re.fullmatch(re.escape(authority) + port_pattern, url.netloc.lower()), "invalid_request", bad_endpoint)
    if explicit_port is not None:
        authority += f":{explicit_port}"
    port = explicit_port or (443 if url.scheme == "https" else 80)
    # Plain HTTP must never depend on DNS or an ambient localhost mapping.
    target = "127.0.0.1" if url.scheme == "http" and host == "localhost" else host
    return _Endpoint(url.scheme, target, port, authority, url.path.rstrip("/"), key_env, float(timeout))


def _configuration(config, extra_fields=(), extra_options=()):
    required = {"provider", "model", "options"}
    _require(type(config) is dict and required <= config.keys() <= required | {"device", *extra_fields}
             and config["provider"] == _PROVIDER and config.get("device", "remote") == "remote",
             "invalid_request", "Invalid OpenAI-compatible provider configuration.")
    model = config["model"]
    _require(type(model) is str and model.strip() and len(model) <= 256 and model.isprintable(),
             "invalid_request", "Expected an explicit provider model.")
    options = config["options"]
    _require(type(options) is dict and "base_url" in options
             and options.keys() <= {"base_url", "api_key_env", "timeout", *extra_options},
             "invalid_request", "Invalid OpenAI-compatible provider options.")
    key_env = options.get("api_key_env")
    _require("api_key_env" not in options or type(key_env) is str,
             "invalid_request", "Invalid provider credential environment name.")
    adapter = _endpoint(options["base_url"], key_env, options.get("timeout", 30))
    return model, options, adapter


_MAX_RESPONSE_BYTES = 16 * 1024 * 1024
_MAX_REQUEST_BYTES = 4 * 1024 * 1024
_MAX_DIMENSIONS = 8192
_MAX_TEXTS = 16384
_BATCH = 64
_PREFIX_OPTIONS = {"query: ": "query_prefix", "passage: ": "passage_prefix"}


class _ProviderError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _vectors(response, expected, dimensions):
    message = "The provider returned invalid embedding vectors."
    data = response.get("data")
    _require(type(data) is list and len(data) == expected, "unavailable", message)
    ordered = [None] * expected
    for row in data:
        _require(type(row) is dict, "unavailable", message)
        index, values = row.get("index"), row.get("embedding")
        _require(type(index) is int and 0 <= index < expected and ordered[index] is None
                 and type(values) is list and 1 <= len(values) <= _MAX_DIMENSIONS,
                 "unavailable", message)
        if dimensions is None:
            dimensions = len(values)
        _require(len(values) == dimensions and all(type(value) in (int, float) for value in values),
                 "unavailable", message)
        try:
            vector = [float(value) for value in values]
        except OverflowError:
            raise _ProviderError("unavailable", message) from None
        _require(all(isfinite(value) for value in vector), "unavailable", message)
        ordered[index] = vector
    return ordered, dimensions


def _text_prefix(prefix):
    message = "Invalid provider embedding prefix."
    _require(type(prefix) is str and len(prefix) <= 256 and "\0" not in prefix, "invalid_request", message)
    try:
        prefix.encode("utf-8")
    except UnicodeError:
        raise _ProviderError("invalid_request", message) from None
    return prefix


class _Encoder:
    def __init__(self, model, endpoint, dimensions, prefixes):
        self._model = model
        self._endpoint = endpoint
        self._dimensions = dimensions
        self._prefixes = prefixes

    def encode(self, texts, prefix):
        """Encode explicit texts in input order, preserving the supplied prefix."""
        _require(type(texts) is list and len(texts) <= _MAX_TEXTS, "invalid_request", "Invalid provider embedding input.")
        texts = tuple(texts)
        prefix = _text_prefix(prefix)
        prefix = self._prefixes.get(prefix, prefix)
        _require(all(type(text) is str and text.strip() and len(text) <= 65536 and "\0" not in text for text in texts),
                 "invalid_request", "Invalid provider embedding input.")
        try:
            for text in texts:
                text.encode("utf-8")
        except UnicodeError:
            raise _ProviderError("invalid_request", "Invalid provider embedding text encoding.") from None
        result = []
        dimensions = self._dimensions
        for start in range(0, len(texts), _BATCH):
            inputs = [prefix + text for text in texts[start:start + _BATCH]]
            request = {"model": self._model, "input": inputs, "encoding_format": "float"}
            if self._dimensions is not None:
                request["dimensions"] = self._dimensions
            body = json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            _require(len(body) <= _MAX_REQUEST_BYTES, "limit", "The provider request exceeds the size limit.")
            response = self._endpoint.post("/embeddings", body, "application/json")
            vectors, dimensions = _vectors(response, len(inputs), dimensions)
            result.extend(vectors)
        return result


def create(config):
    """Build an offline configuration after the caller grants network access."""
    model, options, endpoint = _configuration(config, extra_fields=("threshold",),
                                               extra_options=("dimensions", *_PREFIX_OPTIONS.values()))
    threshold = config.get("threshold", 0)
    _require(type(threshold) in (int, float) and -1 <= threshold <= 1, "invalid_request", "Invalid embedding threshold.")
    dimensions = options.get("dimensions")
    _require("dimensions" not in options or (type(dimensions) is int and 1 <= dimensions <= _MAX_DIMENSIONS),
             "invalid_request", "Invalid provider embedding dimensions.")
    prefixes = {prefix: _text_prefix(options.get(name, prefix)) for prefix, name in _PREFIX_OPTIONS.items()}
    return _Encoder(model, endpoint, dimensions, prefixes)
