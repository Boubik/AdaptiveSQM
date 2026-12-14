#!/bin/sh
# Build complete source archives with stable asset names from a clean committed checkout.
# Run on a build machine with Git, Python, Node.js, tar, unzip and sha256sum.
set -eu
cd "$(dirname "$0")/.."
[ "$#" -eq 1 ] || { echo 'Usage: sh scripts/package_release.sh /absolute/output/directory' >&2; exit 2; }
out=$1
case "$out" in /*) ;; *) echo 'Use an absolute output directory' >&2; exit 2 ;; esac
version=$(cat RELEASE_VERSION)
printf '%s\n' "$version" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+(-rc[1-9][0-9]*)?$'
[ "$(python3 adaptive_sqm.py --version)" = "AdaptiveSQM $version" ] || {
    echo 'Release marker and controller version differ' >&2; exit 1;
}
git diff --quiet HEAD -- || { echo 'Tracked files must be committed' >&2; exit 1; }
commit=$(git rev-parse HEAD)
base="AdaptiveSQM"
mkdir -p "$out"
git archive --format=tar.gz --prefix="$base/" -o "$out/$base.tar.gz" "$commit"
git archive --format=zip --prefix="$base/" -o "$out/$base.zip" "$commit"
(
    cd "$out"
    sha256sum "$base.tar.gz" "$base.zip" > SHA256SUMS
    sha256sum -c SHA256SUMS
)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/tar" "$tmp/zip"
tar -xzf "$out/$base.tar.gz" -C "$tmp/tar"
unzip -q "$out/$base.zip" -d "$tmp/zip"
diff -r "$tmp/tar/$base" "$tmp/zip/$base"
(
    cd "$tmp/tar/$base"
    for f in install.sh install_guard.py upgrade.py release_check.py scripts/native_smoke.py scripts/identity_preflight.py contrib/experimental/service_identity.py contrib/experimental/identity_system.py contrib/experimental/native_backend.py contrib/experimental/worker_runtime.py contrib/experimental/gain_guard.py contrib/experimental/trusted_measurements.py contrib/experimental/regulation_cycle.py scripts/virtual_regulation_fixture.py scripts/native_regulation_cycle.py scripts/native_trusted_measurements.py contrib/experimental/session_lifecycle.py scripts/native_session_lifecycle.py scripts/native_worker_rotation.py contrib/experimental/launch_identity.py contrib/experimental/supervised_runtime.py contrib/experimental/supervised_entry.py contrib/experimental/isolated_telemetry.py contrib/experimental/binding_migration.py contrib/experimental/identity_ownership_audit.py scripts/native_migration_preflight.py contrib/experimental/migration_coordinator.py scripts/native_rc5_acceptance.py scripts/native_recovery_review.py scripts/native_trial_report.py deploy_ui.py sqm_controller.py adaptive_sqm.py supervise.py overview.py management.py diagnostics.py stage_shaper.php activate_shaper.php contrib/freebsd/adaptive_sqm contrib/freebsd/newsyslog.conf LICENSE README.md; do
        test -f "$f"
    done
    python3 -m py_compile sqm_controller.py adaptive_sqm.py supervise.py overview.py deploy_ui.py management.py diagnostics.py upgrade.py release_check.py scripts/native_smoke.py scripts/identity_preflight.py contrib/experimental/service_identity.py contrib/experimental/identity_system.py contrib/experimental/native_backend.py contrib/experimental/worker_runtime.py contrib/experimental/gain_guard.py contrib/experimental/trusted_measurements.py contrib/experimental/regulation_cycle.py scripts/virtual_regulation_fixture.py scripts/native_regulation_cycle.py scripts/native_trusted_measurements.py contrib/experimental/session_lifecycle.py scripts/native_session_lifecycle.py scripts/native_worker_rotation.py contrib/experimental/launch_identity.py contrib/experimental/supervised_runtime.py contrib/experimental/supervised_entry.py contrib/experimental/isolated_telemetry.py contrib/experimental/binding_migration.py contrib/experimental/identity_ownership_audit.py scripts/native_migration_preflight.py contrib/experimental/migration_coordinator.py scripts/native_rc5_acceptance.py scripts/native_recovery_review.py scripts/native_trial_report.py
    python3 -m unittest discover -s tests -v
    node tests/test_dashboard.js
    php tests/test_management_api.php
    sh -n install.sh
    sh -n contrib/freebsd/adaptive_sqm
    php -l stage_shaper.php && php -l activate_shaper.php && php -l contrib/opnsense/mvc/app/controllers/OPNsense/AdaptiveSQM/IndexController.php && php -l contrib/opnsense/mvc/app/controllers/OPNsense/AdaptiveSQM/Api/OverviewController.php && php -l contrib/opnsense/mvc/app/controllers/OPNsense/AdaptiveSQM/Api/ManagementController.php && php -l contrib/opnsense/mvc/app/controllers/OPNsense/AdaptiveSQM/Api/DiagnosticsController.php
)
# Extract only the matching release section; require release notes.
awk -v version="$version" '
    /^## / {
        if (found) exit
        if ($2 == version) { found=1; next }
    }
    found { print }
    END { if (!found) exit 1 }
' CHANGELOG.md > "$out/release-notes.md"
{
    printf '\nSource commit: `%s`.\n\n' "$commit"
    printf '%s\n' 'Download either complete archive and verify its SHA-256 against SHA256SUMS. Extract it and review README.md; Fresh sh install.sh installs observe-only when setup is ready. Use explicit --active only after reviewing safety requirements. Existing normal upgrades preserve the configured mode.'
    printf '\n%s\n' 'Offline tests do not certify appliance safety. Use an independent console for active testing and review the documented limitations and ROADMAP.md.'
} >> "$out/release-notes.md"
printf 'Built and tested %s at %s\n' "$base-$version" "$commit"
