//go:build linux

package main

import (
	"context"
	"os"
	"os/exec"
	"testing"
)

// Отдельный стендовый источник с подвижной таблицей, без доступа к камере.
func TestDesktopAirVirtualHost(t *testing.T) {
	if os.Getenv("ALTNET_TEST_VIRTUAL_VIDEO") != "1" {
		t.Skip("requires isolated Ubuntu audio sinks")
	}
	if os.Getenv("PULSE_SOURCE") != "alt_tx.monitor" || os.Getenv("PULSE_SINK") != "alt_rx" {
		t.Fatal("virtual devices required")
	}
	old := cameraSource
	cameraSource = func(ctx context.Context, _ location) *exec.Cmd {
		return exec.CommandContext(ctx, "/usr/bin/ffmpeg", "-nostdin", "-loglevel", "error", "-re", "-f", "lavfi", "-i", "testsrc2=size=480x270:rate=10", "-vf", "drawbox=x=0:y=0:w=48:h=48:color=blue:t=fill", "-threads", "1", "-c:v", "mjpeg", "-q:v", "6", "-f", "image2pipe", "pipe:1")
	}
	defer func() { cameraSource = old }()
	if err := desktopAir(location{}, os.Stdin, os.Stdout); err != nil {
		t.Fatal(err)
	}
}
