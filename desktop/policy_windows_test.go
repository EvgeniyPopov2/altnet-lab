package main

import (
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestExactEnterpriseRootsPolicy(t *testing.T) {
	id := "12345678_abcd_1234_5678_aabbccddeeff"
	cfg := "kl_config_" + id + ".cfg"
	js := "kl_prefs_" + id + ".js"
	cn := "Browser/" + cfg
	jn := "Browser/defaults/pref/" + js
	c := "// " + cfg + "\r\nlockPref(\"security.enterprise_roots.enabled\", true);\r\n"
	j := "// " + js + "\r\npref(\"general.config.obscure_value\", 0);\r\npref(\"general.config.filename\", \"" + cfg + "\");\r\n"
	for _, tc := range []struct {
		name, cfg, js, cn, jn, signer string
		ok                            bool
	}{
		{"exact", c, j, cn, jn, "signed", true},
		{"no service", c, j, cn, jn, "", false},
		{"error", c, j, cn, jn, "error", false},
		{"extra script", c + "// more", j, cn, jn, "signed", false},
		{"pref", c, strings.ReplaceAll(j, "0);", "1);"), cn, jn, "signed", false},
		{"disabled", strings.Replace(c, "true", "false", 1), j, cn, jn, "signed", false},
		{"path", c, j, "Browser/defaults/" + cfg, jn, "signed", false},
		{"mismatch", c, strings.ReplaceAll(j, "abcd", "aaaa"), cn, strings.ReplaceAll(jn, "abcd", "aaaa"), "signed", false},
		{"missing", c, "", cn, jn, "signed", false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			p := &managedPolicy{identify: func() (string, error) {
				if tc.signer == "error" {
					return "", errors.New("timeout")
				}
				return tc.signer, nil
			}}
			dir := t.TempDir()
			add := func(name, b string) bool {
				path := filepath.Join(dir, filepath.Base(name))
				must(t, os.WriteFile(path, []byte(b), 0600))
				return p.match(path, name)
			}
			ok := add(tc.cn, tc.cfg) && (tc.js == "" || add(tc.jn, tc.js)) && p.valid()
			if ok != tc.ok {
				t.Fatal("policy decision", ok)
			}
			if ok && add(cn, c) {
				t.Fatal("duplicate")
			}
		})
	}
}
