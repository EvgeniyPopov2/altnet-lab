// Проверка пакета не запускает код из файла обновления.
package main

import (
	"archive/tar"
	"compress/gzip"
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"runtime"
	"strings"
)

var roots string // закрепляются при сборке, ключи из пакета не принимаются
var invalid = errors.New("подпись, состав или целостность выпуска не подтверждены")

const maxRecord = 4 << 20
const receipt = ".alt-release"
const marker = "BUILD-SHA256"

type File struct {
	Size       int64
	SHA        string
	Executable bool
}
type Release struct {
	Product   string
	Build     int64
	Runner    int64
	RunnerSHA string
	Payload   int64
	SHA       string
	Files     map[string]File
	Network   string
}
type Envelope struct {
	Record     []byte
	Signatures []string
}

func decode(raw []byte) (Release, error) {
	var r Release
	var e Envelope
	if len(raw) > maxRecord || json.Unmarshal(raw, &e) != nil || len(e.Signatures) != 2 {
		return r, invalid
	}
	seen := map[string]bool{}
	for _, root := range strings.Split(roots, ",") {
		public, err := hex.DecodeString(root)
		if err != nil || len(public) != ed25519.PublicKeySize {
			return r, invalid
		}
		for _, signature := range e.Signatures {
			sig, err := hex.DecodeString(signature)
			if err == nil && ed25519.Verify(public, e.Record, sig) {
				seen[string(public)] = true
			}
		}
	}
	if len(seen) != 2 || json.Unmarshal(e.Record, &r) != nil ||
		r.Product != "AltNet-desktop-"+runtime.GOOS+"-"+runtime.GOARCH || r.Build < 1 ||
		r.Runner < 1 || r.Runner > 32<<20 || r.Payload < 1 || r.Payload > 2<<30 ||
		len(r.Files) < 1 || len(r.Files) > 8192 || len(r.SHA) != 64 || len(r.RunnerSHA) != 64 {
		return r, invalid
	}
	unique := map[string]bool{}
	var total int64
	for name, f := range r.Files {
		lower := strings.ToLower(name)
		if !filepath.IsLocal(name) || filepath.ToSlash(filepath.Clean(name)) != name || strings.ContainsAny(name, "\\:\x00") ||
			unique[lower] || lower == strings.ToLower(launcher) || lower == receipt || lower == strings.ToLower(marker) ||
			f.Size < 0 || f.Size > 1<<30 || len(f.SHA) != 64 {
			return r, invalid
		}
		unique[lower] = true
		total += f.Size
	}
	if total > 3<<30 {
		return r, invalid
	}
	return r, nil
}

func transfer(dst io.Writer, src io.Reader, f File) error {
	h := sha256.New()
	written, err := io.Copy(io.MultiWriter(dst, h), io.LimitReader(src, f.Size+1))
	if err != nil {
		return err
	}
	if written != f.Size || fmt.Sprintf("%x", h.Sum(nil)) != f.SHA {
		return invalid
	}
	return nil
}

func inspect(file *os.File) (Release, []byte, error) {
	var empty Release
	info, err := file.Stat()
	if err != nil {
		return empty, nil, err
	}
	end := info.Size() - 12
	var footer [12]byte
	if !info.Mode().IsRegular() || end < 0 {
		return empty, nil, invalid
	}
	if _, err = file.ReadAt(footer[:], end); err != nil || string(footer[4:]) != "ALTSET01" {
		return empty, nil, invalid
	}
	n := int64(binary.LittleEndian.Uint32(footer[:4]))
	if n > maxRecord || n >= end {
		return empty, nil, invalid
	}
	raw := make([]byte, n)
	if _, err = file.ReadAt(raw, end-n); err != nil {
		return empty, nil, err
	}
	r, err := decode(raw)
	if err != nil || r.Payload+r.Runner != end-n {
		return empty, nil, invalid
	}
	for _, part := range []struct {
		offset, size int64
		hash         string
	}{{0, r.Runner, r.RunnerSHA}, {r.Runner, r.Payload, r.SHA}} {
		if err = transfer(io.Discard, io.NewSectionReader(file, part.offset, part.size), File{Size: part.size, SHA: part.hash}); err != nil {
			return empty, nil, err
		}
	}
	return r, raw, nil
}

