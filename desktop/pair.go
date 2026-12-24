package main

// A one-use desktop invitation. The TLS leaf and the single Yggdrasil
// endpoint are bound together. Acceptance needs a matching TLS exporter
// displayed on both devices, even if someone else copied the invitation.
import (
	"bufio"
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/subtle"
	"crypto/tls"
	"crypto/x509"
	"encoding/base64"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"github.com/yggdrasil-network/yggdrasil-go/src/address"
	"io"
	"math/big"
	"net"
	"net/netip"
	"strings"
	"sync"
	"time"
	"unicode/utf8"
)

const airPairPort = 17938
const linkPrefix = "alt://air/v1/"
const linkTTL = 15 * time.Minute
const pairALPN = "altnet-air/1"

var b64 = base64.RawURLEncoding.Strict()

type offer struct {
	Entry        string
	Cert, Ticket []byte
}
type signedOffer struct{ Body, Signature []byte }

func endpoint(uri string) (net.IP, error) {
	literal, pin, ok := strings.Cut(uri, "?key=")
	if !ok || len(pin) != 64 || strings.ToLower(pin) != pin || !strings.HasPrefix(literal, "tls://") {
		return nil, invalid
	}
	ap, e := netip.ParseAddrPort(literal[6:])
	if e != nil || ap.String() != literal[6:] {
		return nil, invalid
	}
	ip := ap.Addr()
	if ap.String() != "127.0.0.1:17910" {
		if ap.Port() != 17907 || ip.Zone() != "" || ip.Is4In6() || !ip.IsGlobalUnicast() || ip.IsPrivate() || ip.Is6() && ip.As16()[0]&0xe0 != 0x20 {
			return nil, invalid
		}
		for _, block := range []string{"100.64.0.0/10", "192.0.0.0/24", "192.0.2.0/24", "198.18.0.0/15", "198.51.100.0/24", "203.0.113.0/24", "240.0.0.0/4", "2001::/32", "2001:db8::/32", "2002::/16"} {
			if netip.MustParsePrefix(block).Contains(ip) {
				return nil, invalid
			}
		}
	}
	key, e := hex.DecodeString(pin)
	if e != nil || bytes.Equal(key, make([]byte, 32)) {
		return nil, invalid
	}
	return net.IP(address.AddrForKey(ed25519.PublicKey(key))[:]), nil
}
func makeOffer(uri string, now time.Time) (offer, tls.Certificate, string, error) {
	var o offer
	var c tls.Certificate
	ip, e := endpoint(uri)
	if e != nil {
		return o, c, "", e
	}
	pub, key, e := ed25519.GenerateKey(rand.Reader)
	if e != nil {
		return o, c, "", e
	}
	serial, e := rand.Int(rand.Reader, new(big.Int).Lsh(big.NewInt(1), 126))
	if e != nil {
		return o, c, "", e
	}
	leaf := &x509.Certificate{SerialNumber: serial, NotBefore: now.Add(-time.Minute), NotAfter: now.Add(linkTTL),
		KeyUsage: x509.KeyUsageDigitalSignature, ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth}, IPAddresses: []net.IP{ip}}
	der, e := x509.CreateCertificate(rand.Reader, leaf, leaf, pub, key)
	if e != nil {
		return o, c, "", e
	}
	o = offer{uri, der, make([]byte, 32)}
	rand.Read(o.Ticket)
	body, _ := json.Marshal(o)
	data, _ := json.Marshal(signedOffer{body, ed25519.Sign(key, append([]byte(linkPrefix), body...))})
	return o, tls.Certificate{Certificate: [][]byte{der}, PrivateKey: key}, linkPrefix + b64.EncodeToString(data), nil
}
func parseOffer(link string, now time.Time) (offer, *tls.Config, error) {
	var o offer
	var s signedOffer
	if len(link) > 2400 || !strings.HasPrefix(link, linkPrefix) {
		return o, nil, invalid
	}
	data, e := b64.DecodeString(link[len(linkPrefix):])
	if e != nil || linkPrefix+b64.EncodeToString(data) != link || json.Unmarshal(data, &s) != nil || json.Unmarshal(s.Body, &o) != nil || len(o.Ticket) != 32 {
		return o, nil, invalid
	}
	full, _ := json.Marshal(s)
	body, _ := json.Marshal(o)
	if !bytes.Equal(data, full) || !bytes.Equal(body, s.Body) {
		return o, nil, invalid
	}
	ip, e := endpoint(o.Entry)
	if e != nil {
		return o, nil, e
	}
	leaf, e := x509.ParseCertificate(o.Cert)
	if e != nil || !now.Before(leaf.NotAfter) || now.Before(leaf.NotBefore) || leaf.NotAfter.After(now.Add(linkTTL+time.Minute)) || leaf.VerifyHostname(ip.String()) != nil {
		return o, nil, invalid
	}
	pub, ok := leaf.PublicKey.(ed25519.PublicKey)
	if !ok || !ed25519.Verify(pub, append([]byte(linkPrefix), s.Body...), s.Signature) {
		return o, nil, invalid
	}
	roots := x509.NewCertPool()
	roots.AddCert(leaf)
	return o, &tls.Config{ServerName: ip.String(), RootCAs: roots, MinVersion: tls.VersionTLS13, NextProtos: []string{pairALPN}, VerifyConnection: func(st tls.ConnectionState) error {
		if len(st.PeerCertificates) != 1 || !bytes.Equal(st.PeerCertificates[0].Raw, leaf.Raw) {
			return invalid
		}
		return nil
	}}, nil
}

