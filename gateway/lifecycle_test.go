package main

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"sync/atomic"
	"testing"
	"time"
)

func resetDelivery(t *testing.T) {
	oldDir, oldURL, timeout := dir, control, client.Timeout
	dir = t.TempDir()
	t.Cleanup(func() {
		dir, control, client.Timeout = oldDir, oldURL, timeout
		testReceipts = newDeliveryQueue()
		backlog.Store(0)
	})
}
func TestIntentRecovery(t *testing.T) {
	resetDelivery(t)
	var cancelled, reported atomic.Int64
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/cancel-reservation":
			cancelled.Add(1)
		case "/usage":
			reported.Add(1)
		default:
			t.Error(r.URL.Path)
		}
	}))
	defer srv.Close()
	control = srv.URL + "/"
	if save(Event{ID: "early", Project: 1}, ".reserving") != nil || save(Event{ID: "late", Project: 1, Outcome: "UNKNOWN"}, ".started") != nil {
		t.Fatal("save")
	}
	replay()
	if cancelled.Load()+reported.Load() != 0 {
		t.Fatal("干扰在途请求")
	}
	if recoverEvents() != nil {
		t.Fatal("recover")
	}
	replay()
	replay()
	if cancelled.Load() != 1 || reported.Load() != 1 || backlog.Load() != 0 {
		t.Fatal("恢复路径错误")
	}
}

func TestLostReservation(t *testing.T) {
	resetDelivery(t)
	var grants, cancels atomic.Int64
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		io.Copy(io.Discard, r.Body)
		switch r.URL.Path {
		case "/reserve":
			grants.Add(1)
			conn, _, _ := w.(http.Hijacker).Hijack()
			conn.Close()
		case "/cancel-reservation":
			cancels.Add(1)
		default:
			t.Error(r.URL.Path)
		}
	}))
	defer srv.Close()
	control = srv.URL + "/"
	life := requestLife{event: &Event{ID: "test", Project: 1}}
	w := httptest.NewRecorder()
	if life.admit(w, Rules{Project: 1, Strict: true}, Chat{}, Route{Provider: "mock"}) || w.Code != 503 {
		t.Fatal("误放行")
	}
	life.abandon()
	replay()
	replay()
	if grants.Load() != 1 || cancels.Load() != 1 || backlog.Load() != 0 {
		t.Fatal("取消未交付")
	}
}

func TestTimeoutReplay(t *testing.T) {
	resetDelivery(t)
	var later, active, peak atomic.Int64
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		n := active.Add(1)
		defer active.Add(-1)
		for p := peak.Load(); p < n && !peak.CompareAndSwap(p, n); p = peak.Load() {
		}
		var e Event
		if err := json.NewDecoder(r.Body).Decode(&e); err != nil {
			t.Error(err)
		}
		if e.ID == "a" {
			time.Sleep(250 * time.Millisecond)
			return
		}
		later.Add(1)
	}))
	defer srv.Close()
	control = srv.URL + "/"
	client.Timeout = 120 * time.Millisecond
	for i := 0; i < 11; i++ {
		if err := save(Event{ID: string(rune('a' + i)), Project: 1}, ".ready"); err != nil {
			t.Fatal(err)
		}
	}
	replay()
	replay()
	if later.Load() != 10 || peak.Load() > deliveryWidth || backlog.Load() != 1 {
		t.Fatal(later.Load(), peak.Load(), backlog.Load())
	}
}
func TestWhereBoundary(t *testing.T) {
	for q, want := range map[string]string{"WHERE id = 1": "SQL", "where age > 18": "SQL", "somewhere": "日常问答"} {
		if got := classify(Chat{Messages: []Message{{Content: q}}}); got != want {
			t.Error(got)
		}
	}
}

func TestMissedWake(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	done := make(chan struct{})
	wake := make(chan struct{}, 1)
	var loads atomic.Int64
	go func() {
		defer close(done)
		refreshLoop(ctx, wake, func() {
			if loads.Add(1) == 3 {
				cancel()
			}
		}, 80*time.Millisecond)
	}()
	wake <- struct{}{}
	select {
	case <-done:
	case <-time.After(2 * time.Second):
		t.Fatal("丢通知未回源")
	}
}

// 从 HTTP 入口到模拟供应商验证两种断线，调用次数直接由对端统计。
func TestDispatchBoundary(t *testing.T) {
	for _, lost := range []bool{true, false} {
		t.Run(map[bool]string{true: "预留断线", false: "模型断线"}[lost], func(t *testing.T) {
			resetDelivery(t)
			oldPool, oldURL, oldSnapshot := pool, urls[0], current.Load()
			defer func() { pool = oldPool; urls[0] = oldURL; current.Store(oldSnapshot) }()
			fixture(t, "mock", "mock-chat")
			s := current.Load()
			s.Rules = []Rules{{Project: 1, Generation: 1, Strict: true, Parallel: 4, RPM: 60, TPM: 2000, A: 1, Strategy: "round"}}
			s.buildIndexes()
			pool = newPool()
			pool.health(0, true)
			var grants, cancels, calls, receipts atomic.Int64
			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				io.Copy(io.Discard, r.Body)
				switch r.URL.Path {
				case "/reserve":
					grants.Add(1)
					if !lost {
						return
					}
				case "/model":
					calls.Add(1)
				case "/cancel-reservation":
					cancels.Add(1)
					return
				case "/usage":
					receipts.Add(1)
					return
				default:
					t.Errorf("非预期调用 %s", r.URL.Path)
					return
				}
				conn, _, _ := w.(http.Hijacker).Hijack()
				conn.Close()
			}))
			defer srv.Close()
			control = srv.URL + "/"
			urls[0] = srv.URL + "/model"
			response := simulate(false)
			replay()
			replay()
			if grants.Load() != 1 || backlog.Load() != 0 {
				t.Fatal(response.Code, response.Body.String())
			}
			if lost {
				if response.Code != 503 || calls.Load() != 0 || cancels.Load() != 1 || receipts.Load() != 0 {
					t.Fatal("未正确取消")
				}
			} else if response.Code != 502 || calls.Load() != 1 || cancels.Load() != 0 || receipts.Load() != 1 {
				t.Fatal("已出站请求错误重放或退款")
			}
		})
	}
}
