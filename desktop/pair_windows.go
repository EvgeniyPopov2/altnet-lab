package main

import (
	"context"
	"crypto/tls"
	"golang.org/x/sys/windows"
	"gvisor.dev/gvisor/pkg/tcpip"
	"gvisor.dev/gvisor/pkg/tcpip/adapters/gonet"
	ip6 "gvisor.dev/gvisor/pkg/tcpip/network/ipv6"
	"os/exec"
	"path/filepath"
	"syscall"
	"time"
	"unsafe"
)

func verifyAir(l location) error {
	if _, err := l.check(); err != nil {
		return err
	}
	return guardDevices()
}
func (p *pair) connect(cmd event) error {
	if cmd.Op != "join" {
		return invalid
	}
	o, config, e := parseOffer(cmd.Value, time.Now())
	if e != nil {
		return e
	}
	go func() {
		defer p.shutdown()
		mesh, e := openMeshFor(p.l, o.Entry, airPairPort)
		if e != nil {
			return
		}
		defer mesh.close()
		ctx, cancel := context.WithTimeout(p.ctx, 22*time.Second)
		defer cancel()
		if !mesh.probe(14*time.Second) || ctx.Err() != nil {
			return
		}
		c, e := gonet.DialContextTCP(ctx, mesh.stack, tcpip.FullAddress{NIC: 1, Addr: tcpip.AddrFromSlice(mesh.remote), Port: airPairPort}, ip6.ProtocolNumber)
		if e != nil {
			return
		}
		p.channel(tls.Client(c, config), o.Ticket, false)
	}()
	return nil
}
func deviceCmd(ctx context.Context, l location, mode string) *exec.Cmd {
	cmd := exec.CommandContext(ctx, filepath.Join(l.app, "Browser", "AltNetDevices.exe"), mode)
	cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true}
	return cmd
}

// No child may outlive the dedicated desktop-air process, even on a crash.
// This non-inheritable handle belongs to that process for its entire life.
func guardDevices() error {
	j, e := windows.CreateJobObject(nil, nil)
	if e != nil {
		return e
	}
	var info windows.JOBOBJECT_EXTENDED_LIMIT_INFORMATION
	info.BasicLimitInformation.LimitFlags = windows.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
	if _, e = windows.SetInformationJobObject(j, windows.JobObjectExtendedLimitInformation, uintptr(unsafe.Pointer(&info)), uint32(unsafe.Sizeof(info))); e == nil {
		e = windows.AssignProcessToJobObject(j, windows.CurrentProcess())
	}
	if e != nil {
		windows.CloseHandle(j)
	}
	return e
}
