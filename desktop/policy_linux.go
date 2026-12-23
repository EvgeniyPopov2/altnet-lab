package main

type managedPolicy struct{}

func newPolicy() *managedPolicy                  { return nil }
func (*managedPolicy) match(string, string) bool { return false }
func (*managedPolicy) valid() bool               { return false }
