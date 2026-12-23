package main

import (
	"bytes"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestFastPinRequired(t *testing.T) {
	pin := strings.Repeat("12", 32)
	for _, host := range []string{"127.0.0.1:17910", "192.0.2.1:443", "[2001:db8::1]:17910"} {
		if _, err := meshKey("tls://" + host + "?key=" + pin); err != nil {
			t.Fatal(host)
		}
	}
	for _, host := range []string{"tcp://192.0.2.1:2", "tls://localhost:443", "tls://127.0.0.1:9050", "tls://[::1]:1", "tls://[200::1]:1", "tls://0.0.0.0:1", "tls://[fe80::4%lo]:1", "tls://192.0.2.1:0", "tls://user@192.0.2.1:42", "tls://[::ffff:127.0.0.1]:443", "tls://192.0.2.1:443?x=1"} {
		if _, err := meshKey(host + "?key=" + pin); err == nil {
			t.Fatal(host)
		}
	}
	for _, suffix := range []string{"", "?key=a", "?key=" + pin + "&key=" + pin, "?key=" + pin + "\n", "?key=" + strings.Repeat("0", 64)} {
		if _, err := meshKey("tls://192.0.2.1:443" + suffix); err == nil {
			t.Fatal(suffix)
		}
	}
}
func TestWindowsIdentity(t *testing.T) {
	l := location{base: t.TempDir()}
	dir := filepath.Join(l.base, "data")
	must(t, os.Mkdir(dir, 0700))
	first, err := meshIdentity(l)
	must(t, err)
	next, err := meshIdentity(l)
	must(t, err)
	if !bytes.Equal(first, next) {
		t.Fatal("unstable peer address")
	}
	path := filepath.Join(dir, "fast-node.dpapi")
	encrypted, err := os.ReadFile(path)
	must(t, err)
	if bytes.Contains(encrypted, first.Seed()) {
		t.Fatal("plaintext identity")
	}
	encrypted[len(encrypted)-1] ^= 1
	must(t, os.WriteFile(path, encrypted, 0600))
	if _, err = meshIdentity(l); err == nil {
		t.Fatal("unreadable identity rotated")
	}
	got, err := os.ReadFile(path)
	must(t, err)
	if !bytes.Equal(got, encrypted) {
		t.Fatal("overwritten")
	}
}
func TestWindowsCAR(t *testing.T) {
	for _, tc := range []struct {
		code           int
		size           int64
		mime, encoding string
		ok             bool
	}{
		{200, 4, "application/vnd.ipld.car", "identity", true},
		{302, 4, "application/vnd.ipld.car", "", false},
		{200, 4, "application/vnd.ipld.car", "gzip", false},
		{200, 4, "text/html", "", false},
		{200, 0, "application/vnd.ipld.car", "", false},
		{200, 5, "application/vnd.ipld.car", "", false},
		{200, maxSite + 1, "application/vnd.ipld.car", "", false},
	} {
		r := &http.Response{StatusCode: tc.code, ContentLength: tc.size, Header: http.Header{"Content-Type": {tc.mime}, "Content-Encoding": {tc.encoding}}, Body: io.NopCloser(strings.NewReader("test"))}
		_, e := readSite(r)
		if (e == nil) != tc.ok {
			t.Fatal(tc)
		}
	}
}
