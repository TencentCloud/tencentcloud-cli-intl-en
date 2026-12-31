# -*- coding: utf-8 -*-

import json
import logging
import os
import platform
import re
import sys
import threading
import time
import traceback

import six

import tccli.options_define as options_define
from tccli import __version__
from tccli.utils import Utils

# Global logger name used inside tencentcloud-sdk-python to record HTTP requests and responses.
SDK_LOGGER_NAME = "tencentcloud_sdk_common"

# Case-insensitive truthy values recognized for the TCCLI_DEBUG environment variable.
_TRUTHY_ENV_VALUES = ("1", "true", "yes", "on")

# Normalized sensitive field names (lowercase with hyphens and underscores stripped),
# aligned with configure.py masking rules (including SecretId / TmpSecretId).
_SENSITIVE_FIELD_NAMES = frozenset([
    "secretid",
    "tmpsecretid",
    "secretkey",
    "tmpsecretkey",
    "token",
    "xtctoken",
    "accesstoken",
    "refreshtoken",
    "loginskey",
    "logintoken",
    "samlassertion",
    "samlresponse",
])

# CLI options whose values must be masked in argv logs.
_CLI_SENSITIVE_FLAGS = frozenset([
    "--secretId",
    "--secretKey",
    "--token",
])

# Fallback regex matching sensitive key-value pairs in partial/non-strict JSON text.
_JSON_SENSITIVE_KEY_RE = re.compile(
    r'("(?:secret_?id|tmp_?secret_?id|secret_?key|tmp_?secret_?key|x-tc-token|token|'
    r'access_?token|refresh_?token|login_?skey|login_?token|'
    r'saml_?assertion|saml_?response)"\s*:\s*")([^"]*)(")',
    re.IGNORECASE,
)

# Fallback regex matching sensitive parameters in URL query strings or form payloads.
_QUERY_SENSITIVE_RE = re.compile(
    r'((?:^|[?&])(?:token|secret_?id|secret_?key|access_?token|refresh_?token)=)([^&\s]+)',
    re.IGNORECASE,
)

# Regexes matching X-TC-Token and Authorization Credential=<SecretId>/... in HTTP headers.
_HEADER_TOKEN_RE = re.compile(r"(?im)^(\s*X-TC-Token\s*:\s*)(.+?)\s*$")
_AUTH_CREDENTIAL_RE = re.compile(r"(?i)(\bCredential=)([^/,\s]+)")

_state_lock = threading.Lock()
_debug_enabled = False
_env_logged = False
_sdk_handler = None
_file_logger = None
_original_api_request_init = None
_sso_not_found_polls = 0


# ==============================================================================
# 1. Debug Session State & Base Logging Output
# ==============================================================================

def _is_env_debug_enabled():
    """Return whether debug mode is enabled via the TCCLI_DEBUG environment variable."""
    val = os.environ.get(options_define.ENV_DEBUG, "")
    return val.strip().lower() in _TRUTHY_ENV_VALUES


def _has_debug_flag(args=None):
    """Return whether the argument list contains the --debug flag."""
    if args is None:
        args = sys.argv[1:]
    return ("--" + options_define.Debug) in args


def is_debug_enabled():
    """Return whether debug mode is currently enabled."""
    return _debug_enabled


def setup_from_args(args=None):
    """Initialize debug mode from CLI arguments and TCCLI_DEBUG, returning whether enabled."""
    if args is None:
        args = sys.argv[1:]
    if _has_debug_flag(args) or _is_env_debug_enabled():
        enable_debug()
        _log_cli_env_once(args)
        return True
    disable_debug()
    return False


def enable_debug():
    """Enable debug mode and idempotently attach SDKDebugHandler (with propagate disabled)."""
    global _debug_enabled, _sdk_handler
    with _state_lock:
        _debug_enabled = True
        _patch_sdk_api_request()
        sdk_logger = logging.getLogger(SDK_LOGGER_NAME)
        sdk_logger.setLevel(logging.DEBUG)
        sdk_logger.propagate = False
        if _sdk_handler is None:
            _sdk_handler = SDKDebugHandler()
        if _sdk_handler not in sdk_logger.handlers:
            sdk_logger.addHandler(_sdk_handler)