type event struct {
	Op    string `json:"op"`
	Value string `json:"value,omitempty"`
	ID    uint64 `json:"id,omitempty"`
}
type pair struct {
	video                                               videoState
	ctx                                                 context.Context
	cancel                                              context.CancelFunc
	l                                                   location
	mu                                                  sync.Mutex
	events                                              []event
	frames                                              chan event
	code                                                string
	confirmed, other, calling, remote, muted, connected bool
	next, received, acked                               uint64
	sound                                               *audioIO
	preview                                             *previewIO
}

func newPair(l location) *pair {
	ctx, cancel := context.WithCancel(context.Background())
	return &pair{l: l, ctx: ctx, cancel: cancel, frames: make(chan event, 48), video: videoState{queue: make(chan videoFrame, 1)}}
}
func (p *pair) emit(e event) {
	if len(p.events) >= 128 {
		p.cancel()
		return
	}
	p.events = append(p.events, e)
}
func (p *pair) push(e event) bool {
	select {
	case p.frames <- e:
		return true
	default:
		p.cancel()
		return false
	}
}
func (p *pair) shutdown() {
	p.cancel()
	p.mu.Lock()
	defer p.mu.Unlock()
	p.stopAudio()
	p.stopPreview()
}
func (p *pair) stopAudio() {
	p.stopVideo()
	p.video.resetRemote()
	p.video.supported = false
	if p.sound != nil {
		p.sound.close()
		p.sound = nil
	}
}
func (p *pair) stopPreview() {
	if p.preview != nil {
		p.preview.stop()
		p.preview = nil
	}
}
func (p *pair) activate() bool {
	if p.connected || !p.confirmed || !p.other {
		return true
	}
	p.connected = true
	p.emit(event{Op: "connected"})
	return true
}
func goodText(s string) bool {
	return len(s) > 0 && len(s) <= 4096 && strings.TrimSpace(s) != "" && utf8.ValidString(s)
}
func (p *pair) input(e event) bool {
	p.mu.Lock()
	defer p.mu.Unlock()
	if e.Op == "confirm" && !p.other && e.Value == p.code && p.code != "" {
		p.other = true
		return p.activate()
	}
	if !p.connected {
		return false
	}
	switch e.Op {
	case "text":
		if !goodText(e.Value) || e.ID != p.received+1 {
			return false
		}
		p.received = e.ID
		p.emit(e)
		return true
	case "ack":
		if e.ID != p.acked+1 || e.ID > p.next {
			return false
		}
		p.acked = e.ID
		p.emit(event{Op: "ack", ID: e.ID})
	case "call":
		if p.remote {
			return false
		}
		p.remote = true
		p.video.supported = e.Value == videoCapability
		p.emit(event{Op: "call"})
		p.startAudio()
	case "end":
		p.remote = false
		p.calling = false
		p.stopAudio()
		p.emit(event{Op: "end"})
	case "vpart", "vlast", "voff":
		return p.receiveVideo(e)
	case "audio":
		if p.sound != nil && p.calling && p.remote {
			data, err := b64.DecodeString(e.Value)
			if err != nil || len(data) != 640 {
				return false
			}
			select {
			case p.sound.play <- data:
			default:
			}
		}
	case "keep":
	default:
		return false
	}
	return true
}
func (p *pair) channel(c *tls.Conn, ticket []byte, host bool) error {
	defer c.Close()
	stop := context.AfterFunc(p.ctx, func() { c.NetConn().Close() })
	defer stop()
	c.SetDeadline(time.Now().Add(10 * time.Second))
	if e := c.HandshakeContext(p.ctx); e != nil {
		return e
	}
	state := c.ConnectionState()
	if state.NegotiatedProtocol != pairALPN {
		return invalid
	}
	if host {
		got := make([]byte, 32)
		if _, e := io.ReadFull(c, got); e != nil || subtle.ConstantTimeCompare(got, ticket) != 1 {
			return invalid
		}
		if _, e := c.Write([]byte{1}); e != nil {
			return e
		}
	} else {
		if _, e := c.Write(ticket); e != nil {
			return e
		}
		var one [1]byte
		if _, e := io.ReadFull(c, one[:]); e != nil || one[0] != 1 {
			return invalid
		}
	}
	proof, e := state.ExportKeyingMaterial("EXPORTER-AltNet-Air-confirm", nil, 4)
	if e != nil {
		return e
	}
	p.mu.Lock()
	p.code = fmt.Sprintf("%06d", binary.BigEndian.Uint32(proof)%1000000)
	p.emit(event{Op: "verify", Value: p.code})
	p.mu.Unlock()
	defer p.shutdown()
	go func() {
		defer p.cancel()
		tick := time.NewTicker(5 * time.Second)
		defer tick.Stop()
		enc := json.NewEncoder(c)
		var current videoFrame
		for {
			if p.ctx.Err() != nil {
				return
			}
			var f event
			// Управление и звук всегда обслуживаются между частями кадра.
			select {
			case f = <-p.frames:
			default:
				if len(current.data) == 0 {
					select {
					case <-p.ctx.Done():
						return
					case f = <-p.frames:
					case <-tick.C:
						f = event{Op: "keep"}
					case current = <-p.video.queue:
						continue
					}
				} else {
					if current.ctx.Err() != nil || time.Since(current.created) > 300*time.Millisecond {
						current = videoFrame{}
						continue
					}
					f = current.chunk()
				}
			}
			c.SetWriteDeadline(time.Now().Add(6 * time.Second))
			if enc.Encode(f) != nil {
				return
			}
		}
	}()
	in := bufio.NewScanner(c)
	in.Buffer(make([]byte, 4096), 26000)
	until := time.Now().Add(2 * time.Minute)
	window := time.Now()
	packets := 0
	for {
		c.SetReadDeadline(time.Now().Add(17 * time.Second))
		if !in.Scan() {
			return io.EOF
		}
		if time.Since(window) >= time.Second {
			window = time.Now()
			packets = 0
		}
		packets++
		if packets > 150 {
			return invalid
		}
		var f event
		if json.Unmarshal(in.Bytes(), &f) != nil {
			return invalid
		}
		p.mu.Lock()
		pending := !p.connected
		p.mu.Unlock()
		if pending && time.Now().After(until) {
			return invalid
		}
		if f.Op == "bye" {
			return io.EOF
		}
		if f.Op != "keep" && !p.input(f) {
			return invalid
		}
	}
}
func (p *pair) command(cmd event) bool {
	p.mu.Lock()
	defer p.mu.Unlock()
	switch cmd.Op {
	case "poll":
		return true
	case "preview", "microphone", "speaker":
		if p.calling || p.sound != nil {
			return false
		}
		p.stopPreview()
		return p.startPreview(cmd.Op)
	case "stopPreview":
		p.stopPreview()
		return true
	case "confirm":
		if p.code == "" || p.confirmed || cmd.Value != p.code {
			return false
		}
		p.confirmed = true
		p.push(cmd)
		return p.activate()
	}
	if !p.connected {
		return false
	}
	switch cmd.Op {
	case "text":
		if !goodText(cmd.Value) || p.next-p.acked >= 32 {
			return false
		}
		p.next++
		cmd.ID = p.next
		p.emit(event{"sent", cmd.Value, p.next})
	case "call":
		if p.calling {
			return false
		}
		p.stopPreview()
		p.calling = true
		cmd.Value = videoCapability
		p.muted = false
		p.push(cmd)
		p.startAudio()
		return true
	case "end":
		if !p.calling && !p.remote {
			return false
		}
		p.stopAudio()
		p.remote = false
		p.calling = false
	case "videoOn":
		return p.startVideo()
	case "videoOff":
		p.stopVideo()
		return true
	case "mute", "unmute":
		p.muted = cmd.Op == "mute"
		return true
	default:
		return false
	}
	return p.push(cmd)
}

