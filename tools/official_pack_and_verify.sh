#!/usr/bin/env bash
set -euo pipefail

if [ -z "${MAGIC_RUNNER_DIR:-}" ]; then
  echo "ERROR: MAGIC_RUNNER_DIR must point to a magicRunner checkout (e.g. commit b8f048db)" >&2
  exit 2
fi

CL_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUNNER_TEST_DST="$MAGIC_RUNNER_DIR/internal/modules/kernel/panel/pkg/modelpackage/zz_clearledger_pack_verify_test.go"
RUNNER_BIZ_TEST_DST="$MAGIC_RUNNER_DIR/internal/modules/kernel/panel/biz/zz_clearledger_biz_verify_test.go"

cleanup() {
  rm -f "$RUNNER_TEST_DST" "$RUNNER_BIZ_TEST_DST"
}
trap cleanup EXIT

python3 -B "$CL_ROOT/tools/generate_model.py" --definition-only
cp "$CL_ROOT/tools/magicrunner_pack_verify_test.go.txt" "$RUNNER_TEST_DST"
cp "$CL_ROOT/tools/magicrunner_biz_verify_test.go.txt" "$RUNNER_BIZ_TEST_DST"

(
  cd "$MAGIC_RUNNER_DIR"
  CLEARLEDGER_ROOT="$CL_ROOT" go test -mod=vendor -count=1 -v \
    -run TestClearLedgerOfficialBuildAndVerify \
    ./internal/modules/kernel/panel/pkg/modelpackage
  CLEARLEDGER_ROOT="$CL_ROOT" go test -mod=vendor -count=1 -v \
    -run TestClearLedgerPanelBizImportCapabilities \
    ./internal/modules/kernel/panel/biz
)
