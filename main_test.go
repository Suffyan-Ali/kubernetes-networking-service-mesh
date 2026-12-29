package main

import (
	"errors"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"syscall"
	"testing"
)

func TestRelease(t *testing.T) {
	for _, v := range []string{"v1", "v2"} {
		srv := httptest.NewServer(api(v))
		result := sample(strings.TrimPrefix(srv.URL, "http://"), "", "", 7)
		srv.Close()
		if result[v] != 7 || len(result) != 1 {
			t.Fatal(result)
		}
	}
}
func TestHeadersAndStatus(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Host != "ferry.test" {
			http.NotFound(w, r)
			return
		}
		if r.Header.Get("X-Release") != "preview" {
			http.Error(w, "denied", 403)
			return
		}
		api("v2").ServeHTTP(w, r)
	}))
	defer srv.Close()
	for _, test := range []struct{ host, cohort, want string }{
		{"ferry.test", "preview", "v2"}, {"ferry.test", "", "http-403"}, {"wrong.test", "", "http-404"},
	} {
		result := sample(strings.TrimPrefix(srv.URL, "http://"), test.host, test.cohort, 1)
		if result[test.want] != 1 {
			t.Error(result)
		}
	}
}
func TestMisleadingSuccess(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("X-Ferry-Release", "v1")
		io.WriteString(w, "v2")
	}))
	defer srv.Close()
	if sample(strings.TrimPrefix(srv.URL, "http://"), "", "", 1)["unexpected-response"] != 1 {
		t.Fatal("accepted mismatched version")
	}
}
func TestFailures(t *testing.T) {
	for _, tc := range []struct {
		err  error
		want string
	}{
		{&net.DNSError{IsTimeout: true}, "dns-error"}, {syscall.ECONNREFUSED, "refused"},
		{syscall.ECONNRESET, "reset"}, {io.EOF, "reset"}, {syscall.ETIMEDOUT, "timeout"}, {errors.New("unknown"), "transport-error"},
	} {
		if got := classify(tc.err); got != tc.want {
			t.Errorf("got %s, expected %s", got, tc.want)
		}
	}
}
