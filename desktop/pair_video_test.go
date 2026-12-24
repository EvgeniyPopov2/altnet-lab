package main

import (
	"bytes"
	"context"
	"image"
	"image/jpeg"
	"math/rand"
	"strings"
	"testing"
	"time"
)

func TestDesktopVideoConsent(t *testing.T) {
	p := newPair(location{})
	defer p.shutdown()
	if p.command(event{Op: "videoOn"}) {
		t.Fatal("before confirmation")
	}
	p.connected = true
	if p.command(event{Op: "videoOn"}) || p.input(event{Op: "videoOn"}) || p.video.capture != nil {
		t.Fatal("remote activation")
	}
	if !p.input(event{Op: "call", Value: videoCapability}) || p.command(event{Op: "videoOn"}) {
		t.Fatal("before acceptance")
	}
	p.remote = false
	if !p.input(event{Op: "call"}) || p.video.supported {
		t.Fatal("legacy peer")
	}
	p.calling = true
	p.sound = &audioIO{close: func() {}}
	if p.command(event{Op: "videoOn"}) {
		t.Fatal("no capability")
	}
}
func TestDesktopVideoFrames(t *testing.T) {
	p := newPair(location{})
	defer p.shutdown()
	p.connected, p.remote, p.calling, p.video.supported = true, true, true, true
	p.sound = &audioIO{close: func() {}}
	img := image.NewGray(image.Rect(0, 0, 320, 180))
	rand.New(rand.NewSource(11)).Read(img.Pix)
	var raw bytes.Buffer
	jpeg.Encode(&raw, img, nil)
	data := cameraImage(raw.Bytes())
	if len(data) <= videoPart || len(data) > maxVideo {
		t.Fatal("size")
	}
	frame := videoFrame{data, 1, time.Now(), context.Background()}
	part := frame.chunk()
	if !p.input(part) || len(p.events) > 0 {
		t.Fatal("early image")
	}
	// Устаревший незаконченный кадр отбрасывается.
	frame = videoFrame{data, 2, time.Now(), context.Background()}
	for len(frame.data) > 0 {
		if !p.input(frame.chunk()) {
			t.Fatal("part")
		}
	}
	if len(p.events) != 1 || p.events[0].Op != "remoteFrame" || !strings.HasPrefix(p.events[0].Value, "data:image/jpeg;base64,") {
		t.Fatal("no frame")
	}
	if p.input(part) || p.input(event{Op: "vlast", ID: 3, Value: "bad"}) || p.input(event{Op: "vpart", ID: 4, Value: strings.Repeat("x", maxVideo)}) {
		t.Fatal("bad video")
	}
	if !p.input(event{Op: "voff"}) || p.sound == nil {
		t.Fatal("voice lost")
	}
	ctx, stop := context.WithCancel(p.ctx)
	p.video.capture = &previewIO{stop}
	if !p.command(event{Op: "end"}) || ctx.Err() == nil || p.video.supported || p.video.capture != nil {
		t.Fatal("still capturing")
	}
}
func TestDesktopQuietInput(t *testing.T) {
	p := newPair(location{})
	defer p.shutdown()
	p.level([]byte{0, 0})
	if p.events[0].ID != 0 {
		t.Fatal("silence")
	}
	p.level([]byte{18, 0})
	if p.events[0].ID < 1 || p.events[0].ID >= 40 {
		t.Fatal("quiet signal")
	}
	p.level([]byte{0, 128})
	if p.events[0].ID != 100 {
		t.Fatal("peak")
	}
}

func TestAdvertiseVideoInCall(t *testing.T) {
	p := newPair(location{})
	defer p.shutdown()
	p.connected = true
	if !p.command(event{Op: "call"}) {
		t.Fatal("outgoing call")
	}
	select {
	case wire := <-p.frames:
		if wire.Op != "call" || wire.Value != videoCapability {
			t.Fatal("lost capability in call")
		}
		receiver := newPair(location{})
		defer receiver.shutdown()
		receiver.connected = true
		if !receiver.input(wire) || !receiver.video.supported || receiver.video.capture != nil || receiver.sound != nil {
			t.Fatal("incoming consent")
		}
	default:
		t.Fatal("missing call")
	}
}

func TestDesktopPlaybackStart(t *testing.T) {
	q := make(chan []byte, 2)
	q <- []byte{2}
	q <- []byte{3}
	got, ok := playbackStart(context.Background(), []byte{1}, q)
	if !ok || !bytes.Equal(got, []byte{1, 2, 3}) {
		t.Fatal("order")
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if _, ok = playbackStart(ctx, []byte{1}, q); ok {
		t.Fatal("after stop")
	}
}
