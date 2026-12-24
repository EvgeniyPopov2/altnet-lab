package main

import (
	"context"
	"crypto/tls"
	"encoding/json"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"
	"time"
)

// The installed Linux tree is owned by root. The anti-rollback receipt
// under .altnet-desktop is readable only by the installing administrator.
func verifyAir(l location) error { _, e := check(l.app); return e }
func localEntry() (string, net.IP, error) {
	raw, e := os.ReadFile("/run/yggdrasil/altnet-loopback.uri")
	uri := strings.TrimSpace(string(raw))
	if e != nil || !strings.HasPrefix(uri, "tls://127.0.0.1:17910?key=") {
		return "", nil, invalid
	}
	ip, e := endpoint(uri)
	if e != nil {
		return "", nil, e
	}
	found := false
	nics, e := net.Interfaces()
	if e != nil {
		return "", nil, e
	}
	for _, nic := range nics {
		if nic.Flags&net.FlagUp == 0 || filepath.Base(nic.Name) != nic.Name {
			continue
		}
		flags, err := os.ReadFile(filepath.Join("/sys/class/net", nic.Name, "tun_flags"))
		v, _ := strconv.ParseUint(strings.TrimSpace(string(flags)), 0, 32)
		if err != nil || v&3 != 1 {
			continue
		}
		addrs, _ := nic.Addrs()
		for _, addr := range addrs {
			a, _, _ := net.ParseCIDR(addr.String())
			if a.Equal(ip) {
				found = true
			}
		}
	}
	if !found {
		return "", nil, invalid
	}
	// Never put a different operator's entry in a direct invitation.
	if entries, err := os.ReadFile("/etc/altnet-transport/invite-peers.json"); err == nil && len(entries) < 4096 {
		var peers []string
		if json.Unmarshal(entries, &peers) == nil {
			for _, peer := range peers {
				if mapped, err := endpoint(peer); err == nil && mapped.Equal(ip) && strings.HasSuffix(peer, uri[strings.Index(uri, "?"):]) {
					return peer, ip, nil
				}
			}
		}
	}
	return uri, ip, nil
}
func (p *pair) connect(cmd event) error {
	if cmd.Op != "host" {
		return invalid
	}
	uri, ip, e := localEntry()
	if e != nil {
		return e
	}
	o, cert, link, e := makeOffer(uri, time.Now())
	if e != nil {
		return e
	}
	ln, e := net.ListenTCP("tcp6", &net.TCPAddr{IP: ip, Port: airPairPort})
	if e != nil {
		return e
	}
	ln.SetDeadline(time.Now().Add(linkTTL))
	p.mu.Lock()
	p.emit(event{Op: "link", Value: link})
	if strings.HasPrefix(uri, "tls://127.") {
		p.emit(event{Op: "local"})
	}
	p.mu.Unlock()
	go func() {
		defer ln.Close()
		defer p.shutdown()
		stop := context.AfterFunc(p.ctx, func() { ln.Close() })
		defer stop()
		config := &tls.Config{Certificates: []tls.Certificate{cert}, MinVersion: tls.VersionTLS13, NextProtos: []string{pairALPN}, SessionTicketsDisabled: true}
		for i := 0; i < 32 && p.ctx.Err() == nil; i++ {
			c, e := ln.AcceptTCP()
			if e != nil {
				return
			}
			if c.RemoteAddr().(*net.TCPAddr).IP[0] != 2 {
				c.Close()
				continue
			}
			p.channel(tls.Server(c, config), o.Ticket, true)
		}
	}()
	return nil
}
func deviceCmd(ctx context.Context, l location, mode string) (cmd *exec.Cmd) {
	defer func() { cmd.SysProcAttr = &syscall.SysProcAttr{Pdeathsig: syscall.SIGKILL} }()
	if mode == "preview" {
		return exec.CommandContext(ctx, "/usr/bin/ffmpeg", "-nostdin", "-loglevel", "error", "-f", "video4linux2", "-i", "/dev/video0", "-vf", "fps=10,scale=480:270:force_original_aspect_ratio=decrease", "-c:v", "mjpeg", "-q:v", "6", "-f", "image2pipe", "pipe:1")
	}
	name := "/usr/bin/parec"
	latency := "--latency-msec=40"
	if mode == "speaker" {
		name = "/usr/bin/pacat"
		latency = "--latency-msec=80"
	}
	return exec.CommandContext(ctx, name, "--raw", "--rate=16000", "--channels=1", "--format=s16le", latency)
}
