"""Render the wake form and progress at the original application URL."""

from html import escape

from aiohttp import web

from .lifecycle import ServiceLifecycle

WAKE_PATH = "/.sleepi/wake"


def return_path(value: object) -> str:
    if (
        isinstance(value, str)
        and value.startswith("/")
        and not any(character in value for character in "\\#")
        and all(32 < ord(character) < 127 for character in value)
    ):
        return value
    return "/"


def wake_page(
    lifecycle: ServiceLifecycle, target: str, *, validation_error: str | None = None
) -> web.Response:
    state = lifecycle.state
    title = {
        "checking": "Checking service readiness",
        "asleep": "Service is asleep",
        "starting": "Service is starting",
        "stopping": "Service is stopping",
        "failed": "Service failed to start",
        "unavailable": "Service is unavailable",
        "ready": "Service is ready",
    }[state]
    headers = {"Cache-Control": "no-store"}
    head = ""
    content = ""
    if state in ("checking", "starting", "stopping"):
        if lifecycle.waiting_capacity:
            content = "<p>Waiting for startup capacity.</p>"
        headers["Retry-After"] = "1"
        head = '<meta http-equiv="refresh" content="1">'
    else:
        error = (
            lifecycle.lifecycle_error or lifecycle.startup_error or lifecycle.stop_error
        )
        if error:
            content = f"<p>{escape(error)}</p>"
    if lifecycle.can_wake:
        if validation_error:
            content += f'<p role="alert">{escape(validation_error)}</p>'
        label = "Retry wake" if state == "failed" else "Wake service"
        content += f"""<form method="post" action="{WAKE_PATH}">
<input type="hidden" name="return_to" value="{escape(target)}">
<label>Keep awake for at least
<input type="text" name="seconds" value="{lifecycle.config.min_awake_seconds}" inputmode="numeric" pattern="[0-9]+" required>
seconds</label>
<button type="submit">{label}</button>
</form>"""

    return web.Response(
        status=400 if validation_error else 503,
        headers=headers,
        content_type="text/html",
        text=f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} · Sleepi</title>{head}</head>
<body><main data-state="{state}"><h1>{title}</h1>{content}</main></body></html>
""",
    )
