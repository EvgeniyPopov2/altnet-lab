package main

import (
	"encoding/hex"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"
)

const launcher = "altnet-setup"

func paths() (location, error) { return location{"/opt/.altnet-desktop", "/opt/altnet-browser"}, nil }
func canInstall() error {
	if os.Geteuid() != 0 {
		return errors.New("для установки Ubuntu нужны права администратора (sudo)")
	}
	syscall.Umask(0022)
	return nil
}
func confirm() bool    { return true }
func showError(error)  {}
func installedNotice() {}
func legacy(path string) bool {
	b, e := readSmall(filepath.Join(path, marker))
	hash, err := hex.DecodeString(strings.TrimSpace(string(b)))
	return e == nil && err == nil && len(hash) == 32 && !present(filepath.Join(path, receipt)) &&
		present(filepath.Join(path, "altnet-browser")) && present(filepath.Join(path, "Browser/omni.ja"))
}
func syncDir(path string) error {
	f, e := os.Open(path)
	if e != nil {
		return e
	}
	defer f.Close()
	return f.Sync()
}
func lock(l location) (func(), error) {
	f, e := os.OpenFile(filepath.Join(l.base, "lock"), os.O_CREATE|os.O_RDWR, 0600)
	if e != nil {
		return nil, e
	}
	if e = syscall.Flock(int(f.Fd()), syscall.LOCK_EX|syscall.LOCK_NB); e != nil {
		f.Close()
		return nil, e
	}
	return func() { f.Close() }, nil
}
func idle(l location) error {
	paths, e := filepath.Glob("/proc/[0-9]*/exe")
	if e != nil {
		return e
	}
	for _, name := range paths {
		p, _ := os.Readlink(name)
		if strings.HasPrefix(p, l.app+"/Browser/") {
			return errors.New("закройте AltNet перед обновлением")
		}
	}
	return nil
}
func command(path string, args ...string) *exec.Cmd {
	cmd := exec.Command(path, args...)
	cmd.Env = []string{"PATH=/usr/sbin:/usr/bin:/sbin:/bin", "HOME=/root", "LANG=C.UTF-8"}
	if uid := os.Getenv("SUDO_UID"); uid != "" {
		cmd.Env = append(cmd.Env, "SUDO_UID="+uid)
	}
	cmd.Stdout = os.Stdout
	cmd.Stderr = os.Stderr
	cmd.Dir = "/"
	return cmd
}
func health(l location) error {
	for _, path := range []string{"Browser/TorBrowser/Data/Browser/Caches", "Browser/TorBrowser/Data/Tor"} {
		if e := directory(filepath.Join(l.app, path)); e != nil {
			return e
		}
	}
	for _, s := range []string{"tor", "yggdrasil"} {
		if e := command("/usr/bin/python3", "-IB", filepath.Join(l.app, "Browser/altnet-linux/check_transport.py"), s).Run(); e != nil {
			return fmt.Errorf("служба %s не прошла проверку: %w", s, e)
		}
	}
	return command("/usr/bin/systemctl", "is-active", "--quiet", "altnet-fast-ingress.service").Run()
}
func reuse(l location, r Release) error {
	if e := health(l); e != nil {
		return e
	}
	return command("/usr/bin/install", "-D", "-m644", filepath.Join(l.app, "altnet-browser.desktop"), "/usr/local/share/applications/altnet-browser.desktop").Run()
}
func network(l location, r Release) error {
	if r.Network == "" {
		return invalid
	}
	cmd := command("/bin/sh", "-s", "--", "--configure-installed", r.SHA)
	cmd.Stdin = strings.NewReader(r.Network)
	if e := cmd.Run(); e != nil {
		return e
	}
	return health(l)
}
func start(l location) error {
	fmt.Println("Управление AltNet: check, update ФАЙЛ, repair ФАЙЛ")
	return nil
}

func sessionCommand(location) error { return invalid }
