package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"
	"unsafe"
)

const launcher = "AltNet.exe"
const ns = "{73a6fe31-595d-460b-a920-fcc0f8843232}.xpi"

func paths() (location, error) {
	home, e := os.UserCacheDir()
	if e != nil || !filepath.IsAbs(home) || strings.HasPrefix(home, "\\\\") {
		return location{}, invalid
	}
	base := filepath.Join(home, "AltNet", "Desktop")
	return location{base, filepath.Join(base, "app")}, nil
}

func dialog(message string, flags uintptr) bool {
	proc := syscall.NewLazyDLL("user32.dll").NewProc("MessageBoxW")
	title, _ := syscall.UTF16PtrFromString("AltNet")
	body, _ := syscall.UTF16PtrFromString(message)
	r, _, _ := proc.Call(0, uintptr(unsafe.Pointer(body)), uintptr(unsafe.Pointer(title)), flags)
	return r == 1
}
func confirm() bool {
	return dialog("Установить, обновить или восстановить AltNet для текущего пользователя?\n\nЗакройте AltNet перед продолжением. Настройки Tor хранятся отдельно от программы. Системные маршруты Windows не меняются.", 0x21)
}
func showError(e error) {
	dialog("Не удалось выполнить операцию.\n"+e.Error(), 0x10)
}
func installedNotice() {
	dialog("AltNet установлен. Откройте AltNet в меню «Пуск».", 0x40)
}
func legacy(string) bool   { return false }
func syncDir(string) error { return nil }
func canInstall() error    { return nil }
func lock(l location) (func(), error) {
	p, e := syscall.UTF16PtrFromString(filepath.Join(l.base, "setup.lock"))
	if e != nil {
		return nil, e
	}
	h, e := syscall.CreateFile(p, syscall.GENERIC_READ|syscall.GENERIC_WRITE, 0, nil, syscall.OPEN_ALWAYS, syscall.FILE_ATTRIBUTE_NORMAL, 0)
	if e != nil {
		return nil, errors.New("закройте AltNet и дождитесь завершения установки")
	}
	return func() { syscall.CloseHandle(h) }, nil
}
func profile(l location) string { return filepath.Join(l.base, "data", "profile") }
func idle(l location) error {
	path := filepath.Join(profile(l), "parent.lock")
	if !present(path) {
		return nil
	}
	p, e := syscall.UTF16PtrFromString(path)
	if e != nil {
		return e
	}
	h, e := syscall.CreateFile(p, syscall.GENERIC_READ, 0, nil, syscall.OPEN_EXISTING, syscall.FILE_ATTRIBUTE_NORMAL, 0)
	if e != nil {
		return errors.New("закройте AltNet")
	}
	return syscall.CloseHandle(h)
}
func health(l location) error {
	for _, file := range []string{"firefox.exe", "TorBrowser/Tor/tor.exe", "TorBrowser/Tor/PluggableTransports/lyrebird.exe", "altnet-mail/tor.exe", "altnet-mail/python.exe", "TorBrowser/Data/Browser/profile.default/extensions/" + ns} {
		if !present(filepath.Join(l.app, "Browser", file)) {
			return invalid
		}
	}
	return nil
}
func reuse(l location, r Release) error { return network(l, r) }

