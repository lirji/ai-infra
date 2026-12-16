package main

import (
	"context"
	"errors"
	"golang.org/x/sync/singleflight"
	"io"
	"sync/atomic"
	"syscall"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

// 就绪检查单独保留一个连接，避免业务排队使两台网关同时被摘除。
var readinessPool *pgxpool.Pool

func probePool(pool *pgxpool.Pool) (*pgxpool.Pool, error) {
	cfg := pool.Config()
	cfg.MaxConns = 1
	cfg.MinConns = 1
	cfg.ConnConfig.RuntimeParams["application_name"] = "nexus-readiness-" + nodeName()
	return pgxpool.NewWithConfig(context.Background(), cfg)
}

const maxSlots = 8

// 零值用于未启用共享调度的网关，保留原有上限。调用方持有调度锁。
func (g *scheduler) capacityLocked() int {
	if g.limit == 0 {
		return maxSlots
	}
	return g.limit
}

// 连续两次池满或获取超时触发减半，连续五次平稳才恢复一个名额。
// 不取消在途请求，释放时自然收敛，避免重发已计费的模型请求。
func (g *scheduler) adjust(full, canceled bool) {
	g.Lock()
	defer g.Unlock()
	if full || canceled {
		g.stable = 0
		g.pressure++
		if canceled || g.pressure >= 2 {
			g.limit = max(2, g.capacityLocked()/2)
			g.pressure = 0
		}
		return
	}
	g.pressure = 0
	g.stable++
	if g.stable >= 5 {
		g.limit = min(maxSlots, g.capacityLocked()+1)
		if g.active < g.limit && len(g.pending) > 0 {
			g.wakeLocked()
		}
		g.stable = 0
	}
}

// 秒末可能已空闲。至少两次等待且均值达到取连接预算约七分之一，才计为压力。
// 排除单次冷建连，仍须连续两个采样窗口才收缩。
func slowAcquires(count int64, wait time.Duration) bool {
	return count >= 2 && wait/time.Duration(count) >= 50*time.Millisecond
}

func (g *scheduler) observePool(pool *pgxpool.Pool) {
	previous := pool.Stat()
	ticker := time.NewTicker(time.Second)
	defer ticker.Stop()
	for range ticker.C {
		stats := pool.Stat()
		slow := slowAcquires(stats.EmptyAcquireCount()-previous.EmptyAcquireCount(), stats.EmptyAcquireWaitTime()-previous.EmptyAcquireWaitTime())
		high := downstreamPressure(headerSamples.Swap(0), slowHeaders.Swap(0))
		if high {
			headerPressure.Add(1)
		}
		g.adjust(high || slow || stats.AcquiredConns() >= stats.MaxConns(), stats.CanceledAcquireCount() > previous.CanceledAcquireCount())
		previous = stats
	}
}

func (g *scheduler) capacity() int {
	g.Lock()
	defer g.Unlock()
	return g.capacityLocked()
}

// 入口、容器与运维探针共享同一次在途查询。完成后立即丢弃结果，不用历史成功掩盖故障。
var readinessChecks singleflight.Group
var readinessRetries, readinessTimeouts atomic.Int64

func checkReadiness(db interface{ Ping(context.Context) error }) error {
	_, err, _ := readinessChecks.Do("database", func() (any, error) {
		ctx, cancel := context.WithTimeout(context.Background(), 500*time.Millisecond)
		defer cancel()
		err := db.Ping(ctx)
		// 只对已断开的连接重新获取一次，超时和明确的数据库拒绝不重试。
		if ctx.Err() == nil && (errors.Is(err, io.EOF) || errors.Is(err, syscall.ECONNRESET) || errors.Is(err, syscall.EPIPE)) {
			readinessRetries.Add(1)
			err = db.Ping(ctx)
		}
		if err != nil {
			readinessFailures.Add(1)
			if errors.Is(err, context.DeadlineExceeded) || ctx.Err() != nil {
				readinessTimeouts.Add(1)
			}
		}
		return nil, err
	})
	return err
}
