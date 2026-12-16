use std::process::ExitCode;

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match args.as_slice() {
        [flag] if flag == "--help" || flag == "-h" => {
            println!(
                "Sleepi — serve and wake occasionally used HTTP services\n\n\
                 Usage: sleepi [--config PATH] [--state-dir PATH]\n\
                 sleepi [--config PATH] --check\n\
                 sleepi --validate-config PATH\n\
                 sleepi [--config PATH] <status|summary|wake|cancel|tui|dashboard>\n\
                 sleepi init [--guide]\n\n\
                 Documentation: {}",
                sleepi::init::WIKI_URL
            );
            ExitCode::SUCCESS
        }
        [flag] if flag == "--version" || flag == "-V" => {
            println!("sleepi {}", env!("CARGO_PKG_VERSION"));
            ExitCode::SUCCESS
        }
        [flag, path] if flag == "--validate-config" => {
            match sleepi::config::load_config(std::path::Path::new(path)) {
                Ok(_) => ExitCode::SUCCESS,
                Err(error) => {
                    eprintln!("sleepi: {error}");
                    ExitCode::FAILURE
                }
            }
        }
        _ => sleepi::cli::run_cli(&args),
    }
}
