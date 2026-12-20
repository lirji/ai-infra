package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"sync/atomic"
	"time"
)

type Route struct {
	ContextLimit, BaseLimit                        int
	Disabled, NoStream, BaseDisabled, BaseNoStream bool
	GuardVersion, KeyRPM, ModelRPM                 int
	Privacy, AllowedModels, Preference             string
	DenyCloud, Injection, Inspect                  bool
	Automatic                                      bool
	PriceJSON, BaseJSON                            string
	Price, BasePrice                               Rate
	Project, Revision                              int
	Provider, Model                                string
	Percent, Baseline                              int
	Stable                                         string
}
type Key struct {
	ID, Digest string
	Project    int
	Expires    time.Time
}
type Snapshot struct {
	AuthEpoch, RouteEpoch string
	byDigest, byID        map[string]int
	byRoute, byRule       map[int]int
	strategies            map[int]strategy
	strategyAt            time.Time
	Version, Until        int64
	Routes                []Route
	Rules                 []Rules
	Keys                  []Key
}

// 每轮在私有快照上建索引，只保存下标。重复标识会导致授权或路由歧义，禁止发布。
func (s *Snapshot) buildIndexes() bool {
	return s.indexKeys() && s.indexRoutes()
}
func (s *Snapshot) indexKeys() bool {
	s.byDigest = make(map[string]int, len(s.Keys))
	s.byID = make(map[string]int, len(s.Keys))
	for i, k := range s.Keys {
		if k.ID == "" || k.Digest == "" || k.Project <= 0 {
			return false
		}
		s.byDigest[k.Digest] = i
		s.byID[k.ID] = i
	}
	return len(s.byDigest) == len(s.Keys) && len(s.byID) == len(s.Keys)
}
func (s *Snapshot) indexRoutes() bool {
	s.byRoute = make(map[int]int, len(s.Routes))
	for i, r := range s.Routes {
		s.byRoute[r.Project] = i
	}
	s.byRule = make(map[int]int, len(s.Rules))
	for i, r := range s.Rules {
		s.byRule[r.Project] = i
	}
	return len(s.byRoute) == len(s.Routes) && len(s.byRule) == len(s.Rules)
}

// 只缓存定位信息，排队后的二次准入仍用当前时间和当前快照重新判定。
func (s *Snapshot) target(i int, found bool) (Key, Route, bool) {
	if found {
		k := s.Keys[i]
		if j, ok := s.byRoute[k.Project]; ok && k.Expires.After(time.Now()) {
			return k, s.Routes[j].forKey(k.ID), true
		}
	}
	return Key{}, Route{}, false
}

var current atomic.Pointer[Snapshot]
var control = "http://127.0.0.1:19101/internal/v1/"
var dir = ".local/events"
var client = &http.Client{Timeout: 2 * time.Second, CheckRedirect: noRedirect}

func noRedirect(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }

// 服务通道只访问本机控制面，不转发调用方身份。
func internal(path string, body []byte, result any, parents ...string) (status int) {
	method := "GET"
	if body != nil {
		method = "POST"
	}
	target := control
	if marker := os.Getenv("NEXUS_ROLLING_FILE"); marker != "" && control == "http://127.0.0.1:19101/internal/v1/" {
		if _, err := os.Stat(marker); err == nil {
			target = "http://127.0.0.1:19141/internal/v1/"
		}
	}
	req, err := http.NewRequest(method, target+path, bytes.NewReader(body))
	if err != nil {
		return 0
	}
	if len(parents) > 0 && parents[0] != "" {
		header, end := startCall(parents[0], "control."+path)
		defer func() { end(status == 200) }()
		req.Header.Set("traceparent", header)
	}
	req.Header.Set("X-Service", os.Getenv("CONTROL_SERVICE_TOKEN"))
	req.Header.Set("Content-Type", "application/json")
	resp, err := client.Do(req)
	if err != nil {
		return 0
	}
	defer resp.Body.Close()
	if result != nil && resp.StatusCode == 200 {
		if json.NewDecoder(io.LimitReader(resp.Body, 8<<20)).Decode(result) != nil {
			return 0
		}
	}
	return resp.StatusCode
}

var snapshotErrors, strategyErrors atomic.Int64

// 只复用策略和路由版本均一致的观察结果，独立校验授权和新租约。
// 实际换模每轮核对批准批次，观察模式最多延迟三十秒看到新评测。
func reuseShadow(s, old *Snapshot, now time.Time) bool {
	if old == nil || old.Version != s.Version || old.RouteEpoch != s.RouteEpoch || len(old.strategies) == 0 || now.Sub(old.strategyAt) >= 30*time.Second || now.Before(old.strategyAt) {
		return false
	}
	for _, v := range old.strategies {
		if !v.Shadow {
			return false
		}
	}
	s.strategies = old.strategies
	s.strategyAt = old.strategyAt
	return true
}

