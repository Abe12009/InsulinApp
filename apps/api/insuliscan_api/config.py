"""Configuration: load `.env`, read the vision credentials, and never print the key.

## Why this module exists

Nothing previously loaded a `.env` file - every variable had to be exported by hand - and the key was
read under a vendor-neutral name. Both change here: NVIDIA NIM is the vendor, so `NVIDIA_API_KEY` is
the canonical name, and the server reads `apps/api/.env` at import so a developer does not have to
re-export four variables in every shell.

## The one rule

**The key value is never logged, never returned, and never included in a repr.** Everything that wants
to report on configuration gets a *redacted* description: whether a key is present, how long it is, and
its last four characters, which is enough to tell two keys apart without disclosing either. There is a
test asserting the key does not appear in startup output.

A placeholder is treated as **absent and wrong**, not as a key, because the failure mode that matters
is a developer who copied `.env.example`, forgot to paste the real value, and then cannot work out why
every estimate comes back unavailable. That deserves a sentence that says so, not a silent fallback.

## Deliberately not python-dotenv

The parser below is about twenty lines and handles what a `.env` actually contains: comments, blank
lines, `KEY=value`, optional surrounding quotes, and `export ` prefixes. A dependency for that would be
a dependency in the path of a credential, which is the last place to add one for convenience.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger("insuliscan.config")

#: NVIDIA NIM. The vendor-neutral `INSULISCAN_VISION_API_KEY` is still read as a fallback so an
#: existing shell export keeps working, but the NVIDIA name wins when both are set.
KEY_ENV = "NVIDIA_API_KEY"
LEGACY_KEY_ENV = "INSULISCAN_VISION_API_KEY"
ENDPOINT_ENV = "INSULISCAN_VISION_ENDPOINT"
MODEL_ENV = "INSULISCAN_VISION_MODEL"
DEMO_ACK_ENV = "VISION_DEMO_ACK"
DEMO_ACK_VALUE = "own-photos-only"

#: Which request shape the adapter builds. NIM vision models use one of two, and which one is a
#: property of the MODEL, not of NVIDIA, so it has to be switchable without a code change:
#:
#: - "content_parts" - OpenAI content parts, an image_url part carrying a data: URI. The common shape.
#: - "img_tag"       - the image embedded in the text content as <img src="data:image/jpeg;base64,..."/>
#:
#: FLAGGED: the default is the common shape, not a verified one. Check it against the model page. If the
#: first call returns a 400 about the message format, change this variable rather than the code.
REQUEST_STYLE_ENV = "INSULISCAN_VISION_REQUEST_STYLE"
DEFAULT_REQUEST_STYLE = "content_parts"
REQUEST_STYLES = ("content_parts", "img_tag")

#: Inline base64 ceiling. NVIDIA endpoints have historically refused inline images above roughly this,
#: requiring an upload to an assets API first - which is NOT implemented. Checked locally so an
#: oversized photo gets a sentence naming its size rather than an opaque vendor error that reads like
#: our bug. PLACEHOLDER: verify against the model page.
MAX_INLINE_BYTES_ENV = "INSULISCAN_VISION_MAX_INLINE_BYTES"
DEFAULT_MAX_INLINE_BYTES = 180_000

#: Logged beside every estimate. A change of prompt is a change of system: two runs with different
#: prompts are not comparable, and an evaluation that cannot tell them apart is uninterpretable.
PROMPT_VERSION = "carb-json-v1"

#: Opt-in, OFF by default: log the model's raw response body. Diagnostic only, for a first integration
#: call on your own photograph. A model that echoed part of the image or the prompt would otherwise put
#: it in a log, which is why this is not the default.
LOG_RAW_ENV = "INSULISCAN_VISION_LOG_RAW"

#: Values that mean "nobody has pasted a real key here yet". Compared case-insensitively. A key
#: matching one of these is reported as a placeholder rather than silently treated as valid.
PLACEHOLDERS = frozenset(
    {
        "",
        "your-key-here",
        "your_api_key_here",
        "replace_me",
        "replace-me",
        "changeme",
        "change-me",
        "todo",
        "nvapi-xxxxxxxx",
        "sk-xxxxxxxx",
        "xxx",
        "none",
        "null",
        "unset",
        "placeholder",
    }
)

#: Shortest plausible real key. Below this, a value is almost certainly a stub someone typed.
MIN_KEY_LENGTH = 20

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


def load_env_file(path: Path | None = None, *, override: bool = False) -> list[str]:
    """Load `KEY=value` lines into `os.environ`. Returns the NAMES loaded, never the values.

    Existing environment variables win by default: an explicit `export` in the shell, or a value
    injected by CI, should not be silently replaced by a file on disk.

    `ENV_FILE` is resolved HERE rather than as a default argument value, which would bind it at import
    time and make it impossible to point this at another file - including from a test.
    """
    path = ENV_FILE if path is None else path
    if not path.is_file():
        return []

    loaded: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line == "" or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        if "=" not in line:
            continue
        name, _, value = line.partition("=")
        name = name.strip()
        value = value.strip()
        # Strip one layer of matching quotes, which is how a value with spaces is written.
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        if name == "":
            continue
        if not override and name in os.environ:
            continue
        os.environ[name] = value
        loaded.append(name)
    return loaded


def redact(value: str | None) -> str:
    """A description of a secret that is safe to log, print, and paste into a bug report."""
    if value is None or value == "":
        return "absent"
    if is_placeholder(value):
        return f"PLACEHOLDER ({len(value)} chars)"
    return f"set ({len(value)} chars, ends ...{value[-4:]})"


def is_placeholder(value: str) -> bool:
    return value.strip().lower() in PLACEHOLDERS or len(value.strip()) < MIN_KEY_LENGTH


@dataclass(frozen=True)
class VisionConfig:
    """What the server found. Deliberately holds no key - only whether there is a usable one.

    The key itself stays in `os.environ` and is read at the moment of use by the client, so it never
    sits in an object that something might log, serialise or include in a traceback.
    """

    key_present: bool
    key_is_placeholder: bool
    key_redacted: str
    key_source: str
    endpoint_present: bool
    model: str
    demo_ack_given: bool

    @property
    def usable(self) -> bool:
        """Everything needed to actually attempt an estimate.

        The endpoint is part of it: a real key and a given acknowledgement with no endpoint to call
        cannot estimate anything, and reporting that state as ENABLED would be a lie that costs
        someone an afternoon.
        """
        return (
            self.key_present
            and not self.key_is_placeholder
            and self.demo_ack_given
            and self.endpoint_present
        )

    @property
    def problems(self) -> list[str]:
        """Human-readable reasons the vision path will not run. Empty when it will."""
        out: list[str] = []
        if not self.key_present:
            out.append(
                f"{KEY_ENV} is not set. Put it in apps/api/.env or export it. "
                "The key is read only by the server process and is never sent to the app."
            )
        elif self.key_is_placeholder:
            out.append(
                f"{KEY_ENV} is still a placeholder ({self.key_redacted}). Paste the real NVIDIA NIM "
                f"key into apps/api/.env. Nothing will be estimated until you do - every photo will "
                "fall back to manual entry, which is correct but silent, which is why this says so "
                "loudly at startup instead."
            )
        if not self.demo_ack_given:
            out.append(
                f"{DEMO_ACK_ENV} is not {DEMO_ACK_VALUE!r}. The endpoint refuses to send a photograph "
                "to a third party without it - see docs/data-protection.md items 16-18."
            )
        if not self.endpoint_present:
            out.append(
                f"{ENDPOINT_ENV} is not set, so there is no vision service to call. "
                "Estimates will fall back to manual entry."
            )
        return out


def request_style() -> str:
    """The configured style, or the default. An unrecognised value falls back loudly rather than
    silently building a request nothing will accept."""
    style = os.environ.get(REQUEST_STYLE_ENV, DEFAULT_REQUEST_STYLE).strip()
    if style not in REQUEST_STYLES:
        logger.warning(
            "%s=%r is not one of %s; using %r",
            REQUEST_STYLE_ENV, style, REQUEST_STYLES, DEFAULT_REQUEST_STYLE,
        )
        return DEFAULT_REQUEST_STYLE
    return style


def max_inline_bytes() -> int:
    raw = os.environ.get(MAX_INLINE_BYTES_ENV, "")
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_MAX_INLINE_BYTES
    return value if value > 0 else DEFAULT_MAX_INLINE_BYTES


def log_raw_responses() -> bool:
    return os.environ.get(LOG_RAW_ENV, "").strip().lower() in {"1", "true", "yes"}


def read_vision_config() -> VisionConfig:
    """Read the current environment. Does not load `.env` - call `load_env_file` first."""
    nvidia = os.environ.get(KEY_ENV)
    legacy = os.environ.get(LEGACY_KEY_ENV)
    key = nvidia if nvidia else legacy
    source = KEY_ENV if nvidia else (LEGACY_KEY_ENV if legacy else "none")

    return VisionConfig(
        key_present=bool(key),
        key_is_placeholder=bool(key) and is_placeholder(key),
        key_redacted=redact(key),
        key_source=source,
        endpoint_present=bool(os.environ.get(ENDPOINT_ENV)),
        model=os.environ.get(MODEL_ENV, "unset"),
        demo_ack_given=os.environ.get(DEMO_ACK_ENV) == DEMO_ACK_VALUE,
    )


def configure() -> tuple[VisionConfig, list[str]]:
    """Load `.env` and THEN read the environment, in that order, as one call.

    Exists because the two-step version has a footgun: `read_vision_config()` before
    `load_env_file()` silently reports everything as absent, and Python evaluates arguments left to
    right, so `log(read_vision_config(), load_env_file())` reads an empty environment. That mistake was
    made once while building this. One function, one correct order, no way to hold it wrong.
    """
    loaded = load_env_file()
    return read_vision_config(), loaded


def log_startup_configuration(config: VisionConfig, loaded_names: list[str]) -> None:
    """Report what was found, in terms that cannot disclose the key.

    Note what is logged about `.env`: the variable NAMES it set, never their values. A log line is the
    most commonly over-shared artefact a server produces.
    """
    if loaded_names:
        logger.info("loaded %s variable(s) from apps/api/.env: %s", len(loaded_names), sorted(loaded_names))
    else:
        logger.info("no apps/api/.env found; using the ambient environment only")

    logger.info(
        "vision configuration: key %s (from %s), endpoint %s, model %s, demo acknowledgement %s",
        config.key_redacted,
        config.key_source,
        "set" if config.endpoint_present else "absent",
        config.model,
        "given" if config.demo_ack_given else "MISSING",
    )

    if config.usable:
        logger.info("vision estimation is ENABLED. Your own test meals only.")
        return

    for problem in config.problems:
        logger.warning("vision estimation is DISABLED: %s", problem)
