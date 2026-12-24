package main

import (
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
)

func run() error {
	self, e := os.Executable()
	if e != nil {
		return e
	}
	l, e := paths()
	if e != nil {
		return e
	}
	args := os.Args[1:]
	installed := strings.EqualFold(filepath.Clean(self), filepath.Join(l.app, launcher)) || strings.EqualFold(filepath.Clean(self), filepath.Join(l.base, launcher))
	if installed && len(args) == 1 && args[0] == "desktop-air" {
		if err := verifyAir(l); err != nil {
			return err
		}
		return desktopAir(l, os.Stdin, os.Stdout)
	}
	if installed && len(args) == 1 && args[0] == "fast-session" {
		return sessionCommand(l)
	}
	if len(args) == 0 && installed {
		return start(l)
	}
	if len(args) == 1 && args[0] == "check" {
		r, e := l.check()
		if e != nil {
			return e
		}
		if e = health(l); e != nil {
			return e
		}
		fmt.Println("AltNet", r.Build, "проверка пройдена")
		return nil
	}
	if len(args) == 1 && args[0] == "verify" && !installed {
		f, e := os.Open(self)
		if e != nil {
			return e
		}
		defer f.Close()
		r, _, e := inspect(f)
		if e == nil {
			fmt.Println("Выпуск", r.Build, "проверен")
		}
		return e
	}
	packagePath, configure := self, network
	switch {
	case len(args) == 0:
		if !confirm() {
			return nil
		}
	case len(args) == 1 && args[0] == "install":
	case len(args) == 1 && args[0] == "--reuse-network":
		configure = reuse
	case len(args) == 2 && (args[0] == "update" || args[0] == "repair"):
		packagePath = args[1]
	case installed && len(args) == 1 && filepath.IsAbs(args[0]):
		if !confirm() {
			return nil
		}
		packagePath = args[0]
	default:
		return errors.New("команды: install, verify, check, update ФАЙЛ, repair ФАЙЛ")
	}
	if e = canInstall(); e != nil {
		return e
	}
	if e = l.install(packagePath, configure); e != nil {
		return e
	}
	if len(args) == 0 || installed && len(args) == 1 {
		installedNotice()
	}
	return nil
}

func main() {
	if e := run(); e != nil {
		fmt.Fprintln(os.Stderr, "AltNet:", e)
		if len(os.Args) == 1 {
			showError(e)
		}
		os.Exit(1)
	}
}