var authReused, routesReused atomic.Int64

// null 只允许引用已验证且版本一致的分组。空数组表示清空，不能回退到旧权限。
func (s *Snapshot) assemble(old *Snapshot) bool {
	if s.Keys == nil {
		if old == nil || s.AuthEpoch == "" || old.AuthEpoch != s.AuthEpoch {
			return false
		}
		s.Keys, s.byDigest, s.byID = old.Keys, old.byDigest, old.byID
		authReused.Add(1)
	} else if !s.indexKeys() {
		return false
	}
	if s.Routes == nil || s.Rules == nil {
		if old == nil || s.RouteEpoch == "" || old.RouteEpoch != s.RouteEpoch || s.Routes != nil || s.Rules != nil {
			return false
		}
		s.Routes, s.Rules, s.byRoute, s.byRule = old.Routes, old.Rules, old.byRoute, old.byRule
		routesReused.Add(1)
		return true
	}
	for i := range s.Routes {
		r := &s.Routes[i]
		if r.Provider == "openai" && r.PriceJSON != "" {
			if json.Unmarshal([]byte(r.PriceJSON), &r.Price) != nil || json.Unmarshal([]byte(r.BaseJSON), &r.BasePrice) != nil {
				return false
			}
		}
		if r.Project <= 0 || r.Revision <= 0 || r.Model == "" || !r.validRollout() {
			return false
		}
	}
	return s.indexRoutes()
}

func refresh() {
	var s Snapshot
	old := current.Load()
	path := "snapshots/current?rollouts=true&compact=true"
	// 首次启动、旧版控制面或租约已过期都重新全量读取。策略和截止时间始终由控制面重新签发。
	var base *Snapshot
	if old != nil && old.Until > time.Now().Unix() && old.AuthEpoch != "" && old.RouteEpoch != "" {
		base = old
		path += "&routeEpoch=" + url.QueryEscape(old.RouteEpoch)
		// 数据库按到期时间倒序下发。最早一条到期后主动清理索引，单次鉴权仍逐次检查有效期。
		if len(old.Keys) == 0 || old.Keys[len(old.Keys)-1].Expires.After(time.Now()) {
			path += "&authEpoch=" + url.QueryEscape(old.AuthEpoch)
		}
	}
	if internal(path, nil, &s) != 200 || s.Until <= time.Now().Unix() || s.Version < 1 || (old != nil && s.Version < old.Version) || !s.assemble(base) {
		snapshotErrors.Add(1)
		return
	}
	// 发布之前核对数据库版本，避免新授权搭配旧提示词或旧缓存阈值。
	if platform != nil && !reuseShadow(&s, base, time.Now()) {
		if err := loadStrategies(&s); err != nil {
			strategyErrors.Add(1)
			log.Printf("路由策略刷新失败 class=%s", failureClass(err))
			return
		}
		s.strategyAt = time.Now()
	}
	if s.Until <= time.Now().Unix() {
		snapshotErrors.Add(1)
		return
	}
	current.Store(&s)
	if rollingSpare() {
		return
	}
	ack := fmt.Sprintf("snapshots/acks?version=%d", s.Version)
	if platform != nil && openAIWorkspace() {
		ack += "&node=" + nodeName()
	}
	if internal(ack, []byte{}, nil) != 200 {
		snapshotErrors.Add(1)
	}
}

type Event struct {
	Parent    string `json:"traceparent,omitempty"`
	Trace     string `json:"trace_id,omitempty"`
	Strategy  string `json:"strategy,omitempty"`
	Replica   int    `json:"replica,omitempty"`
	Queue     *int64 `json:"queue_ms,omitempty"`
	Admission *int64 `json:"admission_ms,omitempty"`
	Header    *int64 `json:"header_ms,omitempty"`
	Status    int    `json:"upstream_status,omitempty"`
	ID        string `json:"id"`
	Key       string `json:"key"`
	Project   int    `json:"project"`
	Revision  int    `json:"revision"`
	Outcome   string `json:"outcome"`
	Input     *int   `json:"input"`
	Output    *int   `json:"output"`
	Cached    *int   `json:"cached,omitempty"`
	Duration  int64  `json:"duration"`
	First     *int64 `json:"first"`
}

// 每次替换先同步文件再同步目录，避免读到半条记录。
func save(e Event, ext string) error {
	b, err := json.Marshal(e)
	if err != nil {
		return err
	}
	dst := filepath.Join(dir, e.ID+ext)
	f, err := os.OpenFile(dst+".tmp", os.O_WRONLY|os.O_CREATE|os.O_TRUNC, 0600)
	if err != nil {
		return err
	}
	defer os.Remove(dst + ".tmp")
	_, err = f.Write(b)
	if err == nil {
		err = f.Sync()
	}
	if closeErr := f.Close(); err == nil {
		err = closeErr
	}
	if err != nil {
		return err
	}
	if err = os.Rename(dst+".tmp", dst); err != nil {
		return err
	}
	return syncEvents()
}
func syncEvents() error {
	d, err := os.Open(dir)
	if err != nil {
		return err
	}
	defer d.Close()
	return d.Sync()
}

