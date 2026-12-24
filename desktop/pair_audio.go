package main

import (
	"bytes"
	"context"
	"encoding/binary"
	"io"
	"math"
	"time"
)

// All capture remains in the native helper. Pages never receive PCM or
// access to a device handle. The bounded playback queue drops late audio.
type audioIO struct {
	close context.CancelFunc
	play  chan []byte
}
type previewIO struct{ stop context.CancelFunc }

func (p *pair) startAudio() {
	if !p.remote || !p.calling || p.sound != nil {
		return
	}
	ctx, stop := context.WithCancel(p.ctx)
	audio := &audioIO{stop, make(chan []byte, 8)}
	p.sound = audio
	p.emit(event{Op: "talking"})
	if p.video.supported {
		p.emit(event{Op: "videoReady"})
	}
	go p.audio(ctx, audio, nil)
}
func (p *pair) level(data []byte) {
	peak := 0
	for i := 0; i+1 < len(data); i += 2 {
		x := int(int16(binary.LittleEndian.Uint16(data[i:])))
		if x < 0 {
			x = -x
		}
		if x > peak {
			peak = x
		}
	}
	// Шкала от −80 до 0 дБ, исходный звук остаётся без усиления.
	var value uint64
	if peak > 0 {
		value = uint64(math.Max(1, math.Round(100+25*math.Log10(float64(peak)/32768))))
	}
	// Короткий звук между двумя запросами интерфейса тоже должен быть виден.
	for i := len(p.events) - 1; i >= 0; i-- {
		if p.events[i].Op == "level" {
			if value > p.events[i].ID {
				p.events[i].ID = value
			}
			return
		}
	}
	p.emit(event{Op: "level", ID: value})
}
func (p *pair) latest(e event) {
	for i := len(p.events) - 1; i >= 0; i-- {
		if e.Op == "remoteFrame" && p.events[i].Op == "remoteOff" || e.Op == "selfFrame" && p.events[i].Op == "cameraOff" {
			break
		}
		if p.events[i].Op == e.Op {
			p.events[i] = e
			return
		}
	}
	p.emit(e)
}
func (p *pair) audio(ctx context.Context, a *audioIO, test *previewIO) {
	ctx, cancel := context.WithCancel(ctx)
	defer cancel()
	speaker := deviceCmd(ctx, p.l, "speaker")
	out, err := speaker.StdinPipe()
	if err != nil || speaker.Start() != nil {
		p.deviceError(a, test)
		return
	}
	defer out.Close()
	go func() { speaker.Wait(); cancel() }()
	go func() {
		// Сначала накапливаем 3 пакета (60 мс), чтобы первые кадры не
		// опустошали очередь воспроизведения до прихода следующего пакета.
		// По таймеру выводим и неполное начало, например при выключении звука.
		first := true
		for {
			select {
			case <-ctx.Done():
				return
			case data := <-a.play:
				if first {
					first = false
					var ok bool
					data, ok = playbackStart(ctx, data, a.play)
					if !ok {
						return
					}
				}
				if _, err := out.Write(data); err != nil {
					cancel()
					return
				}
			}
		}
	}()
	mic := deviceCmd(ctx, p.l, "microphone")
	input, e := mic.StdoutPipe()
	if e != nil || mic.Start() != nil {
		p.deviceError(a, test)
		return
	}
	defer func() { cancel(); mic.Wait() }()
	data := make([]byte, 640)
	for i := 0; ctx.Err() == nil; i++ {
		if _, e := io.ReadFull(input, data); e != nil {
			break
		}
		p.mu.Lock()
		if test != nil && p.preview == test {
			p.level(data)
		} else if test == nil && p.sound == a {
			if i%5 == 0 {
				p.level(data)
			}
			if !p.muted && len(p.frames) < 6 {
				p.push(event{Op: "audio", Value: b64.EncodeToString(data)})
			}
		}
		p.mu.Unlock()
	}
	p.deviceError(a, test)
}
func (p *pair) deviceError(audio *audioIO, test *previewIO) {
	p.mu.Lock()
	defer p.mu.Unlock()
	if test != nil && test == p.preview {
		p.stopPreview()
		p.emit(event{Op: "deviceError"})
	}
	if test == nil && p.sound == audio {
		p.stopAudio()
		p.remote = false
		p.calling = false
		p.push(event{Op: "end"})
		p.emit(event{Op: "deviceError"})
	}
}
func (p *pair) startPreview(mode string) bool {
	ctx, cancel := context.WithTimeout(p.ctx, 90*time.Second)
	test := &previewIO{cancel}
	p.preview = test
	if mode == "microphone" {
		go p.audio(ctx, &audioIO{cancel, make(chan []byte, 1)}, test)
	} else if mode == "speaker" {
		go func() {
			cmd := deviceCmd(ctx, p.l, "speaker")
			samples := make([]byte, 16000)
			for i := 0; i < 8000; i++ {
				t := float64(i) / 16000
				binary.LittleEndian.PutUint16(samples[i*2:], uint16(int16(2600*math.Sin(2*math.Pi*520*t)*math.Sin(2*math.Pi*t))))
			}
			cmd.Stdin = bytes.NewReader(samples)
			if cmd.Run() != nil {
				p.deviceError(nil, test)
				return
			}
			p.mu.Lock()
			defer p.mu.Unlock()
			if p.preview == test {
				p.stopPreview()
				p.emit(event{Op: "played"})
			}
		}()
	} else {
		go func() {
			defer p.deviceError(nil, test)
			p.readCamera(ctx, func(data []byte) {
				p.mu.Lock()
				defer p.mu.Unlock()
				if test == p.preview {
					p.latest(event{Op: "image", Value: imageURL(data)})
				}
			})
		}()
	}
	return true
}

func playbackStart(ctx context.Context, data []byte, play <-chan []byte) ([]byte, bool) {
	timer := time.NewTimer(65 * time.Millisecond)
	defer timer.Stop()
	for i := 1; i < 3; i++ {
		select {
		case <-ctx.Done():
			return nil, false
		case <-timer.C:
			return data, true
		case next := <-play:
			data = append(data, next...)
		}
	}
	return data, ctx.Err() == nil
}
