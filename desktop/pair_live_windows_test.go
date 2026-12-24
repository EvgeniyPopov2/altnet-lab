//go:build windows

package main

import (
	"os"
	"path/filepath"
	"testing"
)

// End-to-end runner for an isolated QA directory. Unlike the installed
// executable, the Go test harness has only two virtual sound devices.
func TestDesktopAirLive(t *testing.T) {
	if os.Getenv("ALTNET_TEST_VIRTUAL_AUDIO") != "1" {
		t.Skip("needs a disposable test directory and Ubuntu peer")
	}
	testDir := t.TempDir()
	if err := os.Mkdir(filepath.Join(testDir, "data"), 0700); err != nil {
		t.Fatal(err)
	}
	dest := filepath.Join(testDir, "Browser")
	if err := os.Mkdir(dest, 0700); err != nil {
		t.Fatal(err)
	}
	src, err := os.Executable()
	if err != nil {
		t.Fatal(err)
	}
	if err = os.Link(src, filepath.Join(dest, "AltNetDevices.exe")); err != nil {
		t.Fatal(err)
	}
	if err = desktopAir(location{testDir, testDir}, os.Stdin, os.Stdout); err != nil {
		t.Fatal(err)
	}
}
