//! HTML wake page, `return_to` sanitization, and `seconds` parsing
//! matching `src/sleepi/wake_page.py` at `2bf28fc`.

use crate::lifecycle::LifecycleState;

/// Sanitize `return_to` path: must start with `/`, no `\` or `#`, printable
/// ASCII `33..=126`, otherwise `"/"`.
pub fn sanitize_return_path(raw: Option<&str>) -> String {
    let Some(s) = raw else {
        return "/".to_string();
    };
    if !s.starts_with('/') {
        return "/".to_string();
    }
    if s.bytes()
        .any(|b| !(33..=126).contains(&b) || b == b'\\' || b == b'#')
    {
        return "/".to_string();
    }
    s.to_string()
}

/// Format `Location` header for `303 See Other` wake redirect (`/.` prefixed if
/// target starts with `//`).
pub fn redirect_location(return_to: &str) -> String {
    if return_to.starts_with("//") {
        format!("/.{return_to}")
    } else {
        return_to.to_string()
    }
}

/// Parse `seconds` form field: ASCII decimal nonnegative integer.
pub fn parse_wake_seconds(raw: Option<&str>, default_seconds: u64) -> Result<u64, String> {
    match raw {
        None | Some("") => Ok(default_seconds),
        Some(s) => {
            if !s.bytes().all(|b| b.is_ascii_digit()) {
                return Err("Wake duration must be a nonnegative whole number of seconds.".into());
            }
            s.parse::<u64>()
                .map_err(|_| "Wake duration is out of range.".into())
        }
    }
}

pub fn html_escape(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for ch in s.chars() {
        match ch {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            '"' => out.push_str("&quot;"),
            '\'' => out.push_str("&#39;"),
            _ => out.push(ch),
        }
    }
    out
}

/// Render the HTML wake page for non-ready states (`503`) or validation errors (`400`).
pub fn render_wake_page(
    service_id: &str,
    state: LifecycleState,
    can_wake: bool,
    min_awake_seconds: u64,
    return_to: &str,
    error_message: Option<&str>,
) -> String {
    let escaped_id = html_escape(service_id);
    let escaped_return = html_escape(return_to);
    let refresh = if matches!(
        state,
        LifecycleState::Checking | LifecycleState::Starting | LifecycleState::Stopping
    ) {
        "<meta http-equiv=\"refresh\" content=\"1\">"
    } else {
        ""
    };
    let alert = match error_message {
        Some(msg) => format!("<p role=\"alert\">{}</p>", html_escape(msg)),
        None => String::new(),
    };
    let form = if can_wake {
        format!(
            "<form method=\"post\" action=\"/.sleepi/wake\">\
             <input type=\"hidden\" name=\"return_to\" value=\"{escaped_return}\">\
             <label for=\"seconds\">Stay awake (seconds)</label>\
             <input id=\"seconds\" name=\"seconds\" type=\"text\" value=\"{min_awake_seconds}\">\
             <button type=\"submit\">Wake {escaped_id}</button>\
             </form>"
        )
    } else {
        String::new()
    };

    let state_str = state.as_str();
    format!(
        "<!doctype html>\n\
         <html lang=\"en\">\n\
         <head><meta charset=\"utf-8\">{refresh}<title>{escaped_id} — {state_str}</title></head>\n\
         <body>\n\
         <h1>{escaped_id}</h1>\n\
         <p>State: {state_str}</p>\n\
         {alert}\n\
         {form}\n\
         </body>\n\
         </html>\n"
    )
}
