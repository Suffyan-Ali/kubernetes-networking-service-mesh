// Ferry is an HTTP backend and an in-cluster client for the networking lab.
package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"strconv"
	"strings"
	"syscall"
	"time"
)

func api(release string) http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /ready", func(w http.ResponseWriter, r *http.Request) {
		fmt.Fprintln(w, "ready")
	})
	mux.HandleFunc("GET /fare", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Cache-Control", "no-store")
		w.Header().Set("X-Ferry-Release", release)
		fmt.Fprintln(w, release)
	})
	return mux
}

func classify(err error) string {
	var dns *net.DNSError
	var n net.Error
	switch {
	case errors.As(err, &dns):
		return "dns-error"
	case errors.As(err, &n) && n.Timeout():
		return "timeout"
	case errors.Is(err, syscall.ECONNRESET), errors.Is(err, io.EOF), errors.Is(err, io.ErrUnexpectedEOF):
		return "reset"
	case errors.Is(err, syscall.ECONNREFUSED):
		return "refused"
	}
	return "transport-error"
}

func once(c *http.Client, target, host, cohort string) string {
	req, err := http.NewRequest(http.MethodGet, "http://"+target+"/fare", nil)
	if err != nil {
		return "invalid"
	}
	if host != "" {
		req.Host = host
	}
	if cohort != "" {
		req.Header.Set("X-Release", cohort)
	}
	res, err := c.Do(req)
	if err != nil {
		return classify(err)
	}
	defer res.Body.Close()
	b, err := io.ReadAll(io.LimitReader(res.Body, 1024))
	if err != nil {
		return "body-error"
	}
	if res.StatusCode != http.StatusOK {
		return fmt.Sprintf("http-%d", res.StatusCode)
	}
	version := strings.TrimSpace(string(b))
	if (version != "v1" && version != "v2") || res.Header.Get("X-Ferry-Release") != version {
		return "unexpected-response"
	}
	return version
}

func sample(target, host, cohort string, count int) map[string]int {
	tr := &http.Transport{DisableKeepAlives: true}
	c := &http.Client{Transport: tr, Timeout: 3 * time.Second,
		CheckRedirect: func(_ *http.Request, _ []*http.Request) error { return http.ErrUseLastResponse }}
	results := map[string]int{}
	for i := 0; i < count; i++ {
		results[once(c, target, host, cohort)]++
	}
	return results
}

func lookup(host string) map[string]any {
	ctx, cancel := context.WithTimeout(context.Background(), 2500*time.Millisecond)
	defer cancel()
	addrs, err := net.DefaultResolver.LookupHost(ctx, host)
	if err != nil {
		return map[string]any{"result": "dns-error"}
	}
	return map[string]any{"result": "ok", "addresses": addrs}
}

func main() {
	args := os.Args[1:]
	if len(args) == 1 && args[0] == "idle" {
		for {
			time.Sleep(time.Hour)
		}
	}
	if len(args) == 2 && args[0] == "serve" && (args[1] == "v1" || args[1] == "v2") {
		s := http.Server{Addr: ":8080", Handler: api(args[1]), ReadHeaderTimeout: 3 * time.Second}
		log.Fatal(s.ListenAndServe())
	}
	if len(args) == 2 && args[0] == "lookup" {
		if err := json.NewEncoder(os.Stdout).Encode(lookup(args[1])); err != nil {
			log.Fatal(err)
		}
		return
	}
	if len(args) >= 3 && len(args) <= 5 && args[0] == "probe" {
		count, err := strconv.Atoi(args[2])
		if err != nil || count < 1 || count > 1000 {
			log.Fatal("count must be 1..1000")
		}
		extra := append(args[3:], "", "")
		if err := json.NewEncoder(os.Stdout).Encode(sample(args[1], extra[0], extra[1], count)); err != nil {
			log.Fatal(err)
		}
		return
	}
	log.Fatal("usage: ferry serve v1|v2, idle, lookup NAME, or probe HOST:PORT COUNT [HOST_HEADER [COHORT]]")
}