def _close_file_logger_unlocked():
    """Close and detach file handlers associated with _file_logger (caller must hold _state_lock)."""
    global _file_logger
    if _file_logger is None:
        return
    for handler in list(_file_logger.handlers):
        _file_logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:
            pass
    _file_logger = None


def disable_debug():
    """Disable debug mode, detach SDKDebugHandler, release log file handles, and reset state."""
    global _debug_enabled, _env_logged, _sso_not_found_polls
    with _state_lock:
        _debug_enabled = False
        _env_logged = False
        _sso_not_found_polls = 0
        _unpatch_sdk_api_request()
        _close_file_logger_unlocked()
        sdk_logger = logging.getLogger(SDK_LOGGER_NAME)
        if _sdk_handler is not None and _sdk_handler in sdk_logger.handlers:
            sdk_logger.removeHandler(_sdk_handler)
        sdk_logger.setLevel(logging.NOTSET)
        sdk_logger.propagate = True


def reset_session():
    """Reset per-invocation session markers and release file handles (called at the end of main())."""
    global _env_logged, _sso_not_found_polls
    with _state_lock:
        _env_logged = False
        _sso_not_found_polls = 0
        _close_file_logger_unlocked()


def _elapsed_ms(start_ts, end_ts=None):
    """Compute non-negative elapsed milliseconds between two timestamps."""
    now = time.time() if end_ts is None else end_ts
    return max(0, int(round((now - start_ts) * 1000.0)))


def _format_timestamp(ts=None):
    """Format local timestamp with millisecond precision: YYYY-MM-DD HH:MM:SS.mmm."""
    now = time.time() if ts is None else ts
    lt = time.localtime(now)
    ms = min(999, max(0, int(round((now - int(now)) * 1000.0))))
    return "%s.%03d" % (time.strftime("%Y-%m-%d %H:%M:%S", lt), ms)


def _write_stderr(text):
    """Write debug text dynamically to the current sys.stderr (compatible with Python 2/3 and test redirects)."""
    stream = sys.stderr
    if stream is None:
        return
    if not text.endswith("\n"):
        text = text + "\n"
    try:
        if six.PY2:
            if isinstance(text, six.text_type):
                text = text.encode("utf-8")
        elif isinstance(text, six.binary_type):
            text = text.decode("utf-8", "replace")
        stream.write(text)
        if hasattr(stream, "flush"):
            stream.flush()
    except Exception:
        pass


def _get_file_logger():
    """Lazily initialize and return the file Logger writing to ~/.tccli/log/tccli.log."""
    global _file_logger
    if _file_logger is not None:
        return _file_logger
    with _state_lock:
        if _file_logger is None:
            from tccli.log import init
            logger = init("tccli.debug")
            logger.setLevel(logging.DEBUG)
            logger.propagate = False
            _file_logger = logger
    return _file_logger


def _write_file_log(message):
    """Mirror sanitized debug messages into ~/.tccli/log/tccli.log (ignoring file I/O errors)."""
    try:
        log_msg = message
        if six.PY2 and isinstance(log_msg, six.text_type):
            log_msg = log_msg.encode("utf-8")
        elif not six.PY2 and isinstance(log_msg, six.binary_type):
            log_msg = log_msg.decode("utf-8", "replace")
        _get_file_logger().debug(log_msg)
    except Exception:
        pass


def debug_log(message, ts=None):
    """Write sanitized debug output to both stderr and the local log file when debug mode is enabled."""
    if not is_debug_enabled():
        return
    _write_stderr("[DEBUG] [%s] %s" % (_format_timestamp(ts), message))
    _write_file_log(message)


# ==============================================================================
# 2. Sensitive Data Masking & Sanitization
# ==============================================================================

