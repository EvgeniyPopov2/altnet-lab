package main

import (
	"bytes"
	"crypto/tls"
	"encoding/json"
	"net"
	"strings"
	"testing"
	"time"
)

func offerForTest(t *testing.T) (offer, tls.Certificate, string) {
	t.Helper()
	link, cert, url, e := makeOffer("tls://127.0.0.1:17910?key="+strings.Repeat("12", 32), time.Now())
	if e != nil {
		t.Fatal(e)
	}
	return link, cert, url
}
func TestDesktopInvite(t *testing.T) {
	_, _, url := offerForTest(t)
	if _, _, e := parseOffer(url, time.Now()); e != nil {
		t.Fatal(e)
	}
	for _, x := range []string{"", "alt://air/v2/invalid", url + "=", url + "\n", strings.ToLower(url)} {
		if _, _, e := parseOffer(x, time.Now()); e == nil {
			t.Fatal("untrusted input")
		}
	}
	for _, shift := range []time.Duration{linkTTL + time.Second, -2 * time.Minute} {
		if _, _, e := parseOffer(url, time.Now().Add(shift)); e == nil {
			t.Fatal("clock")
		}
	}
	raw, _ := b64.DecodeString(strings.TrimPrefix(url, linkPrefix))
	var data signedOffer
	json.Unmarshal(raw, &data)
	data.Body = bytes.Replace(data.Body, []byte("121212"), []byte("141414"), 1)
	raw, _ = json.Marshal(data)
	if _, _, e := parseOffer(linkPrefix+b64.EncodeToString(raw), time.Now()); e == nil {
		t.Fatal("tamper")
	}
}
func TestDesktopEndpoint(t *testing.T) {
	for _, s := range []string{"127.0.0.1:17907", "10.0.0.1:17907", "169.254.169.254:17907", "[::1]:17907", "[200::1]:17907", "224.0.0.1:17907", "[::ffff:127.0.0.1]:17907", "external.invalid:17907", "192.0.2.1:17907", "127.0.0.1:1"} {
		if _, e := endpoint("tls://" + s + "?key=" + strings.Repeat("12", 32)); e == nil {
			t.Fatal("bad entry")
		}
	}
}
func TestDesktopConfirmAndDelivery(t *testing.T) {
	o, cert, url := offerForTest(t)
	_, cfg, _ := parseOffer(url, time.Now())
	a, b := newPair(location{}), newPair(location{})
	defer a.shutdown()
	defer b.shutdown()
	left, right := net.Pipe()
	defer left.Close()
	defer right.Close()
	go a.channel(tls.Server(left, &tls.Config{Certificates: []tls.Certificate{cert}, MinVersion: tls.VersionTLS13, NextProtos: []string{pairALPN}}), o.Ticket, true)
	go b.channel(tls.Client(right, cfg), o.Ticket, false)
	wait := func(p *pair, op string) event {
		t.Helper()
		until := time.Now().Add(4 * time.Second)
		for time.Now().Before(until) {
			p.mu.Lock()
			for _, ev := range p.events {
				if ev.Op == op {
					p.mu.Unlock()
					return ev
				}
			}
			p.mu.Unlock()
			time.Sleep(time.Millisecond)
		}
		t.Fatal("missing", op)
		return event{}
	}
	code := wait(a, "verify").Value
	if code != wait(b, "verify").Value || len(code) != 6 || b.command(event{Op: "confirm", Value: "x"}) {
		t.Fatal("verification")
	}
	if !a.command(event{Op: "confirm", Value: code}) || a.command(event{Op: "text", Value: "early"}) || b.command(event{Op: "call"}) {
		t.Fatal("gate")
	}
	if !b.command(event{Op: "confirm", Value: code}) {
		t.Fatal("reject")
	}
	wait(a, "connected")
	wait(b, "connected")
	for _, peer := range []*pair{a, b} {
		if peer.command(event{Op: "text", Value: strings.Repeat("!", 4097)}) || !peer.command(event{Op: "text", Value: "Привет"}) {
			t.Fatal("message")
		}
	}
	for _, peer := range []*pair{a, b} {
		ev := wait(peer, "text")
		if ev.ID != 1 || ev.Value != "Привет" || peer.input(ev) {
			t.Fatal("duplicate")
		}
		peer.push(event{Op: "ack", ID: ev.ID})
	}
	wait(a, "ack")
	wait(b, "ack")
	if a.input(event{Op: "ack", ID: 1}) || b.input(event{Op: "ack", ID: 4}) {
		t.Fatal("false ack")
	}
}
