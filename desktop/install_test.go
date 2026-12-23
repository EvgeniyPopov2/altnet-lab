package main

import (
	"archive/tar"
	"bytes"
	"compress/gzip"
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
)

func must(t *testing.T, err error) {
	t.Helper()
	if err != nil {
		t.Fatal(err)
	}
}
func hash(b []byte) string { return fmt.Sprintf("%x", sha256.Sum256(b)) }
func keyset(t *testing.T) []ed25519.PrivateKey {
	saved := roots
	t.Cleanup(func() { roots = saved })
	var list []string
	var keys []ed25519.PrivateKey
	for i := 0; i < 2; i++ {
		pub, key, e := ed25519.GenerateKey(nil)
		must(t, e)
		keys = append(keys, key)
		list = append(list, hex.EncodeToString(pub))
	}
	roots = strings.Join(list, ",")
	return keys
}
func fixture(t *testing.T, keys []ed25519.PrivateKey, build int64, name, text string) string {
	tmp := t.TempDir()
	var buf bytes.Buffer
	gzipOut := gzip.NewWriter(&buf)
	tarOut := tar.NewWriter(gzipOut)
	must(t, tarOut.WriteHeader(&tar.Header{Name: "altnet-browser/Browser/TorBrowser/Data/Browser/Caches/", Typeflag: tar.TypeDir, Mode: 0755}))
	data := []byte(text)
	must(t, tarOut.WriteHeader(&tar.Header{Name: "altnet-browser/" + name, Size: int64(len(data)), Mode: 0644}))
	_, e := tarOut.Write(data)
	must(t, e)
	must(t, tarOut.Close())
	must(t, gzipOut.Close())
	stub := []byte("example")
	r := Release{"AltNet-desktop-" + runtime.GOOS + "-" + runtime.GOARCH, build, int64(len(stub)), hash(stub), int64(buf.Len()), hash(buf.Bytes()), map[string]File{name: {int64(len(data)), hash(data), false}}, ""}
	body, e := json.Marshal(r)
	must(t, e)
	env := Envelope{Record: body}
	for _, key := range keys {
		env.Signatures = append(env.Signatures, hex.EncodeToString(ed25519.Sign(key, body)))
	}
	raw, e := json.Marshal(env)
	must(t, e)
	file := append(append(stub, buf.Bytes()...), raw...)
	file = binary.LittleEndian.AppendUint32(file, uint32(len(raw)))
	out := filepath.Join(tmp, "setup")
	must(t, os.WriteFile(out, append(file, "ALTSET01"...), 0600))
	return out
}
func testLayout(t *testing.T) location {
	dir, e := filepath.EvalSymlinks(t.TempDir())
	must(t, e)
	return location{filepath.Join(dir, "managed"), filepath.Join(dir, "installed")}
}
func noop(location, Release) error { return nil }

func TestDelivery(t *testing.T) {
	keys := keyset(t)
	l := testLayout(t)
	user := filepath.Join(filepath.Dir(l.app), "profile")
	must(t, os.WriteFile(user, []byte("private"), 0600))
	first := fixture(t, keys, 1, "Browser/file", "one")
	second := fixture(t, keys, 2, "Browser/file", "two")
	must(t, l.install(first, noop))
	must(t, directory(filepath.Join(l.app, "Browser/TorBrowser/Data/Browser/Caches")))
	fail := errors.New("network failed")
	if err := l.install(second, func(location, Release) error { return fail }); !errors.Is(err, fail) {
		t.Fatal(err)
	}
	prior, e := l.check()
	must(t, e)
	if prior.Build != 1 {
		t.Fatal("failed activation committed")
	}
	must(t, l.install(second, noop))
	for _, p := range []string{first, fixture(t, keys, 2, "Browser/file", "different")} {
		if l.install(p, noop) == nil {
			t.Fatal("downgrade or fork accepted")
		}
	}
	must(t, os.WriteFile(filepath.Join(l.app, "Browser/file"), []byte("damaged"), 0600))
	if _, e = l.check(); e == nil {
		t.Fatal("corruption accepted")
	}
	must(t, l.install(second, noop))
	after, e := l.check()
	must(t, e)
	if after.Build != 2 {
		t.Fatal("repair failed")
	}
	b, e := os.ReadFile(user)
	must(t, e)
	if string(b) != "private" {
		t.Fatal("profile changed")
	}
}

func TestRecoveryOnInterruption(t *testing.T) {
	keys := keyset(t)
	l := testLayout(t)
	must(t, l.install(fixture(t, keys, 1, "Browser/file", "one"), noop))
	dir, e := os.MkdirTemp(l.base, "stage-")
	must(t, e)
	must(t, store(filepath.Join(l.base, "pending"), []byte(filepath.Base(dir))))
	must(t, os.Rename(l.app, filepath.Join(dir, "old")))
	must(t, os.Mkdir(l.app, 0755))
	must(t, l.recover())
	_, e = l.check()
	must(t, e)
}

func TestReject(t *testing.T) {
	keys := keyset(t)
	l := testLayout(t)
	for _, n := range []string{"../profile", "/root", "Browser/../user", "Browser:ads", "a\\b", receipt, marker, launcher} {
		if l.install(fixture(t, keys, 1, n, "x"), noop) == nil {
			t.Fatal(n)
		}
	}
	if l.install(fixture(t, []ed25519.PrivateKey{keys[0], keys[0]}, 1, "ok", "x"), noop) == nil {
		t.Fatal("duplicated key")
	}
	p := fixture(t, keys, 1, "ok", "x")
	b, e := os.ReadFile(p)
	must(t, e)
	for _, off := range []int{0, 8, len(b) - 33, len(b) - 3} {
		b[off] ^= 1
		must(t, os.WriteFile(p, b, 0600))
		if l.install(p, noop) == nil {
			t.Fatal("modified file", off)
		}
		b[off] ^= 1
	}
	if present(l.app) {
		t.Fatal("untrusted file extracted")
	}
}
func TestExclusive(t *testing.T) {
	l := testLayout(t)
	must(t, os.MkdirAll(l.base, 0755))
	unlock, e := lock(l)
	must(t, e)
	defer unlock()
	if stop, e := lock(l); e == nil {
		stop()
		t.Fatal("second lock acquired")
	}
}