def _is_sensitive_key(key):
    """Return whether a normalized field name belongs to the sensitive field set."""
    if not isinstance(key, six.string_types):
        key = str(key)
    normalized = key.lower().replace("-", "").replace("_", "")
    return normalized in _SENSITIVE_FIELD_NAMES


def _decode_utf8_or_placeholder(raw_bytes):
    """Decode bytes as UTF-8 text or return a byte-length placeholder on decode failure."""
    try:
        return raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return "<binary payload: %d bytes>" % len(raw_bytes)


def mask_secret_value(value):
    """Mask a secret value: 8 asterisks when length <= 8, otherwise 16 asterisks plus last 4 chars."""
    if value is None:
        return None
    if isinstance(value, six.binary_type):
        try:
            text = value.decode("utf-8")
        except UnicodeDecodeError:
            return "<binary secret: %d bytes>" % len(value)
    elif isinstance(value, six.string_types):
        text = value
    else:
        text = str(value)

    if text == "":
        return ""
    if len(text) <= 8:
        return "*" * 8
    return "*" * 16 + text[-4:]


def sanitize_argv(argv):
    """Return a copy of argv with --secretId, --secretKey, and --token values masked."""
    if not argv:
        return []
    result = []
    i = 0
    n = len(argv)
    while i < n:
        tok = argv[i]
        if isinstance(tok, six.string_types):
            if "=" in tok:
                flag, val = tok.split("=", 1)
                if flag in _CLI_SENSITIVE_FLAGS:
                    result.append(flag + "=" + mask_secret_value(val))
                    i += 1
                    continue
            if tok in _CLI_SENSITIVE_FLAGS:
                result.append(tok)
                if i + 1 < n:
                    result.append(mask_secret_value(argv[i + 1]))
                    i += 2
                else:
                    i += 1
                continue
        result.append(tok)
        i += 1
    return result


def sanitize_obj(obj):
    """Recursively build a sanitized copy of dicts, lists, tuples, and byte strings without mutating input."""
    if isinstance(obj, dict):
        cleaned = {}
        for k, v in obj.items():
            # Recurse into nested containers (such as the outer "Token" dict in SSO check_login_state).
            if _is_sensitive_key(k) and not isinstance(v, (dict, list, tuple)):
                cleaned[k] = mask_secret_value(v)
            else:
                cleaned[k] = sanitize_obj(v)
        return cleaned
    if isinstance(obj, list):
        return [sanitize_obj(item) for item in obj]
    if isinstance(obj, tuple):
        return tuple(sanitize_obj(item) for item in obj)
    if isinstance(obj, six.binary_type):
        return _decode_utf8_or_placeholder(obj)
    return obj


def _to_sanitized_json(obj):
    """Sanitize a Python object and serialize it into a single-line JSON string."""
    return json.dumps(sanitize_obj(obj), ensure_ascii=False)


def sanitize_text(text):
    """Mask sensitive headers, JSON fields, and query parameters in raw HTTP/text snippets."""
    if text is None:
        return ""
    if isinstance(text, six.binary_type):
        text = _decode_utf8_or_placeholder(text)
        if text.startswith("<binary payload:"):
            return text
    elif not isinstance(text, six.string_types):
        text = str(text)

    text = _HEADER_TOKEN_RE.sub(lambda m: m.group(1) + mask_secret_value(m.group(2)), text)
    text = _AUTH_CREDENTIAL_RE.sub(lambda m: m.group(1) + mask_secret_value(m.group(2)), text)
    text = _JSON_SENSITIVE_KEY_RE.sub(
        lambda m: m.group(1) + mask_secret_value(m.group(2)) + m.group(3), text
    )
    text = _QUERY_SENSITIVE_RE.sub(lambda m: m.group(1) + mask_secret_value(m.group(2)), text)
    return text