// End capture before notifying the peer. Allow one short bounded flush
// before tearing down the userspace TCP stack and its Yggdrasil route.
func (p *pair) detach() {
	p.mu.Lock()
	p.stopAudio()
	p.stopPreview()
	active := p.code != "" && p.ctx.Err() == nil
	if active {
		p.push(event{Op: "bye"})
	}
	p.mu.Unlock()
	if active {
		select {
		case <-p.ctx.Done():
		case <-time.After(750 * time.Millisecond):
		}
	}
	p.shutdown()
}
func desktopAir(l location, in io.Reader, out io.Writer) error {
	p := newPair(l)
	defer p.detach()
	enc := json.NewEncoder(out)
	scan := bufio.NewScanner(in)
	scan.Buffer(make([]byte, 4096), 26000)
	started := false
	lease := time.AfterFunc(45*time.Second, p.shutdown)
	defer lease.Stop()
	for scan.Scan() {
		lease.Reset(45 * time.Second)
		var cmd event
		if json.Unmarshal(scan.Bytes(), &cmd) != nil {
			return invalid
		}
		if cmd.Op == "join" || cmd.Op == "host" {
			if started {
				return invalid
			}
			started = true
			if e := p.connect(cmd); e != nil {
				return e
			}
		} else if !p.command(cmd) {
			return invalid
		}
		p.mu.Lock()
		pending := p.events
		p.events = nil
		if p.ctx.Err() != nil {
			pending = append(pending, event{Op: "closed"})
		}
		p.mu.Unlock()
		if enc.Encode(append([]event{}, pending...)) != nil {
			return invalid
		}
		for _, ev := range pending {
			if ev.Op == "text" {
				p.push(event{Op: "ack", ID: ev.ID})
			}
		}
		if p.ctx.Err() != nil {
			return nil
		}
	}
	return scan.Err()
}
