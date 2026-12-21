package main

import (
	"context"
	"github.com/jackc/pgx/v5"
	"sync/atomic"
	"time"
)

var wakes, listenFailures atomic.Int64

// 独立直连订阅，不能占用事务池。失去连接期间继续按原周期核对租约。
func watchPolicy(ctx context.Context, cfg *pgx.ConnConfig, wake chan<- struct{}) {
	delay := time.Second
	for ctx.Err() == nil {
		connect, stop := context.WithTimeout(ctx, 3*time.Second)
		db, err := pgx.ConnectConfig(connect, cfg)
		if err == nil {
			_, err = db.Exec(connect, "listen nexus_snapshot")
		}
		stop()
		if err == nil {
			connectedAt := time.Now()
			for {
				// 注册成功时也拉一次，覆盖断线与重新订阅之间的窗口。
				select {
				case wake <- struct{}{}:
				default:
				}
				if _, err = db.WaitForNotification(ctx); err != nil {
					break
				}
				wakes.Add(1)
			}
			// 握手成功后立刻掉线仍需退避，稳定在线才恢复最短延迟。
			if time.Since(connectedAt) > 10*time.Second {
				delay = time.Second
			}
		}
		if db != nil {
			cleanup, cancel := context.WithTimeout(context.Background(), time.Second)
			db.Close(cleanup)
			cancel()
		}
		if ctx.Err() != nil {
			return
		}
		listenFailures.Add(1)
		select {
		case <-ctx.Done():
			return
		case <-time.After(backoff(delay)):
		}
		delay = min(delay*2, 10*time.Second)
	}
}

func syncSnapshots(ctx context.Context) {
	wake := make(chan struct{}, 1)
	if platform != nil {
		cfg := platform.Config().ConnConfig
		cfg.RuntimeParams["application_name"] = "nexus-policy-" + nodeName()
		go watchPolicy(ctx, cfg, wake)
	}
	refreshLoop(ctx, wake, refresh, 2*time.Second)
}

// 所有刷新经过同一协程，合并短时间连续通知，禁止并发发布旧快照。
func refreshLoop(ctx context.Context, wake <-chan struct{}, load func(), interval time.Duration) {
	for ctx.Err() == nil {
		load()
		delay := interval
		if s := current.Load(); s == nil || s.Until-time.Now().Unix() < 6 {
			delay = min(delay, 750*time.Millisecond)
		}
		select {
		case <-ctx.Done():
			return
		case <-time.After(backoff(delay)):
		case <-wake:
			select {
			case <-ctx.Done():
				return
			case <-time.After(40 * time.Millisecond):
			}
		}
	}
}
