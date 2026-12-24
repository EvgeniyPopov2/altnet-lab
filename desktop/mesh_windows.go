package main

import (
	"bufio"
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"encoding/binary"
	"encoding/hex"
	"io"
	"net"
	"net/http"
	"net/netip"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"time"
	"unsafe"

	iwt "github.com/Arceliar/ironwood/types"
	"github.com/yggdrasil-network/yggdrasil-go/src/address"
	"github.com/yggdrasil-network/yggdrasil-go/src/core"
	"golang.org/x/net/icmp"
	"golang.org/x/net/ipv6"
	"golang.org/x/sys/windows"
	"gvisor.dev/gvisor/pkg/buffer"
	"gvisor.dev/gvisor/pkg/tcpip"
	"gvisor.dev/gvisor/pkg/tcpip/adapters/gonet"
	"gvisor.dev/gvisor/pkg/tcpip/header"
	"gvisor.dev/gvisor/pkg/tcpip/link/channel"
	ip6 "gvisor.dev/gvisor/pkg/tcpip/network/ipv6"
	"gvisor.dev/gvisor/pkg/tcpip/stack"
	"gvisor.dev/gvisor/pkg/tcpip/transport/tcp"
)

const carPort = 17885
const maxSite = 72 << 20

var cidPattern = regexp.MustCompile("^b[a-z2-7]{58}$")

// Только явно введённая точка с закреплённым ключом. Ни DNS, ни
// автообнаружения, ни слушающих сокетов на интерфейсах компьютера.
func meshKey(uri string) (ed25519.PublicKey, error) {
	literal, pin, ok := strings.Cut(uri, "?key=")
	if !ok || len(pin) != 64 || strings.ToLower(pin) != pin || !strings.HasPrefix(literal, "tls://") {
		return nil, invalid
	}
	endpoint, e := netip.ParseAddrPort(literal[6:])
	if e != nil || endpoint.String() != literal[6:] || endpoint.Port() == 0 {
		return nil, invalid
	}
	ip := endpoint.Addr()
	if ip.Zone() != "" || ip.Is4In6() || !ip.IsGlobalUnicast() && endpoint.String() != "127.0.0.1:17910" || ip.Is6() && ip.As16()[0]&0xfe == 2 {
		return nil, invalid
	}
	pub, e := hex.DecodeString(pin)
	if e != nil || bytes.Equal(pub, make([]byte, 32)) {
		return nil, invalid
	}
	return pub, nil
}

type meshLink struct {
	node          *core.Core
	pin           ed25519.PublicKey
	port          uint16
	local, remote net.IP
	stack         *stack.Stack
	replies       chan []byte
	cancel        context.CancelFunc
}