def _sanitize_json_or_text(raw_body):
    """Prefer structured JSON parsing and sanitization, falling back to regex text sanitization."""
    if raw_body is None:
        return ""
    if isinstance(raw_body, six.binary_type):
        raw_body = _decode_utf8_or_placeholder(raw_body)
        if raw_body.startswith("<binary payload:"):
            return raw_body

    stripped = raw_body.strip()
    if stripped.startswith("{") or stripped.startswith("["):
        try:
            return _to_sanitized_json(json.loads(stripped))
        except Exception:
            pass
    return sanitize_text(raw_body)


# ==============================================================================
# 3. CLI Environment & Pre-flight Action Context Logging
# ==============================================================================

def _log_cli_env_once(args=None):
    """Log CLI version, SDK version, Python/OS info, and sanitized argv at most once per session."""
    global _env_logged
    if not is_debug_enabled():
        return
    with _state_lock:
        if _env_logged:
            return
        _env_logged = True

    try:
        import tencentcloud
        sdk_ver = getattr(tencentcloud, "__version__", "unknown")
    except Exception:
        sdk_ver = "unknown"

    if args is None:
        args = sys.argv[1:]
    triggers = []
    if _has_debug_flag(args):
        triggers.append("--debug")
    if _is_env_debug_enabled():
        triggers.append("%s=%s" % (options_define.ENV_DEBUG, os.environ.get(options_define.ENV_DEBUG, "")))

    debug_log(
        "tccli version: %s, sdk version: %s, python: %s (%s), trigger: %s"
        % (__version__, sdk_ver, platform.python_version(), platform.platform(), "+".join(triggers) or "manual")
    )
    debug_log("Command argv: %r" % (sanitize_argv(list(args)),))


def _as_dict(value):
    """Return value as-is if it is a dict, otherwise normalize to an empty dict."""
    return value if isinstance(value, dict) else {}


def _mask_sid_or_unset(sid):
    """Mask SecretId or return '<unset>' when empty."""
    return mask_secret_value(sid) if sid else "<unset>"


def _resolve_credential_summary(parsed_dict, explicit_profile, cred_path, cred, skip_sign):
    """Infer the active credential source following tccli's precedence rules (with SecretId masked)."""
    if skip_sign:
        return "none (skip_sign=True)"

    cred = _as_dict(cred)
    use_cvm_role_key = options_define.UseCVMRole.replace("-", "_")
    role_arn_key = options_define.RoleArn.replace("-", "_")
    role_session_key = options_define.RoleSessionName.replace("-", "_")

    if parsed_dict.get(use_cvm_role_key):
        return "cli_flag (--use-cvm-role)"

    cli_secret_id = parsed_dict.get(options_define.SecretId)
    cli_secret_key = parsed_dict.get(options_define.SecretKey)
    cli_role_arn = parsed_dict.get(role_arn_key)
    cli_role_session = parsed_dict.get(role_session_key)

    if cli_role_arn and cli_role_session:
        sid = (
            cli_secret_id
            or (os.environ.get(options_define.ENV_SECRET_ID) if not explicit_profile else None)
            or cred.get(options_define.SecretId)
        )
        return "cli_argument (sts-assume-role, roleArn=%s, secretId=%s)" % (cli_role_arn, _mask_sid_or_unset(sid))

    if cli_secret_id or cli_secret_key:
        return "cli_argument (secretId=%s)" % _mask_sid_or_unset(cli_secret_id)

    if not explicit_profile:
        env_sid = os.environ.get(options_define.ENV_SECRET_ID)
        env_skey = os.environ.get(options_define.ENV_SECRET_KEY)
        if env_sid and env_skey:
            return "environment (%s, secretId=%s)" % (options_define.ENV_SECRET_ID, _mask_sid_or_unset(env_sid))
        env_role_arn = os.environ.get(options_define.ENV_ROLE_ARN)
        env_role_session = os.environ.get(options_define.ENV_ROLE_SESSION_NAME)
        if env_role_arn and env_role_session:
            sid = _mask_sid_or_unset(cred.get(options_define.SecretId))
            return "environment (%s=%s, secretId=%s)" % (options_define.ENV_ROLE_ARN, env_role_arn, sid)

    if cred:
        cred_type = cred.get("type", "")
        if cred_type == "cvm-role":
            return "credential_file (type=cvm-role, path=%s)" % cred_path
        if cred.get(options_define.RoleArn) and cred.get(options_define.RoleSessionName):
            return "credential_file (type=sts-assume-role, roleArn=%s, secretId=%s, path=%s)" % (
                cred.get(options_define.RoleArn),
                _mask_sid_or_unset(cred.get(options_define.SecretId)),
                cred_path,
            )
        if cred.get(options_define.SecretId):
            return "credential_file (type=%s, secretId=%s, path=%s)" % (
                cred_type or "static",
                _mask_sid_or_unset(cred.get(options_define.SecretId)),
                cred_path,
            )

    if (os.getenv(options_define.ENV_TKE_REGION)
            and os.getenv(options_define.ENV_TKE_PROVIDER_ID)
            and os.getenv(options_define.ENV_TKE_WEB_IDENTITY_TOKEN_FILE)
            and os.getenv(options_define.ENV_TKE_ROLE_ARN)):
        return "environment (tke-oidc, roleArn=%s)" % os.getenv(options_define.ENV_TKE_ROLE_ARN)

    return "unconfigured"


