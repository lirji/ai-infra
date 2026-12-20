package main

import (
	"net/http"
	"os"
	"path/filepath"
)

// 仅由请求协程推进。磁盘状态决定崩溃后允许执行的唯一动作。
type requestLife struct {
	event   *Event
	pending bool
}

func (l *requestLife) admit(w http.ResponseWriter, rules Rules, c Chat, route Route) bool {
	if l.pending {
		return true
	}
	if backlog.Load() > 10000 {
		fail(w, 503, errStorageUnavailable)
		return false
	}
	if !rules.Strict && route.Provider != "openai" {
		return true
	}
	e := l.event
	if save(*e, ".reserving") != nil {
		storeErrors.Add(1)
		fail(w, 503, errStorageUnavailable)
		return false
	}
	l.pending = true
	status := reserve(rules, c, route, e.ID, e.Parent, e.Key)
	switch status {
	case 200:
		return true
	case 429:
		// 明确拒绝没有新增预留，不能取消同号的其他已受理请求。
		l.pending = false
		if os.Remove(filepath.Join(dir, e.ID+".reserving")) != nil {
			storeErrors.Add(1)
		}
		quotaDenied.Add(1)
		fail(w, 429, errQuotaExhausted)
	default:
		fail(w, 503, errQuotaUnavailable)
	}
	return false
}

// 原子改名后即使目录同步失败也禁止撤销。此后只能补报用量。
func (l *requestLife) dispatch() error {
	if !l.pending {
		return save(*l.event, ".started")
	}
	if err := moveEvent(l.event.ID, ".reserving", ".started"); err != nil {
		return err
	}
	l.pending = false
	return syncEvents()
}

// 包含向量命中、网络超时和出站准备失败。后台只重试控制面取消。
func (l *requestLife) abandon() {
	if l.pending {
		if moveEvent(l.event.ID, ".reserving", ".cancel") != nil || syncEvents() != nil {
			releaseErrors.Add(1)
		}
	}
}

func moveEvent(id, from, to string) error {
	return os.Rename(filepath.Join(dir, id+from), filepath.Join(dir, id+to))
}