func openMesh(l location, uri string) (*meshLink, error) {
	return openMeshFor(l, uri, carPort)
}
func openMeshFor(l location, uri string, port uint16) (*meshLink, error) {
	if port != carPort && port != airPairPort {
		return nil, invalid
	}
	pin, e := meshKey(uri)
	if e != nil {
		return nil, invalid
	}
	key, e := meshIdentity(l)
	if e != nil {
		return nil, invalid
	}
	node, e := core.New(key, nil, core.NodeInfoPrivacy(true), core.Peer{URI: uri})
	if e != nil {
		return nil, invalid
	}
	ctx, cancel := context.WithCancel(context.Background())
	s := stack.New(stack.Options{NetworkProtocols: []stack.NetworkProtocolFactory{ip6.NewProtocol}, TransportProtocols: []stack.TransportProtocolFactory{tcp.NewProtocol}})
	m := &meshLink{node: node, port: port, pin: pin, local: node.Address(), remote: net.IP(address.AddrForKey(pin)[:]), stack: s, replies: make(chan []byte, 4), cancel: cancel}
	nic := channel.New(64, 1280, "")
	addr := tcpip.ProtocolAddress{Protocol: ip6.ProtocolNumber, AddressWithPrefix: tcpip.AddrFromSlice(m.local).WithPrefix()}
	if s.CreateNIC(1, nic) != nil || s.AddProtocolAddress(1, addr, stack.AddressProperties{}) != nil {
		m.close()
		return nil, invalid
	}
	s.SetRouteTable([]tcpip.Route{{Destination: header.IPv6EmptySubnet, NIC: 1}})
	go m.receive(ctx, nic)
	go m.send(ctx, nic)
	return m, nil
}
func (m *meshLink) close() { m.cancel(); m.stack.Close(); m.node.Stop() }
func (m *meshLink) receive(ctx context.Context, nic *channel.Endpoint) {
	buf := make([]byte, 65535)
	for ctx.Err() == nil {
		n, from, e := m.node.ReadFrom(buf)
		if e != nil {
			return
		}
		src, ok := from.(iwt.Addr)
		if !ok || !bytes.Equal(src, m.pin) || n < 48 || buf[0]>>4 != 6 || int(binary.BigEndian.Uint16(buf[4:])) != n-40 ||
			!bytes.Equal(buf[8:24], m.remote) || !bytes.Equal(buf[24:40], m.local) {
			continue
		}
		switch buf[6] {
		case 58:
			if n == 72 && buf[40] == 129 && buf[41] == 0 {
				select {
				case m.replies <- bytes.Clone(buf[40:n]):
				default:
				}
			}
		case 6:
			if binary.BigEndian.Uint16(buf[40:]) != m.port {
				continue
			}
			pkt := stack.NewPacketBuffer(stack.PacketBufferOptions{Payload: buffer.MakeWithData(bytes.Clone(buf[:n]))})
			nic.InjectInbound(ip6.ProtocolNumber, pkt)
			pkt.DecRef()
		}
	}
}
func (m *meshLink) send(ctx context.Context, nic *channel.Endpoint) {
	for ctx.Err() == nil {
		pkt := nic.ReadContext(ctx)
		if pkt == nil {
			return
		}
		view := pkt.ToView()
		b := view.AsSlice()
		if len(b) >= 60 && b[6] == 6 && bytes.Equal(b[24:40], m.remote) && binary.BigEndian.Uint16(b[42:]) == m.port {
			_, _ = m.node.WriteTo(b, iwt.Addr(m.pin))
		}
		view.Release()
		pkt.DecRef()
	}
}

// Наличие TCP-соединения с пиром ещё не означает, что туннель работает.
// Подтверждение приходит внутри защищённого сеанса именно от выбранного ключа.
func (m *meshLink) probe(limit time.Duration) bool {
	data := make([]byte, 24)
	if _, err := rand.Read(data); err != nil {
		return false
	}
	body := &icmp.Echo{ID: 1, Seq: 1, Data: data}
	request, _ := (&icmp.Message{Type: ipv6.ICMPTypeEchoRequest, Body: body}).Marshal(icmp.IPv6PseudoHeader(m.local, m.remote))
	response, _ := (&icmp.Message{Type: ipv6.ICMPTypeEchoReply, Body: body}).Marshal(icmp.IPv6PseudoHeader(m.remote, m.local))
	packet := make([]byte, 40)
	packet[0], packet[5], packet[6], packet[7] = 0x60, byte(len(request)), 58, 64
	copy(packet[8:], m.local)
	copy(packet[24:], m.remote)
	packet = append(packet, request...)
	deadline := time.NewTimer(limit)
	defer deadline.Stop()
	tick := time.NewTicker(650 * time.Millisecond)
	defer tick.Stop()
	for {
		for _, p := range m.node.GetPeers() {
			if bytes.Equal(p.Key, m.pin) {
				_, _ = m.node.WriteTo(packet, iwt.Addr(m.pin))
				break
			}
		}
		select {
		case <-deadline.C:
			return false
		case <-tick.C:
		case got := <-m.replies:
			if bytes.Equal(got, response) {
				return true
			}
		}
	}
}
func (m *meshLink) fetch(cid string) ([]byte, error) {
	if !cidPattern.MatchString(cid) {
		return nil, invalid
	}
	host := net.JoinHostPort(m.remote.String(), "17885")
	tr := &http.Transport{DisableCompression: true, DisableKeepAlives: true, MaxResponseHeaderBytes: 16384,
		DialContext: func(ctx context.Context, network, endpoint string) (net.Conn, error) {
			if network != "tcp" || endpoint != host {
				return nil, invalid
			}
			return gonet.DialContextTCP(ctx, m.stack, tcpip.FullAddress{NIC: 1, Addr: tcpip.AddrFromSlice(m.remote), Port: carPort}, ip6.ProtocolNumber)
		}}
	defer tr.CloseIdleConnections()
	ctx, cancel := context.WithTimeout(context.Background(), 90*time.Second)
	defer cancel()
	req, e := http.NewRequestWithContext(ctx, "GET", "http://"+host+"/ipfs/"+cid+"?format=car", nil)
	if e != nil {
		return nil, invalid
	}
	req.Header.Set("Accept", "application/vnd.ipld.car")
	req.Header.Set("Accept-Encoding", "identity")
	req.Header.Set("User-Agent", "")
	// RoundTrip не переходит по редиректам. Сетевой стек не имеет доступа к Windows.
	resp, e := tr.RoundTrip(req)
	if e != nil {
		return nil, invalid
	}
	defer resp.Body.Close()
	return readSite(resp)
}
func readSite(resp *http.Response) ([]byte, error) {
	size := resp.ContentLength
	enc := resp.Header.Get("Content-Encoding")
	if resp.StatusCode != 200 || resp.Header.Get("Content-Type") != "application/vnd.ipld.car" || size < 1 || size > maxSite ||
		len(resp.TransferEncoding) > 0 || enc != "" && enc != "identity" {
		return nil, invalid
	}
	data := make([]byte, int(size))
	if _, e := io.ReadFull(resp.Body, data); e != nil {
		return nil, invalid
	}
	return data, nil
}

