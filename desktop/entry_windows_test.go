package main

import (
	"bytes"
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/binary"
	"testing"
	"time"
)

func TestSignedV2Entries(t *testing.T) {
	_, cert, _ := offerForTest(t)
	der := cert.Certificate[0]
	sum := sha256.Sum256(der)
	raw := make([]byte, 122)
	raw[0] = 2
	copy(raw[16:], sum[:])
	binary.BigEndian.PutUint64(raw[112:], uint64(time.Now().Unix()+300))
	binary.BigEndian.PutUint16(raw[120:], uint16(len(der)))
	raw = append(raw, der...)
	sign := func(p []byte) string {
		b := append(bytes.Clone(raw), p...)
		sig := ed25519.Sign(cert.PrivateKey.(ed25519.PrivateKey), append([]byte("AltNet signed entry peers v2\x00"), b...))
		return "alt://join/v2/" + b64.EncodeToString(append(b, sig...))
	}
	makePeer := func(a byte) []byte { return append([]byte{4, a, 1, 1, 1}, bytes.Repeat([]byte{1}, 32)...) }
	one, two := makePeer(1), makePeer(8)
	valid := sign(append(one, two...))
	points, e := invitedEntries(valid, time.Now())
	if e != nil || len(points) != 2 {
		t.Fatal(e)
	}
	for _, x := range []string{sign(makePeer(10)), sign(makePeer(127)), sign(append(one, one...)), sign(one[:30]), valid[:len(valid)-2] + "!A"} {
		if _, e = invitedEntries(x, time.Now()); e == nil {
			t.Fatal("untrusted")
		}
	}
	if _, e = invitedEntries(valid, time.Now().Add(time.Hour)); e == nil {
		t.Fatal("expired")
	}
}