def _load_json_dict(path, should_load=True):
    """Safely load a JSON dict from disk, returning an empty dict if missing, invalid, or non-dict."""
    if not should_load:
        return {}
    try:
        data = Utils.load_json_msg(path)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def log_action_context(service_name, version, action_name, parsed_globals, action_parameters, skip_sign=False):
    """Log resolved profile, credential source, region/endpoint/proxy, and sanitized action parameters."""
    if not is_debug_enabled():
        return
    try:
        parsed_dict = vars(parsed_globals) if hasattr(parsed_globals, "__dict__") else dict(parsed_globals)
        explicit_profile = bool(parsed_dict.get(options_define.Profile))
        if explicit_profile:
            profile = parsed_dict.get(options_define.Profile)
            profile_src = "--profile"
        elif os.environ.get("TCCLI_PROFILE"):
            profile = os.environ.get(options_define.ENV_PROFILE)
            profile_src = "env:TCCLI_PROFILE"
        else:
            profile = "default"
            profile_src = "default"

        configure_dir = os.path.join(os.path.expanduser("~"), ".tccli")
        is_conf_exist, conf_path = Utils.file_existed(configure_dir, profile + ".configure")
        is_cred_exist, cred_path = Utils.file_existed(configure_dir, profile + ".credential")

        conf = _load_json_dict(conf_path, is_conf_exist)
        cred = _load_json_dict(cred_path, is_cred_exist and not skip_sign)

        debug_log("Profile: %s (source=%s, config=%s, exists=%s)" % (profile, profile_src, conf_path, is_conf_exist))
        cred_summary = _resolve_credential_summary(parsed_dict, explicit_profile, cred_path, cred, skip_sign)
        debug_log("Credential source: %s" % cred_summary)

        sys_conf = _as_dict(conf.get(options_define.SysParam))
        svc_conf = _as_dict(conf.get(service_name))

        region = parsed_dict.get(options_define.Region)
        if region:
            region_info = "%s (cli)" % region
        elif not explicit_profile and os.environ.get(options_define.ENV_REGION):
            region_info = "%s (env:%s)" % (os.environ.get(options_define.ENV_REGION), options_define.ENV_REGION)
        elif sys_conf.get(options_define.Region):
            region_info = "%s (configure)" % sys_conf.get(options_define.Region)
        else:
            region_info = "None"

        resolved_ver = parsed_dict.get(options_define.ServiceVersion) or svc_conf.get(options_define.Version) or version
        endpoint = (
            parsed_dict.get(options_define.Endpoint)
            or svc_conf.get(options_define.Endpoint)
            or ("%s.intl.tencentcloudapi.com" % service_name)
        )
        https_proxy = (
            parsed_dict.get(options_define.HttpsProxy.replace("-", "_"))
            or os.environ.get("https_proxy")
            or os.environ.get("HTTPS_PROXY")
        )

        debug_log(
            "Target service=%s, version=%s, action=%s, region=%s, endpoint=%s, https_proxy=%s"
            % (service_name, resolved_ver, action_name, region_info, endpoint, https_proxy)
        )
        debug_log("Action parameters: %s" % _to_sanitized_json(action_parameters))
    except Exception as err:
        debug_log("Failed to inspect action debug context: %s" % err)


