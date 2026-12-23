package main

import (
	"context"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strings"
	"syscall"
	"time"

	"golang.org/x/sys/windows"
)

// Допускаем единственную декларативную пару. Никакой интерпретации JS,
// пробельной нормализации, масок исключений или доверия к хэшу с диска.
type managedPolicy struct {
	id       string
	flags    uint8
	signer   string
	identify func() (string, error)
}

func newPolicy() *managedPolicy { return &managedPolicy{identify: activeScanner} }

var avName = regexp.MustCompile("^(Browser/kl_config_|Browser/defaults/pref/kl_prefs_)([a-f0-9]{8}_[a-f0-9]{4}_[a-f0-9]{4}_[a-f0-9]{4}_[a-f0-9]{12})([.](?:cfg|js))$")

func (p *managedPolicy) match(path, name string) bool {
	m := avName.FindStringSubmatch(name)
	if m == nil || p.id != "" && p.id != m[2] {
		return false
	}
	cfg := "kl_config_" + m[2] + ".cfg"
	js := "kl_prefs_" + m[2] + ".js"
	var expected string
	var flag uint8
	switch name {
	case "Browser/" + cfg:
		expected = "// " + cfg + "\r\nlockPref(\"security.enterprise_roots.enabled\", true);\r\n"
		flag = 1
	case "Browser/defaults/pref/" + js:
		expected = "// " + js + "\r\npref(\"general.config.obscure_value\", 0);\r\npref(\"general.config.filename\", \"" + cfg + "\");\r\n"
		flag = 2
	default:
		return false
	}
	info, err := os.Lstat(path)
	if err != nil || !info.Mode().IsRegular() || info.Size() != int64(len(expected)) || p.flags&flag != 0 {
		return false
	}
	b, err := os.ReadFile(path)
	if err != nil || string(b) != expected {
		return false
	}
	p.id = m[2]
	p.flags |= flag
	return true
}
func (p *managedPolicy) valid() bool {
	if p.flags == 0 {
		return true
	}
	if p.flags != 3 {
		return false
	}
	signer, err := p.identify()
	if err != nil || signer == "" {
		return false
	}
	p.signer = signer
	return true
}

const scannerQuery = `$ErrorActionPreference='Stop'
$services=@(Get-CimInstance Win32_Service -Filter "Name LIKE 'AVP%'" | Where-Object { $_.Name -cmatch '^AVP[0-9]+\.[0-9]+$' -and $_.State -eq 'Running' -and $_.ProcessId -gt 0 })
if(!$services.Count){'absent';exit 0}
if($services.Count -ne 1 -or $services[0].PathName -notmatch '^"([^"]+\\avp\.exe)"(?:\s+-r)?$'){exit 1}
$f=$Matches[1]
$dir=[Environment]::GetFolderPath('ProgramFilesX86')
if(!$f.StartsWith(($dir+'\Kaspersky Lab\'),[StringComparison]::OrdinalIgnoreCase) -or [IO.Path]::GetFullPath($f) -ne $f){exit 1}
$s=Get-AuthenticodeSignature -LiteralPath $f
if($s.Status -ne 'Valid' -or $s.SignerCertificate.GetNameInfo('SimpleName',$false) -cne 'Kaspersky Labs GmbH'){exit 1}
$s.SignerCertificate.Thumbprint`

func activeScanner() (string, error) {
	ctx, cancel := context.WithTimeout(context.Background(), 12*time.Second)
	defer cancel()
	system, err := windows.GetSystemDirectory()
	if err != nil {
		return "", err
	}
	shell := filepath.Join(system, "WindowsPowerShell", "v1.0", "powershell.exe")
	cmd := exec.CommandContext(ctx, shell, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", scannerQuery)
	// Изолируем системные модули Windows PowerShell от путей PowerShell 7
	// и пользовательских модулей с совпадающими именами.
	cmd.Dir = system
	cmd.Env = append(os.Environ(), "PSModulePath="+filepath.Join(filepath.Dir(shell), "Modules"))
	cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true}
	result, e := cmd.Output()
	id := strings.TrimSpace(string(result))
	if e == nil && id == "absent" {
		return "", nil
	}
	if e != nil || !regexp.MustCompile("^[A-F0-9]{40}$").MatchString(id) {
		return "", errors.New("не удалось подтвердить подпись службы Kaspersky")
	}
	return id, nil
}

func consentRoots(l location, p *managedPolicy) error {
	signer := p.signer
	if signer == "" {
		// Проверяем до первого запуска Gecko, когда файлов политики ещё нет.
		var err error
		signer, err = p.identify()
		if err != nil {
			return err
		}
	}
	if signer == "" {
		return nil
	}
	path := filepath.Join(l.base, "data", "windows-trust-notice")
	accepted := fmt.Sprintf("windows-roots-v1:%s\n", signer)
	if b, err := readSmall(path); err == nil && string(b) == accepted {
		return nil
	}
	if !dialog("На этом компьютере работает Kaspersky. Браузер может доверять системным сертификатам Windows. Это позволяет локальной защите проверять содержимое HTTPS, в том числе при работе через Tor.\n\nAltNet не отключает проверку сертификатов и защиту компьютера. Продолжить с этой политикой?", 0x131) {
		return errors.New("запуск отменён")
	}
	if err := directory(filepath.Dir(path)); err != nil {
		return err
	}
	return store(path, []byte(accepted))
}
