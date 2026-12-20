package main

import (
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"sync/atomic"
	"testing"
	"time"
)

func resetDelivery(t *testing.T) {
	oldDir, oldURL, timeout := dir, control, client.Timeout
	dir = t.TempDir()
	t.Cleanup(func() {
		dir, control, client.Timeout = oldDir, oldURL, timeout
		retries = map[string]deliveryRetry{}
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
		b, _ := io.ReadAll(r.Body)
		if string(b) == "first" {
			time.Sleep(250 * time.Millisecond)
			return
		}
		later.Add(1)
	}))
	defer srv.Close()
	control = srv.URL + "/"
	client.Timeout = 120 * time.Millisecond
	os.WriteFile(dir+"/a.ready", []byte("first"), 0600)
	for i := 0; i < 10; i++ {
		os.WriteFile(dir+"/"+string(rune('b'+i))+".ready", []byte("next"), 0600)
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