def log_exception(exc):
    """Log the full sanitized exception traceback when debug mode is enabled."""
    if not is_debug_enabled():
        return
    tb = traceback.format_exc()
    if tb and tb.strip() not in ("NoneType: None", "None"):
        debug_log("Exception traceback:\n" + sanitize_text(tb.rstrip("\n")))
    else:
        debug_log("Exception (%s): %s" % (type(exc).__name__, sanitize_text(str(exc))))


# ==============================================================================
# 4. SDK & OAuth/SSO HTTP Request Tracing
# ==============================================================================

def _patch_sdk_api_request():
    """Ensure ApiRequest instances set self.debug=True when debug mode is active."""
    global _original_api_request_init
    if _original_api_request_init is not None:
        return
    try:
        from tencentcloud.common.http.request import ApiRequest
        orig_init = ApiRequest.__init__

        def _debug_aware_init(self, *args, **kwargs):
            orig_init(self, *args, **kwargs)
            if _debug_enabled:
                self.debug = True

        _original_api_request_init = orig_init
        ApiRequest.__init__ = _debug_aware_init
    except Exception:
        pass


def _unpatch_sdk_api_request():
    """Restore the original ApiRequest.__init__ constructor."""
    global _original_api_request_init
    if _original_api_request_init is None:
        return
    try:
        from tencentcloud.common.http.request import ApiRequest
        ApiRequest.__init__ = _original_api_request_init
    except Exception:
        pass
    _original_api_request_init = None


def _strip_any_prefix(text, prefixes):
    """If text starts with any of prefixes, strip the prefix and leading spaces; otherwise return None."""
    for prefix in prefixes:
        if text.startswith(prefix):
            return text[len(prefix):].lstrip(" ")
    return None


