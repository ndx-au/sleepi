//! Native Rust replacement for Sleepi (contract frozen at 2bf28fc).

pub mod activity;
pub mod admission;
pub mod boot;
pub mod commands;
pub mod config;
pub mod lifecycle;
pub mod local_status;
pub mod policy;
pub mod recovery;
pub mod state;
pub mod traits;

/// Frozen Python behavioral reference commit for parity verification.
pub const FROZEN_PYTHON_REFERENCE: &str = "2bf28fc48f71b5cfa0965cb054026de6e953d613";

/// Crate version matching the Sleepi package metadata.
pub const CRATE_VERSION: &str = env!("CARGO_PKG_VERSION");

#[cfg(test)]
mod tests {
    use super::{CRATE_VERSION, FROZEN_PYTHON_REFERENCE};

    #[test]
    fn crate_metadata_matches_frozen_reference() {
        assert_eq!(CRATE_VERSION, "0.1.0");
        assert_eq!(
            FROZEN_PYTHON_REFERENCE,
            "2bf28fc48f71b5cfa0965cb054026de6e953d613"
        );
    }
}