func emit(path string, src io.Reader, f File) error {
	if err := os.MkdirAll(filepath.Dir(path), 0755); err != nil {
		return err
	}
	mode := os.FileMode(0644)
	if f.Executable {
		mode = 0755
	}
	out, err := os.OpenFile(path, os.O_CREATE|os.O_EXCL|os.O_WRONLY, mode)
	if err != nil {
		return err
	}
	if err = transfer(out, src, f); err == nil {
		err = out.Sync()
	}
	closeErr := out.Close()
	return errors.Join(err, closeErr)
}

func unpack(src *os.File, stage string, r Release, raw []byte) error {
	stream, err := gzip.NewReader(io.NewSectionReader(src, r.Runner, r.Payload))
	if err != nil {
		return err
	}
	defer stream.Close()
	archive := tar.NewReader(stream)
	seen := map[string]bool{}
	for {
		entry, err := archive.Next()
		if err == io.EOF {
			break
		}
		if err != nil {
			return err
		}
		if entry.Typeflag == tar.TypeDir {
			dir := strings.TrimSuffix(entry.Name, "/")
			if dir == "altnet-browser" {
				continue
			}
			name, ok := strings.CutPrefix(dir, "altnet-browser/")
			if !ok || !filepath.IsLocal(name) || filepath.ToSlash(filepath.Clean(name)) != name || strings.ContainsAny(name, "\\:\x00") {
				return invalid
			}
			if err = os.MkdirAll(filepath.Join(stage, name), 0755); err != nil {
				return err
			}
			continue
		}
		name, ok := strings.CutPrefix(entry.Name, "altnet-browser/")
		meta, found := r.Files[name]
		if entry.Typeflag != tar.TypeReg || !ok || !found || seen[name] || entry.Size != meta.Size {
			return invalid
		}
		seen[name] = true
		if err = emit(filepath.Join(stage, name), archive, meta); err != nil {
			return err
		}
	}
	if len(seen) != len(r.Files) {
		return invalid
	}
	if err = emit(filepath.Join(stage, launcher), io.NewSectionReader(src, 0, r.Runner), File{r.Runner, r.RunnerSHA, true}); err != nil {
		return err
	}
	if err = os.WriteFile(filepath.Join(stage, marker), []byte(r.SHA+"\n"), 0644); err != nil {
		return err
	}
	return os.WriteFile(filepath.Join(stage, receipt), raw, 0644)
}

func readSmall(path string) ([]byte, error) {
	info, err := os.Lstat(path)
	if err != nil {
		return nil, err
	}
	if !info.Mode().IsRegular() || info.Size() > maxRecord {
		return nil, invalid
	}
	return os.ReadFile(path)
}

// Не доверяем локальному списку файлов без проверки обоих подписантов.
func check(dir string) (Release, error) {
	return verifyTree(dir, nil)
}

func verifyTree(dir string, policy *managedPolicy) (Release, error) {
	raw, err := readSmall(filepath.Join(dir, receipt))
	if err != nil {
		return Release{}, err
	}
	r, err := decode(raw)
	if err != nil {
		return r, err
	}
	files := map[string]File{launcher: {r.Runner, r.RunnerSHA, true}}
	for name, meta := range r.Files {
		files[name] = meta
	}
	err = filepath.WalkDir(dir, func(path string, item os.DirEntry, e error) error {
		if e != nil {
			return e
		}
		if item.Type()&os.ModeSymlink != 0 {
			return invalid
		}
		if item.IsDir() {
			return nil
		}
		rel, e := filepath.Rel(dir, path)
		if e != nil {
			return e
		}
		name := filepath.ToSlash(rel)
		if name == receipt || name == marker {
			return nil
		}
		f, ok := files[name]
		if !ok && policy != nil && item.Type().IsRegular() && policy.match(path, name) {
			return nil
		}
		if !ok || !item.Type().IsRegular() {
			return fmt.Errorf("%w: %s", invalid, name)
		}
		info, e := item.Info()
		if e != nil || (runtime.GOOS == "linux" && (info.Mode()&0022 != 0 || f.Executable && info.Mode()&0111 == 0)) {
			return invalid
		}
		handle, e := os.Open(path)
		if e != nil {
			return e
		}
		defer handle.Close()
		delete(files, name)
		if e = transfer(io.Discard, handle, f); e != nil {
			return fmt.Errorf("%w: %s", e, name)
		}
		return nil
	})
	if err != nil {
		return r, err
	}
	if policy != nil && !policy.valid() {
		return r, invalid
	}
	version, err := readSmall(filepath.Join(dir, marker))
	if err != nil || string(version) != r.SHA+"\n" || len(files) > 0 {
		return r, invalid
	}
	return r, nil
}