class SDKDebugHandler(logging.Handler):
    """Intercept tencentcloud_sdk_common logs, mask secrets, format headers, and measure HTTP RTT."""

    def __init__(self):
        super(SDKDebugHandler, self).__init__(level=logging.DEBUG)
        self._local = threading.local()

    def pop_elapsed_ms(self, now=None):
        """Pop the start timestamp of the most recent SendRequest on the current thread and return RTT in ms."""
        start_ts = getattr(self._local, "req_start", None)
        if start_ts is None:
            return None
        self._local.req_start = None
        return _elapsed_ms(start_ts, now)

    def emit(self, record):
        if not is_debug_enabled():
            return
        try:
            now = time.time()
            raw_msg = self._extract_message(record)
            # Ignore redundant brief response summary logs emitted before the full HTTP payload log.
            if raw_msg.startswith("GetResponse <Response ["):
                return

            # Support both "SendRequest:" and "SendRequest " SDK log prefixes.
            req_content = _strip_any_prefix(raw_msg, ("SendRequest:", "SendRequest "))
            if req_content is not None:
                self._local.req_start = now
                debug_log(">>> SendRequest:\n" + self._format_send_request(req_content), ts=now)
                return

            resp_content = _strip_any_prefix(raw_msg, ("GetResponse:", "GetResponse "))
            if resp_content is not None:
                elapsed_ms = self.pop_elapsed_ms(now=now)
                header = "<<< GetResponse (%d ms):" % elapsed_ms if elapsed_ms is not None else "<<< GetResponse:"
                debug_log(header + "\n" + self._format_get_response(resp_content), ts=now)
                return

            debug_log(sanitize_text(raw_msg), ts=now)
        except Exception:
            pass

    @staticmethod
    def _extract_message(record):
        """Safely extract LogRecord text, handling byte string arguments across Python 2 and 3."""
        try:
            args = record.args
            if isinstance(args, tuple) and len(args) == 1 and isinstance(args[0], six.binary_type):
                return str(record.msg) % _decode_utf8_or_placeholder(args[0])
            return record.getMessage()
        except UnicodeDecodeError:
            try:
                msg = record.msg
                if isinstance(msg, six.binary_type):
                    return msg.decode("utf-8", "replace")
                return str(msg)
            except Exception:
                return "<binary log message>"

    @staticmethod
    def _format_send_request(content):
        """Format SDK RequestInternal.__str__ output: indent headers and sanitize credentials and body."""
        data_marker = "\nData: "
        data_idx = content.find(data_marker)
        if data_idx != -1:
            head_part = content[:data_idx]
            data_part = content[data_idx + len(data_marker):].rstrip("\n")
        else:
            head_part = content
            data_part = None

        header_marker = "\nHeader: "
        h_idx = head_part.find(header_marker)
        if h_idx != -1:
            meta_lines = head_part[:h_idx]
            sanitized_headers = sanitize_text(head_part[h_idx + len(header_marker):])
            indented_headers = "\n".join(
                "  " + line for line in sanitized_headers.splitlines() if line.strip()
            )
            formatted_head = "%s\nHeader:\n%s" % (meta_lines, indented_headers)
        else:
            formatted_head = sanitize_text(head_part)

        if data_part is None:
            return formatted_head
        return "%s\nData: %s" % (formatted_head, _sanitize_json_or_text(data_part))

    @staticmethod
    def _format_get_response(content):
        """Split HTTP response headers and body on the blank line and sanitize each section."""
        content = content.rstrip("\n")
        sep = "\n\n"
        sep_idx = content.find(sep)
        if sep_idx == -1:
            return sanitize_text(content)
        resp_head = sanitize_text(content[:sep_idx])
        resp_body = _sanitize_json_or_text(content[sep_idx + len(sep):])
        return "%s\n\n%s" % (resp_head, resp_body)


def post_with_debug(post_fn, url, fold_poll=False, **kwargs):
    """Wrap OAuth/SSO requests.post calls with sanitized request/response logging, timing, and poll folding."""
    global _sso_not_found_polls
    if not is_debug_enabled():
        return post_fn(url, **kwargs)

    start_ts = time.time()
    req_json = kwargs.get("json")
    if not fold_poll:
        payload_text = _to_sanitized_json(req_json) if req_json is not None else "<empty>"
        debug_log(">>> Auth HTTP POST %s\nPayload: %s" % (url, payload_text), ts=start_ts)

    try:
        response = post_fn(url, **kwargs)
    except Exception as err:
        debug_log("<<< Auth HTTP POST %s failed (%d ms): %s" % (url, _elapsed_ms(start_ts), err))
        raise

    elapsed_ms = _elapsed_ms(start_ts)
    try:
        status_code = getattr(response, "status_code", "unknown")
        resp_data = response.json()
        if fold_poll and isinstance(resp_data, dict) and resp_data.get("Status") == "NotFound":
            with _state_lock:
                _sso_not_found_polls += 1
                count = _sso_not_found_polls
            if count == 1:
                debug_log(
                    "SSO check_login_state (%s): Status=NotFound (%d ms, polling until browser login finishes...)"
                    % (url, elapsed_ms)
                )
            return response

        if fold_poll:
            with _state_lock:
                suppressed = _sso_not_found_polls
                _sso_not_found_polls = 0
            extra = " (after %d NotFound polls)" % suppressed if suppressed > 0 else ""
        else:
            extra = ""

        debug_log(
            "<<< Auth HTTP Response %s [status=%s, %d ms]%s:\n%s"
            % (url, status_code, elapsed_ms, extra, _to_sanitized_json(resp_data))
        )
    except Exception:
        raw_content = getattr(response, "content", "")
        debug_log("<<< Auth HTTP Response %s [%d ms]:\n%s" % (url, elapsed_ms, sanitize_text(raw_content)))

    return response
