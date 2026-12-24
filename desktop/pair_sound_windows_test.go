//go:build windows

package main

import (
	"encoding/binary"
	"image"
	"image/color"
	"image/draw"
	"image/jpeg"
	"io"
	"math"
	"os"
	"path/filepath"
	"testing"
	"time"
)

// This helper exists solely in the test binary, never in the release.
func TestMain(m *testing.M) {
	if os.Getenv("ALTNET_TEST_VIRTUAL_AUDIO") == "1" && filepath.Base(os.Args[0]) == "AltNetDevices.exe" && len(os.Args) == 2 {
		switch os.Args[1] {
		case "preview":
			img := image.NewRGBA(image.Rect(0, 0, 480, 270))
			for i := 0; ; i++ {
				draw.Draw(img, img.Bounds(), image.NewUniform(color.RGBA{230, 32, 14, 255}), image.Point{}, draw.Src)
				x := 24 + i*17%420
				draw.Draw(img, image.Rect(x, 36, x+22, 250), image.White, image.Point{}, draw.Src)
				if jpeg.Encode(os.Stdout, img, nil) != nil {
					return
				}
				time.Sleep(100 * time.Millisecond)
			}
		case "microphone":
			packet := make([]byte, 640)
			for i := 0; i < 320; i++ {
				binary.LittleEndian.PutUint16(packet[i*2:], uint16(int16(9000*math.Sin(2*math.Pi*550*float64(i)/16000))))
			}
			for range time.Tick(20 * time.Millisecond) {
				if _, e := os.Stdout.Write(packet); e != nil {
					return
				}
			}
		case "speaker":
			file, err := os.OpenFile(filepath.Join(os.TempDir(), "received-test.pcm"), os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
			if err != nil {
				os.Exit(1)
			}
			defer file.Close()
			io.Copy(file, io.LimitReader(os.Stdin, 32000*30))
		}
		return
	}
	os.Exit(m.Run())
}
