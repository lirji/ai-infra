package main

import (
	"context"
	"errors"
	"fmt"
	"log"
	"net"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"os/signal"
	"sync/atomic"
	"syscall"
	"time"
)

// 入口仅转发推理与工作节点协议。失败发生在出站后时不能重放 POST。
func runIngress() {
	var nodes [2]*httputil.ReverseProxy
	var alive [2]atomic.Bool
	for i, port := range []int{19102, 19109} {
		u, _ := url.Parse(fmt.Sprintf("http://127.0.0.1:%d", port))
		p := httputil.NewSingleHostReverseProxy(u)
		p.FlushInterval = -1
		p.Transport = &http.Transport{MaxConnsPerHost: 64, IdleConnTimeout: 20 * time.Second, ResponseHeaderTimeout: 33 * time.Second}
		p.ErrorHandler = func(w http.ResponseWriter, r *http.Request, err error) {
			alive[i].Store(false)
			fail(w, 502, "gateway_outcome_unknown")
		}
		nodes[i] = p
		go func() {
			client := http.Client{Timeout: 350 * time.Millisecond}
			for {
				resp, err := client.Get(u.String() + "/ready")
				alive[i].Store(err == nil && resp.StatusCode == 204)
				if resp != nil {
					resp.Body.Close()
				}
				time.Sleep(350 * time.Millisecond)
			}
		}()
	}
	var cursor atomic.Uint64
	mux := http.NewServeMux()
	healthy := func() int {
		n := 0
		for i := range alive {
			if alive[i].Load() {
				n++
			}
		}
		return n
	}
	mux.HandleFunc("GET /metrics", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/plain; version=0.0.4")
		fmt.Fprintln(w, "nexus_healthy_gateways", healthy())
	})
	mux.HandleFunc("GET /ready", func(w http.ResponseWriter, r *http.Request) {
		n := healthy()
		if n == 0 {
			w.WriteHeader(503)
		}
		fmt.Fprintln(w, n)
	})
	route := func(w http.ResponseWriter, r *http.Request) {
		first := int(cursor.Add(1) % 2)
		for j := range 2 {
			i := (first + j) % 2
			if alive[i].Load() {
				nodes[i].ServeHTTP(w, r)
				return
			}
		}
		fail(w, 503, "no_healthy_gateway")
	}
	mux.HandleFunc("/v1/", route)
	mux.HandleFunc("/internal/batch/", route)
	server := http.Server{Addr: "127.0.0.1:19120", Handler: mux, ReadTimeout: 5 * time.Second, WriteTimeout: 40 * time.Second, IdleTimeout: 30 * time.Second}
	// 演练进程只绑定随机回环端口，生产入口地址不受环境变量覆盖。
	if os.Getenv("NEXUS_DRILL_INGRESS") == "1" {
		ln, err := net.Listen("tcp", "127.0.0.1:0")
		if err != nil {
			log.Fatal(err)
		}
		fmt.Println(ln.Addr())
		log.Fatal(server.Serve(ln))
	}
	log.Fatal(server.ListenAndServe())
}

var draining atomic.Bool
var projectQueueRejected atomic.Int64

// 先让入口探测到摘除，传播期间继续接收已选路请求。预留时间小于容器的 45 秒停止预算。
func serveGateway(server *http.Server) error {
	stop, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	done := make(chan error, 1)
	go func() { done <- server.ListenAndServe() }()
	select {
	case err := <-done:
		return err
	case <-stop.Done():
		return drainGateway(server, 1200*time.Millisecond)
	}
}

func drainGateway(server *http.Server, delay time.Duration) error {
	draining.Store(true)
	time.Sleep(delay)
	ctx, cancel := context.WithTimeout(context.Background(), 38*time.Second)
	defer cancel()
	err := server.Shutdown(ctx)
	if errors.Is(err, http.ErrServerClosed) {
		return nil
	}
	return err
}

func ready(w http.ResponseWriter, r *http.Request) {
	s := current.Load()
	if draining.Load() || s == nil || s.Until <= time.Now().Unix() {
		w.WriteHeader(503)
		return
	}
	if platform != nil {
		ctx, cancel := context.WithTimeout(r.Context(), 200*time.Millisecond)
		defer cancel()
		db := readinessPool
		if db == nil {
			db = platform
		}
		if db.Ping(ctx) != nil {
			w.WriteHeader(503)
			return
		}
	}
	w.WriteHeader(204)
}