// 终态覆盖原文件后原子改名。重启只补报未知结果，绝不重发推理。
func finish(e Event) error {
	if err := save(e, ".started"); err != nil {
		return err
	}
	if err := moveEvent(e.ID, ".started", ".ready"); err != nil {
		return err
	}
	return syncEvents()
}
func recoverEvents() error {
	entries, err := os.ReadDir(dir)
	if err != nil {
		return err
	}
	for _, f := range entries {
		if id, ok := strings.CutSuffix(f.Name(), ".reserving"); ok {
			if err = moveEvent(id, ".reserving", ".cancel"); err != nil {
				return err
			}
		} else if strings.HasSuffix(f.Name(), ".started") {
			path := filepath.Join(dir, f.Name())
			b, err := os.ReadFile(path)
			if err != nil {
				return err
			}
			var e Event
			if json.Unmarshal(b, &e) != nil || e.ID+".started" != f.Name() {
				return errors.New("损坏的请求记录")
			}
			if err = finish(e); err != nil {
				return err
			}
		}
	}
	return nil
}

var backlog, conflicts, inProgress, isolated, oldestReady atomic.Int64

type deliveryRetry struct {
	count int
	next  time.Time
}

// 只由补报协程维护，重启后保留原事件重新尝试。
var retries = map[string]deliveryRetry{}

const deliveryWidth = 4
const deliveryLimit = 64

type deliveryResult struct {
	path   string
	status int
}

var lastDelivery string

// 只有调度协程修改重试表。每轮从上次扫描位置继续，避免大量失败项饿死新回执。
func replay() {
	files, err := os.ReadDir(dir)
	if err != nil {
		return
	}
	var pending, active, quarantine, age int64
	now := time.Now()
	due := make([]string, 0, deliveryLimit)
	next := map[string]deliveryRetry{}
	start := sort.Search(len(files), func(i int) bool { return files[i].Name() > lastDelivery })
	for i := range files {
		f := files[(start+i)%len(files)]
		if f.IsDir() {
			continue
		}
		switch filepath.Ext(f.Name()) {
		case ".ready", ".cancel":
			pending++
			if st, e := f.Info(); e == nil {
				age = max(age, int64(now.Sub(st.ModTime()).Seconds()))
			}
			path := filepath.Join(dir, f.Name())
			retry, ok := retries[path]
			if ok {
				next[path] = retry
			}
			if !now.Before(retry.next) && len(due) < deliveryLimit {
				due = append(due, path)
			}
		case ".started", ".reserving":
			active++
		case ".conflict", ".invalid":
			quarantine++
		}
	}
	backlog.Store(pending)
	inProgress.Store(active)
	isolated.Store(quarantine)
	oldestReady.Store(age)
	retries = next
	results := make(chan deliveryResult, deliveryWidth)
	running := 0
	for running > 0 || len(due) > 0 {
		for running < deliveryWidth && len(due) > 0 {
			path := due[0]
			due = due[1:]
			lastDelivery = filepath.Base(path)
			running++
			go func() { results <- deliveryResult{path, deliver(path)} }()
		}
		result := <-results
		running--
		if result.status == 401 || result.status == 403 {
			due = nil
		}
		acknowledge(result.path, result.status)
	}
}

func deliver(path string) int {
	b, err := os.ReadFile(path)
	if err != nil {
		storeErrors.Add(1)
		return 0
	}
	var e Event
	err = json.Unmarshal(b, &e)
	if strings.HasSuffix(path, ".cancel") {
		if err != nil || e.Project <= 0 || e.ID+".cancel" != filepath.Base(path) {
			return 400
		}
		payload, _ := json.Marshal(map[string]any{"id": e.ID, "project": e.Project})
		status := internal("cancel-reservation", payload, nil, e.Parent)
		if status != 200 {
			releaseErrors.Add(1)
		}
		return status
	}
	return internal("usage", b, nil, e.Parent)
}

func acknowledge(path string, status int) {
	retry := retries[path]
	delete(retries, path)
	var err error
	switch status {
	case 200:
		err = os.Remove(path)
	case 409:
		conflicts.Add(1)
		err = os.Rename(path, path+".conflict")
	case 400, 413, 422:
		err = os.Rename(path, path+".invalid")
	default:
		retry.count = min(6, retry.count+1)
		retry.next = time.Now().Add(time.Second << (retry.count - 1))
		retries[path] = retry
	}
	if err != nil {
		storeErrors.Add(1)
	}
}
