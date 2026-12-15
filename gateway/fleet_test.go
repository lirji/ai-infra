package main

import (
	"context"
	"testing"
	"time"
)

func TestPrefixWithBackpressure(t *testing.T) {
	p := newPool()
	for i := 0; i < 3; i++ {
		p.health(i, true)
	}
	c := Chat{Model: alias, Messages: []Message{{"user", "shared text"}}}
	r := Rules{Project: 1, A: 1, B: 1, C: 1, Strategy: "prefix"}
	first, done := p.pick(r, c)
	done(true)
	next, release := p.pick(r, c)
	if next != first {
		t.Fatal("missing affinity")
	}
	other, end := p.pick(r, c)
	if other == first {
		t.Fatal("overloaded replica")
	}
	release(true)
	end(false)
	p.health(first, false)
	fresh, end := p.pick(r, c)
	defer end(false)
	if fresh == first {
		t.Fatal("offline replica")
	}
	r.Project = 2
	_, end = p.pick(r, c)
	end(true)
	if len(p.cache) != 2 {
		t.Fatal("prefix scope")
	}
}
func TestRoundRobinAdmission(t *testing.T) {
	var g scheduler
	for range 8 {
		if !g.enter(context.Background(), 1) {
			t.Fatal("unexpected limit")
		}
	}
	out := make(chan int, 2)
	for _, project := range []int{1, 2} {
		go func() {
			if g.enter(context.Background(), project) {
				out <- project
			}
		}()
		deadline := time.Now().Add(80 * time.Millisecond)
		for {
			g.Lock()
			n := len(g.pending)
			g.Unlock()
			if n == project {
				break
			}
			if time.Now().After(deadline) {
				t.Fatal("queue")
			}
			time.Sleep(time.Millisecond)
		}
	}
	g.release()
	select {
	case who := <-out:
		if who != 2 {
			t.Fatal("starvation")
		}
	case <-time.After(time.Second):
		t.Fatal("timeout")
	}
	g.release()
	select {
	case who := <-out:
		if who != 1 {
			t.Fatal("turn")
		}
	case <-time.After(time.Second):
		t.Fatal("timeout")
	}
}

func TestThreeProjectsRotate(t *testing.T) {
	g := scheduler{active: 8}
	for _, p := range []int{1, 1, 2, 2, 3, 3} {
		g.pending = append(g.pending, &ticket{project: p, ready: make(chan struct{})})
	}
	for _, want := range []int{1, 2, 3, 1, 2, 3} {
		g.release()
		if g.last != want {
			t.Fatalf("want %d got %d", want, g.last)
		}
	}
}

func TestPrefixCapacity(t *testing.T) {
	p := newPool()
	p.health(0, true)
	r := Rules{Project: 1, A: 1, Strategy: "prefix"}
	c := Chat{Model: alias, Messages: []Message{{"user", "hot"}}}
	_, done := p.pick(r, c)
	done(true)
	for i := 1; i < 1024; i++ {
		p.cache[[32]byte{byte(i), byte(i >> 8)}] = affinity{0, time.Now().Add(time.Minute)}
	}
	_, done = p.pick(r, c)
	done(true)
	if len(p.cache) != 1024 {
		t.Fatal("更新热点不应清空前缀")
	}
	c.Messages[0].Content = "new"
	_, done = p.pick(r, c)
	done(true)
	if len(p.cache) != 1024 {
		t.Fatal("新前缀应只替换一个旧键")
	}
}
