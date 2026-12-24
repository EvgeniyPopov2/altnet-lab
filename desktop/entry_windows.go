package main

import (
	"bytes"
	"crypto/ed25519"
	"crypto/sha256"
	"crypto/x509"
	"encoding/binary"
	"encoding/hex"
	"net/netip"
	"strings"
	"time"
)

// Read just the authenticated bootstrap section of join_link.py v2. Never
// submit the invitation secret to a gateway, or interpret v3 as direct TLS.
func invitedEntries(link string, now time.Time) ([]string, error) {
	const prefix = "alt://join/v2/"
	if !strings.HasPrefix(link, prefix) || len(link) > len(prefix)+1400 {
		return nil, invalid
	}
	raw, e := b64.DecodeString(link[len(prefix):])
	if e != nil || len(raw) < 122+1+37+64 || prefix+b64.EncodeToString(raw) != link || raw[0] != 2 {
		return nil, invalid
	}
	expires := binary.BigEndian.Uint64(raw[112:120])
	if expires <= uint64(now.Unix()) || expires > uint64(now.Add(linkTTL+time.Minute).Unix()) {
		return nil, invalid
	}
	size := int(binary.BigEndian.Uint16(raw[120:122]))
	if size < 1 || size > 600 || 122+size+37+64 > len(raw) {
		return nil, invalid
	}
	der := raw[122 : 122+size]
	fingerprint := sha256.Sum256(der)
	if !bytes.Equal(fingerprint[:], raw[16:48]) {
		return nil, invalid
	}
	leaf, e := x509.ParseCertificate(der)
	if e != nil || now.Before(leaf.NotBefore) || !now.Before(leaf.NotAfter) {
		return nil, invalid
	}
	pub, ok := leaf.PublicKey.(ed25519.PublicKey)
	end := len(raw) - ed25519.SignatureSize
	if !ok || !ed25519.Verify(pub, append([]byte("AltNet signed entry peers v2\x00"), raw[:end]...), raw[end:]) {
		return nil, invalid
	}
	data := raw[122+size : end]
	var result []string
	seen := map[string]bool{}
	for len(data) > 0 {
		n := map[byte]int{4: 4, 6: 16}[data[0]]
		if n == 0 || len(data) < n+33 || len(result) == 4 {
			return nil, invalid
		}
		ip, ok := netip.AddrFromSlice(data[1 : n+1])
		if !ok {
			return nil, invalid
		}
		uri := "tls://" + netip.AddrPortFrom(ip, 17907).String() + "?key=" + hex.EncodeToString(data[n+1:n+33])
		if _, e := endpoint(uri); e != nil || seen[uri] {
			return nil, invalid
		}
		seen[uri] = true
		result = append(result, uri)
		data = data[n+33:]
	}
	return result, nil
}
func connectEntry(l location, value string) (*meshLink, error) {
	entries := []string{value}
	if strings.HasPrefix(value, "alt://") {
		var e error
		entries, e = invitedEntries(value, time.Now())
		if e != nil {
			return nil, e
		}
	}
	for _, entry := range entries {
		m, e := openMesh(l, entry)
		if e != nil {
			continue
		}
		if m.probe((18 * time.Second) / time.Duration(len(entries))) {
			return m, nil
		}
		m.close()
	}
	return nil, invalid
}
