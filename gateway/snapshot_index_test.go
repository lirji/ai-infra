package main

import (
	"crypto/sha256"
	"fmt"
	"testing"
	"time"
)

func benchmarkSnapshot(n int) *Snapshot {
	s := &Snapshot{}
	for i := 1; i <= n; i++ {
		id := fmt.Sprint(i)
		s.Keys = append(s.Keys, Key{ID: id, Project: i, Digest: fmt.Sprintf("%x", sha256.Sum256([]byte(id))), Expires: time.Now().Add(time.Hour)})
		s.Routes = append(s.Routes, Route{Project: i, Revision: 1})
		s.Rules = append(s.Rules, Rules{Project: i, Parallel: 1})
	}
	return s
}

func BenchmarkResolve(b *testing.B) {
	for _, n := range []int{10, 1000, 10000} {
		b.Run(fmt.Sprint(n), func(b *testing.B) {
			s := benchmarkSnapshot(n)
			if !s.buildIndexes() {
				b.Fatal("索引失败")
			}
			header := "Bearer " + fmt.Sprint(n)
			b.ReportAllocs()
			for b.Loop() {
				k, r, ok := resolve(s, header)
				if !ok || r.Project != n || s.rules(k.Project).Parallel != 1 {
					b.Fatal("路由错误")
				}
			}
		})
	}
}

func TestSnapshotIndexes(t *testing.T) {
	s := benchmarkSnapshot(50)
	if !s.buildIndexes() {
		t.Fatal("建索引失败")
	}
	for _, h := range []string{"Bearer 51", "Bearer ", "50", "bearer 50"} {
		if _, _, ok := resolve(s, h); ok {
			t.Fatal("错误凭证")
		}
	}
	s.Keys[49].Expires = time.Now().Add(-time.Second)
	if _, _, ok := resolve(s, "Bearer 50"); ok {
		t.Fatal("过期凭证")
	}
	for _, mutate := range []func(*Snapshot){
		func(x *Snapshot) { x.Keys[1].ID = x.Keys[0].ID },
		func(x *Snapshot) { x.Keys[1].Digest = x.Keys[0].Digest },
		func(x *Snapshot) { x.Routes[1].Project = x.Routes[0].Project },
		func(x *Snapshot) { x.Rules[1].Project = x.Rules[0].Project },
	} {
		x := benchmarkSnapshot(2)
		mutate(x)
		if x.buildIndexes() {
			t.Fatal("重复标识")
		}
	}
}

// 刷新成本单独统计，避免将索引构建开销隐藏在查找基准中。
func BenchmarkBuildSnapshotIndexes(b *testing.B) {
	s := benchmarkSnapshot(10000)
	b.ReportAllocs()
	for b.Loop() {
		if !s.buildIndexes() {
			b.Fatal("快照异常")
		}
	}
}
