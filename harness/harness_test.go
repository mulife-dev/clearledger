package harness_test

import (
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

// TestClearLedgerBlocksDeterministicSuite stages the EXACT unmodified production
// Go function blocks from definition/application/blocks/*/*.go into an isolated
// temp module matching github.com/muidea/magicBase and runs go test -race offline.
func TestClearLedgerBlocksDeterministicSuite(t *testing.T) {
	cwd, err := os.Getwd()
	if err != nil {
		t.Fatal(err)
	}
	root := filepath.Dir(cwd)
	tmp := t.TempDir()

	write := func(rel string, data []byte) {
		p := filepath.Join(tmp, rel)
		if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(p, data, 0o644); err != nil {
			t.Fatal(err)
		}
	}
	copyFile := func(src, dstRel string) {
		data, err := os.ReadFile(src)
		if err != nil {
			t.Fatal(err)
		}
		write(dstRel, data)
	}

	write("go.mod", []byte("module github.com/muidea/magicBase\n\ngo 1.24\n"))
	copyFile(filepath.Join(root, "harness", "engine", "engine.go"), "internal/harness/engine/engine.go")
	copyFile(filepath.Join(root, "harness", "magicbase_helper", "helper.go"), "internal/modules/blocks/interpreter/pkg/helper/helper.go")
	copyFile(filepath.Join(root, "harness", "suites", "clearledger_test.go"), "suites/clearledger_test.go")

	// Copy every unmodified production Go block file.
	blkRoot := filepath.Join(root, "definition", "application", "blocks")
	entries, err := os.ReadDir(blkRoot)
	if err != nil {
		t.Fatal(err)
	}
	blockCount := 0
	for _, e := range entries {
		if !e.IsDir() {
			continue
		}
		pkgDir := strings.ReplaceAll(e.Name(), "-", "_")
		files, err := os.ReadDir(filepath.Join(blkRoot, e.Name()))
		if err != nil {
			t.Fatal(err)
		}
		copiedGo := false
		for _, f := range files {
			if strings.HasSuffix(f.Name(), ".go") {
				copyFile(filepath.Join(blkRoot, e.Name(), f.Name()), filepath.Join("blocks", pkgDir, f.Name()))
				copiedGo = true
			}
		}
		if copiedGo {
			blockCount++
		}
	}
	if blockCount != 11 {
		t.Fatalf("expected 11 Go blocks, staged %d", blockCount)
	}

	cmd := exec.Command("go", "test", "-race", "-tags", "staged", "-v", "./suites/...")
	cmd.Dir = tmp
	cmd.Env = append(os.Environ(), "CLEARLEDGER_ROOT="+root, "GOPROXY=off")
	out, err := cmd.CombinedOutput()
	t.Log(string(out))
	if err != nil {
		t.Fatalf("staged deterministic suite failed: %v", err)
	}
}
