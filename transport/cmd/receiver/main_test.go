package main

import (
	"fmt"
	"strings"
	"testing"
)

func TestDecodeBatch(t *testing.T) {
	tests := []struct {
		name    string
		payload string
		valid   bool
	}{
		{"valid", `{"events":[{"host":"node","source_file":"/var/log/messages","line":"test"}]}`, true},
		{"empty array", `{"events":[]}`, true},
		{"missing events", `{}`, false},
		{"null events", `{"events":null}`, false},
		{"missing line", `{"events":[{"host":"node","source_file":"/var/log/messages"}]}`, false},
		{"blank host", `{"events":[{"host":" ","source_file":"/var/log/messages","line":"test"}]}`, false},
		{"long source", fmt.Sprintf(`{"events":[{"host":"node","source_file":"%s","line":"test"}]}`, strings.Repeat("x", 4097)), false},
		{"invalid UTF-8", "{\"events\":[],\"extra\":\"\xff\"}", false},
		{"too many events", `{"events":[` + strings.Repeat(`{},`, 10000) + `{}` + `]}`, false},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			_, err := decodeBatch([]byte(tt.payload))
			if (err == nil) != tt.valid {
				t.Fatalf("decodeBatch() error = %v, valid = %v", err, tt.valid)
			}
		})
	}
}