// Отдельный процесс для одного активного окна. Ключ, адрес и CID не попадают
// в аргументы, настройки браузера, сообщения об ошибках и журналы.
func sessionCommand(l location) error {
	if _, e := l.check(); e != nil {
		return invalid
	}
	scan := bufio.NewScanner(os.Stdin)
	scan.Buffer(make([]byte, 1536), 1536)
	if !scan.Scan() || !strings.HasPrefix(scan.Text(), "fast ") {
		return invalid
	}
	m, e := connectEntry(l, scan.Text()[5:])
	if e != nil {
		return invalid
	}
	defer m.close()
	send := func(n int) error { return binary.Write(os.Stdout, binary.BigEndian, uint32(n)) }
	if send(1) != nil {
		return invalid
	}
	for scan.Scan() {
		cmd := scan.Text()
		if cmd == "ping" {
			if !m.probe(5*time.Second) || send(1) != nil {
				return invalid
			}
		} else if cidPattern.MatchString(cmd) {
			b, err := m.fetch(cmd)
			if err != nil {
				if send(0) != nil {
					return invalid
				}
				continue
			}
			if send(len(b)) != nil {
				return invalid
			}
			if _, e = os.Stdout.Write(b); e != nil {
				return invalid
			}
		} else {
			return invalid
		}
	}
	return scan.Err()
}

// Постоянный адрес нужен для ACL издателя. Секрет принадлежит только
// быстрому профилю Windows. При ошибке расшифровки не меняем адрес.
func meshIdentity(l location) (ed25519.PrivateKey, error) {
	dir := filepath.Join(l.base, "data")
	if directory(dir) != nil {
		return nil, invalid
	}
	name := filepath.Join(dir, "fast-node.dpapi")
	label := []byte("AltNet Windows fast identity v1")
	blob := func(b []byte) *windows.DataBlob { return &windows.DataBlob{Size: uint32(len(b)), Data: &b[0]} }
	var out windows.DataBlob
	free := func() { windows.LocalFree(windows.Handle(uintptr(unsafe.Pointer(out.Data)))) }
	if !present(name) {
		seed := make([]byte, 32)
		defer clear(seed)
		if _, e := rand.Read(seed); e != nil {
			return nil, invalid
		}
		if windows.CryptProtectData(blob(seed), nil, blob(label), 0, nil, windows.CRYPTPROTECT_UI_FORBIDDEN, &out) != nil {
			return nil, invalid
		}
		defer free()
		f, e := os.OpenFile(name, os.O_CREATE|os.O_WRONLY|os.O_EXCL, 0600)
		if e != nil {
			return nil, invalid
		}
		_, e = f.Write(unsafe.Slice(out.Data, out.Size))
		flush := f.Sync()
		if f.Close() != nil || flush != nil || e != nil {
			return nil, invalid
		}
		return ed25519.NewKeyFromSeed(seed), nil
	}
	encrypted, e := readSmall(name)
	if e != nil || len(encrypted) < 1 || len(encrypted) > 4096 {
		return nil, invalid
	}
	if windows.CryptUnprotectData(blob(encrypted), nil, blob(label), 0, nil, windows.CRYPTPROTECT_UI_FORBIDDEN, &out) != nil {
		return nil, invalid
	}
	defer free()
	if out.Size != 32 {
		return nil, invalid
	}
	seed := unsafe.Slice(out.Data, out.Size)
	defer clear(seed)
	return ed25519.NewKeyFromSeed(seed), nil
}
