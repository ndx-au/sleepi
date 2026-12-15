use std::process::ExitCode;

fn main() -> ExitCode {
    eprintln!(
        "sleepi native runtime scaffolding ({}); Python remains the active runtime during M9.",
        sleepi::CRATE_VERSION
    );
    ExitCode::from(1)
}
