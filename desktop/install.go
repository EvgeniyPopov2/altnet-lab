package main

import (
	"bytes"
	"errors"
	"fmt"
	"os"
	"path/filepath"
)

type location struct{ base, app string }

func present(path string) bool { _, e := os.Lstat(path); return !os.IsNotExist(e) }

func directory(path string) error {
	p, e := filepath.EvalSymlinks(path)
	if e != nil {
		return e
	}
	if filepath.Clean(p) != filepath.Clean(path) {
		return errors.New("каталог установки перенаправлен")
	}
	i, e := os.Stat(p)
	if e != nil || !i.IsDir() {
		return invalid
	}
	return nil
}

func store(path string, raw []byte) error {
	f, e := os.CreateTemp(filepath.Dir(path), ".state-")
	if e != nil {
		return e
	}
	defer os.Remove(f.Name())
	if _, e = f.Write(raw); e == nil {
		e = f.Sync()
	}
	if e = errors.Join(e, f.Close()); e != nil {
		return e
	}
	if e = os.Rename(f.Name(), path); e != nil {
		return e
	}
	return syncDir(filepath.Dir(path))
}

func (l location) check() (Release, error) {
	return l.checkPolicy(newPolicy())
}
func (l location) checkPolicy(p *managedPolicy) (Release, error) {
	r, e := verifyTree(l.app, p)
	if e != nil {
		return r, e
	}
	high, e := readSmall(filepath.Join(l.base, "accepted"))
	if e != nil {
		return r, e
	}
	local, e := readSmall(filepath.Join(l.app, receipt))
	if e != nil || !bytes.Equal(high, local) {
		return r, invalid
	}
	return r, nil
}

// После остановки между переименованиями возвращаем старое дерево.
// Не удаляем неизвестные файлы или старые установки пользователя.
func (l location) recover() error {
	path := filepath.Join(l.base, "pending")
	if !present(path) {
		return nil
	}
	txn, e := readSmall(path)
	if e != nil {
		return e
	}
	name := string(txn)
	if filepath.Base(name) != name || len(name) < 7 || name[:6] != "stage-" {
		return invalid
	}
	dir := filepath.Join(l.base, name)
	if e = directory(dir); e != nil {
		return e
	}
	old := filepath.Join(dir, "old")
	next := filepath.Join(dir, "next")
	if _, ok := l.check(); ok != nil {
		if !present(next) && present(l.app) {
			if e = os.Rename(l.app, next); e != nil {
				return e
			}
		}
		if present(old) {
			if present(l.app) {
				return invalid
			}
			if e = os.Rename(old, l.app); e != nil {
				return e
			}
		}
	}
	if e = syncDir(filepath.Dir(l.app)); e != nil {
		return e
	}
	if e = os.Remove(path); e != nil {
		return e
	}
	return syncDir(l.base)
}

func (l location) accept(r Release, raw []byte) error {
	high := filepath.Join(l.base, "accepted")
	if present(high) {
		last, e := readSmall(high)
		if e != nil {
			return e
		}
		prior, e := decode(last)
		if e != nil {
			return e
		}
		if prior.Build > r.Build || (prior.Build == r.Build && !bytes.Equal(raw, last)) {
			return errors.New("отклонён старый или другой выпуск с тем же номером")
		}
	} else if present(l.app) {
		// Прежняя установка Ubuntu имела только контрольную сумму сборки.
		if !legacy(l.app) {
			return errors.New("каталог занят или повреждена запись выпуска")
		}
	}
	return nil
}

type configure func(location, Release) error

func (l location) install(source string, setup configure) (err error) {
	f, err := os.Open(source)
	if err != nil {
		return err
	}
	defer f.Close()
	r, raw, err := inspect(f)
	if err != nil {
		return err
	}
	if err = os.MkdirAll(l.base, 0755); err != nil {
		return err
	}
	if err = directory(l.base); err != nil {
		return err
	}
	unlock, err := lock(l)
	if err != nil {
		return err
	}
	defer unlock()
	if present(l.app) {
		if err = directory(l.app); err != nil {
			return err
		}
	}
	if err = idle(l); err != nil {
		return err
	}
	if err = l.recover(); err != nil {
		return err
	}
	if err = l.accept(r, raw); err != nil {
		return err
	}
	dir, err := os.MkdirTemp(l.base, "stage-")
	if err != nil {
		return err
	}
	transient := true
	defer func() {
		if transient {
			os.RemoveAll(dir)
		}
	}()
	next := filepath.Join(dir, "next")
	old := filepath.Join(dir, "old")
	if err = os.Mkdir(next, 0755); err != nil {
		return err
	}
	if err = unpack(f, next, r, raw); err != nil {
		return err
	}
	if _, err = check(next); err != nil {
		return err
	}
	if err = idle(l); err != nil {
		return err
	}
	// Удалить после подтверждения можно только полностью проверенную старую сборку.
	_, clean := l.check()
	pending := filepath.Join(l.base, "pending")
	transient = false
	if err = store(pending, []byte(filepath.Base(dir))); err != nil {
		return err
	}
	defer func() {
		if err != nil {
			err = errors.Join(err, l.recover())
		}
	}()
	if present(l.app) {
		if err = os.Rename(l.app, old); err != nil {
			return err
		}
	}
	if err = os.Rename(next, l.app); err != nil {
		return err
	}
	if err = syncDir(filepath.Dir(l.app)); err != nil {
		return err
	}
	if err = setup(l, r); err != nil {
		return err
	}
	if _, err = check(l.app); err != nil {
		return err
	}
	if err = store(filepath.Join(l.base, "accepted"), raw); err != nil {
		return err
	}
	if err = os.Remove(pending); err != nil {
		return err
	}
	if clean == nil {
		if _, e := check(old); e == nil {
			os.RemoveAll(old)
		}
	}
	if present(old) {
		fmt.Println("Сохранена предыдущая установка:", old)
	}
	os.Remove(dir)
	fmt.Println("AltNet", r.Build, "установлен. Профили сохранены.")
	return nil
}