// Привязка только к профилю AltNet. Личные профили Firefox, Tor Browser и Edge не ищем.
func prepareProfile(l location, r Release) error {
	data := filepath.Join(l.base, "data")
	tor := filepath.Join(data, "Tor")
	ext := filepath.Join(profile(l), "extensions")
	for _, dir := range []string{data, tor, profile(l), ext} {
		if e := os.MkdirAll(dir, 0700); e != nil {
			return e
		}
		if e := directory(dir); e != nil {
			return e
		}
	}
	name := "Browser/TorBrowser/Data/Browser/profile.default/extensions/" + ns
	dest := filepath.Join(ext, ns)
	if !present(dest) {
		src, e := os.Open(filepath.Join(l.app, name))
		if e != nil {
			return e
		}
		defer src.Close()
		tmp, e := os.MkdirTemp(data, ".noscript-")
		if e != nil {
			return e
		}
		defer os.RemoveAll(tmp)
		path := filepath.Join(tmp, ns)
		if e = emit(path, src, r.Files[name]); e != nil {
			return e
		}
		if e = os.Rename(path, dest); e != nil {
			return e
		}
	}
	prefs := filepath.Join(profile(l), "user.js")
	if !present(prefs) {
		s := "user_pref(\"network.proxy.socks_remote_dns\", true);\nuser_pref(\"network.proxy.failover_direct\", false);\n"
		for key, sub := range map[string]string{"torrc": "torrc", "tordatadir": "", "toronionauthdir": "onion-auth"} {
			value, _ := json.Marshal(filepath.Join(tor, sub))
			s += fmt.Sprintf("user_pref(\"extensions.torlauncher.%s_path\", %s);\n", key, value)
		}
		if e := store(prefs, []byte(s)); e != nil {
			return e
		}
	}
	return nil
}
func network(l location, r Release) error {
	if e := health(l); e != nil {
		return e
	}
	if e := prepareProfile(l, r); e != nil {
		return e
	}
	menu := os.Getenv("APPDATA")
	if !filepath.IsAbs(menu) {
		return invalid
	}
	menu = filepath.Join(menu, "Microsoft", "Windows", "Start Menu", "Programs")
	if e := os.MkdirAll(menu, 0700); e != nil {
		return e
	}
	exe := filepath.Join(l.base, launcher)
	self, e := os.Executable()
	if e != nil {
		return e
	}
	if !strings.EqualFold(self, exe) {
		src, e := os.ReadFile(filepath.Join(l.app, launcher))
		if e != nil {
			return e
		}
		if e = store(exe, src); e != nil {
			return e
		}
	}
	// Ни один путь пользователя не интерполируется в команду.
	powershell := filepath.Join(os.Getenv("SystemRoot"), "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
	cmd := exec.Command(powershell, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
		"$ErrorActionPreference='Stop'; $s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:ALT_LINK); $s.TargetPath=$env:ALT_EXE; $s.WorkingDirectory=$env:ALT_BASE; $s.IconLocation=$env:ALT_ICON; $s.Save()")
	cmd.Env = append(os.Environ(), "ALT_LINK="+filepath.Join(menu, "AltNet.lnk"), "ALT_EXE="+exe, "ALT_BASE="+l.base, "ALT_ICON="+filepath.Join(l.app, "Browser", "firefox.exe"))
	cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true}
	return cmd.Run()
}

func start(l location) error {
	unlock, e := lock(l)
	if e != nil {
		return e
	}
	defer unlock()
	if e = l.recover(); e != nil {
		return e
	}
	p := newPolicy()
	r, e := l.checkPolicy(p)
	if e != nil {
		return fmt.Errorf("запуск остановлен. Файлы программы изменились. Проверьте политики безопасности компьютера. Если после восстановления ошибка повторится, не отключайте антивирус и не используйте этот пакет для работы: %w", e)
	}
	if e = health(l); e != nil {
		return e
	}
	if e = consentRoots(l, p); e != nil {
		return e
	}
	if e = prepareProfile(l, r); e != nil {
		return e
	}
	exe := filepath.Join(l.app, "Browser", "firefox.exe")
	cmd := exec.Command(exe, "-no-remote", "-profile", profile(l), "about:altnet")
	cmd.Dir = filepath.Dir(exe)
	for _, env := range os.Environ() {
		name := strings.ToUpper(strings.SplitN(env, "=", 2)[0])
		if strings.HasPrefix(name, "TOR_") || strings.HasPrefix(name, "TORBROWSER_") || strings.HasPrefix(name, "MARIONETTE") || strings.HasPrefix(name, "MOZ_") {
			continue
		}
		cmd.Env = append(cmd.Env, env)
	}
	cmd.Env = append(cmd.Env, "MOZ_PURGE_CACHES=1")
	return cmd.Run()
}
