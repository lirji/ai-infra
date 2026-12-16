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

// 只在正式节点缺席时启用预热副本。正常期间保持 A/B 原有轮转和就绪数协议。
func servingNodes(up [3]bool) []int {
	active := make([]int, 0, 2)
	for i, healthy := range up {
		if healthy {
			active = append(active, i)
		}
		if len(active) == 2 {
			break
		}
	}
	return active
}

// 故障即摘流，恢复须连续两次通过。转发失败会清空探测进度，单次滞后的成功不能恢复接流。
type recoveryGate struct {
	streak   atomic.Uint32
	isolated atomic.Uint64
}

func (g *recoveryGate) observe(ok bool) {
	if !ok {
		if g.streak.Swap(0) == 2 {
			g.isolated.Add(1)
		}
		return
	}
	// 每个节点只有一个探测协程，若转发错误同时摘流，丢弃本次成功。
	n := g.streak.Load()
	if n < 2 {
		g.streak.CompareAndSwap(n, n+1)
	}
}

func (g *recoveryGate) ready() bool { return g.streak.Load() == 2 }

// 入口仅转发推理与工作节点协议。失败发生在出站后时不能重放 POST。
func runIngress() {
	var nodes [3]*httputil.ReverseProxy
	var alive [3]recoveryGate
	ports := []int{19102, 19109}
	if os.Getenv("NEXUS_ROLLING_INGRESS") == "1" {
		ports = append(ports, 19138)
	}
	for i, port := range ports {
		u, _ := url.Parse(fmt.Sprintf("http://127.0.0.1:%d", port))
		p := httputil.NewSingleHostReverseProxy(u)
		p.FlushInterval = -1
		p.Transport = &http.Transport{MaxConnsPerHost: 64, IdleConnTimeout: 20 * time.Second, ResponseHeaderTimeout: 33 * time.Second}
		p.ErrorHandler = func(w http.ResponseWriter, r *http.Request, err error) {
			// 客户端主动断开不能使整台网关下线。真正的上游故障立即摘流。
			if r.Context().Err() == nil {
				alive[i].observe(false)
			}
			fail(w, 502, "gateway_outcome_unknown")
		}
		nodes[i] = p
		go func() {
			// 错开 A/B/C，给独立主库探测留 250ms 传输余量。探测间隔加超时仍短于摘流等待。
			time.Sleep(time.Duration(i) * 110 * time.Millisecond)
			client := http.Client{Timeout: 750 * time.Millisecond, CheckRedirect: noRedirect}
			for {
				resp, err := client.Get(u.String() + "/ready")
				alive[i].observe(err == nil && resp.StatusCode == 204 && (i != 2 || resp.Header.Get("X-Nexus-Spare") == "ready"))
				if resp != nil {
					resp.Body.Close()
				}
				time.Sleep(350 * time.Millisecond)
			}
		}()
	}
	var cursor, spareRoutes atomic.Uint64
	mux := http.NewServeMux()
	status := func() [3]bool {
		return [3]bool{alive[0].ready(), alive[1].ready(), alive[2].ready()}
	}
	mux.HandleFunc("GET /metrics", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/plain; version=0.0.4")
		up := status()
		for i := range ports {
			fmt.Fprintf(w, "nexus_gateway_isolations_total{node=\"%c\"} %d\n", 'A'+i, alive[i].isolated.Load())
		}
		fmt.Fprintln(w, "nexus_healthy_gateways", len(servingNodes(up)))
		fmt.Fprintln(w, "nexus_gateway_spare_routed_total", spareRoutes.Load())
		fmt.Fprintf(w, "nexus_gateway_spare_ready %d\nnexus_gateway_spare_serving %d\n", boolNumber(up[2]), boolNumber(up[2] && (!up[0] || !up[1])))
	})
	mux.HandleFunc("GET /ready", func(w http.ResponseWriter, r *http.Request) {
		n := len(servingNodes(status()))
		if n == 0 {
			w.WriteHeader(503)
		}
		fmt.Fprintln(w, n)
	})
	route := func(w http.ResponseWriter, r *http.Request) {
		active := servingNodes(status())
		if len(active) > 0 {
			i := active[cursor.Add(1)%uint64(len(active))]
			if i == 2 {
				spareRoutes.Add(1)
			}
			nodes[i].ServeHTTP(w, r)
			return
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

func boolNumber(v bool) int {
	if v {
		return 1
	}
	return 0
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

var readinessFailures atomic.Int64

func ready(w http.ResponseWriter, r *http.Request) {
	s := current.Load()
	if draining.Load() || s == nil || s.Until <= time.Now().Unix() {
		w.WriteHeader(503)
		return
	}
	if platform != nil {
		ctx, cancel := context.WithTimeout(r.Context(), 500*time.Millisecond)
		defer cancel()
		db := readinessPool
		if db == nil {
			db = platform
		}
		if db.Ping(ctx) != nil {
			readinessFailures.Add(1)
			w.WriteHeader(503)
			return
		}
	}
	if rollingSpare() {
		if onlineWorkers() < 2 || budgetOwner() {
			w.WriteHeader(503)
			return
		}
		w.Header().Set("X-Nexus-Spare", "ready")
	}
	w.WriteHeader(204)
}
