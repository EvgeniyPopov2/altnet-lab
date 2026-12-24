package main

import (
	"bufio"
	"bytes"
	"context"
	"encoding/base64"
	"image/jpeg"
	"os/exec"
	"time"
)

// Согласование в call сохраняет голосовую совместимость с прежним клиентом.
// Удалённая сторона не может запустить захват на этом устройстве.
const videoCapability = "jpeg480/1"
const videoPart = 8192
const maxVideo = 6 * videoPart

type videoState struct {
	supported            bool
	capture              *previewIO
	queue                chan videoFrame
	seq                  uint64
	pending              []byte
	assembling, received uint64
	window               time.Time
	count                int
}
type videoFrame struct {
	data    []byte
	id      uint64
	created time.Time
	ctx     context.Context
}

func (v *videoFrame) chunk() event {
	n := min(len(v.data), videoPart)
	part := event{Op: "vpart", ID: v.id, Value: b64.EncodeToString(v.data[:n])}
	v.data = v.data[n:]
	if len(v.data) == 0 {
		part.Op = "vlast"
	}
	return part
}
func imageURL(data []byte) string {
	return "data:image/jpeg;base64," + base64.StdEncoding.EncodeToString(data)
}

// Не передаём клиенту оригинальные байты с камеры или от пира.
// Ограничиваем размер перед декодированием и отбрасываем служебные поля.
func cameraImage(data []byte) []byte {
	cfg, err := jpeg.DecodeConfig(bytes.NewReader(data))
	if err != nil || cfg.Width < 1 || cfg.Height < 1 || cfg.Width > 640 || cfg.Height > 640 || cfg.Width*cfg.Height > 640*480 {
		return nil
	}
	img, err := jpeg.Decode(bytes.NewReader(data))
	if err != nil {
		return nil
	}
	for _, q := range []int{82, 58, 35} {
		var out bytes.Buffer
		if jpeg.Encode(&out, img, &jpeg.Options{Quality: q}) != nil {
			return nil
		}
		if out.Len() <= maxVideo {
			return out.Bytes()
		}
	}
	return nil
}

// Тестовая сборка Linux подставляет синтетический источник только в тесте.
var cameraSource = func(ctx context.Context, l location) *exec.Cmd { return deviceCmd(ctx, l, "preview") }

func (p *pair) readCamera(parent context.Context, send func([]byte)) {
	ctx, cancel := context.WithCancel(parent)
	defer cancel()
	cmd := cameraSource(ctx, p.l)
	pipe, err := cmd.StdoutPipe()
	if err != nil || cmd.Start() != nil {
		return
	}
	defer func() { cancel(); cmd.Wait() }()
	timeout := time.AfterFunc(12*time.Second, cancel)
	defer timeout.Stop()
	r := bufio.NewReaderSize(pipe, 128*1024)
	for ctx.Err() == nil {
		var data []byte
		for {
			buf, err := r.ReadSlice(0xd9)
			if err != nil || len(data)+len(buf) > 128*1024 {
				return
			}
			data = append(data, buf...)
			if len(data) >= 2 && data[len(data)-2] == 255 {
				break
			}
		}
		if clean := cameraImage(data); clean != nil {
			timeout.Reset(12 * time.Second)
			send(clean)
		}
	}
}
func (p *pair) startVideo() bool {
	if !p.video.supported || p.sound == nil || !p.remote || !p.calling || p.video.capture != nil {
		return false
	}
	ctx, cancel := context.WithCancel(p.ctx)
	active := &previewIO{cancel}
	p.video.capture = active
	p.emit(event{Op: "cameraOn"})
	go func() {
		p.readCamera(ctx, func(data []byte) {
			p.mu.Lock()
			defer p.mu.Unlock()
			if p.video.capture != active || ctx.Err() != nil {
				return
			}
			p.video.seq++
			p.latest(event{Op: "selfFrame", Value: imageURL(data)})
			// Единственный ожидающий кадр. Пропущенный кадр не задерживает звук.
			select {
			case <-p.video.queue:
			default:
			}
			if len(p.frames) < 3 {
				p.video.queue <- videoFrame{data, p.video.seq, time.Now(), ctx}
			}
		})
		p.mu.Lock()
		defer p.mu.Unlock()
		if p.video.capture == active {
			p.stopVideo()
			p.emit(event{Op: "cameraError"})
		}
	}()
	return true
}
func (p *pair) stopVideo() {
	if p.video.capture == nil {
		return
	}
	p.video.capture.stop()
	p.video.capture = nil
	select {
	case <-p.video.queue:
	default:
	}
	p.emit(event{Op: "cameraOff"})
	p.push(event{Op: "voff"})
}
func (v *videoState) resetRemote() {
	v.pending = nil
	v.assembling = 0
}
func (p *pair) receiveVideo(e event) bool {
	v := &p.video
	// Завершение звонка может пересечься с последним пакетом изображения.
	if !p.calling || !p.remote || p.sound == nil {
		return true
	}
	if !v.supported {
		return false
	}
	if e.Op == "voff" {
		v.resetRemote()
		p.emit(event{Op: "remoteOff"})
		return true
	}
	if e.ID == 0 || e.ID <= v.received || e.ID < v.assembling || len(e.Value) > b64.EncodedLen(videoPart) {
		return false
	}
	if e.ID != v.assembling {
		v.pending = nil
		v.assembling = e.ID
	}
	part, err := b64.DecodeString(e.Value)
	if err != nil || len(part) == 0 || len(v.pending)+len(part) > maxVideo {
		return false
	}
	v.pending = append(v.pending, part...)
	if e.Op == "vpart" {
		return len(part) == videoPart && len(v.pending) < maxVideo
	}
	if time.Since(v.window) >= time.Second {
		v.count = 0
		v.window = time.Now()
	}
	v.count++
	if v.count > 16 {
		return false
	}
	v.received = e.ID
	image := cameraImage(v.pending)
	v.resetRemote()
	if image == nil {
		return false
	}
	p.latest(event{Op: "remoteFrame", Value: imageURL(image)})
	return true
}
