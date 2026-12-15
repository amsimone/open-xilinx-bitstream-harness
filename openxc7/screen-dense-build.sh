#!/usr/bin/env bash
# Exit nonzero if an open build drives a bottom-row (Y0) BYP_ALT0 mux from BYP_BOUNCE_N3_3.
# Vivado sets two bits for that choice that Project X-Ray does not predict (minors 23 and 25,
# word 0, bit 7; seen at INT_L_X8Y0 and INT_R_X11Y0), so the replay cannot explain it.
# Rebuild such probes with another nextpnr seed before replaying them.
# Usage: screen-dense-build.sh <open-build-directory>
build="$1"
test -s "$build/design.fasm" || { echo "missing $build/design.fasm" >&2; exit 2; }
! grep -qE '^INT_[LR]_X[0-9]+Y0\.BYP_ALT0\.BYP_BOUNCE_N3_3( |$)' "$build/design.fasm"
