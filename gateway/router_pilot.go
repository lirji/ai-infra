package main

import (
	"encoding/json"
	"io"
	"math"
	"os"
	"sync/atomic"
	"time"
)

// 仅统计建议次数。没有写路由、发送请求或发起计量的能力。
type shadowModel struct {
	FeatureVersion, Project                                int
	Evidence, Strong, Economy, SourceDigest, EvaluationRun string
	Expires                                                int64
	Threshold                                              float64
	Weights                                                []float64
	Bins                                                   [10][2]int
}

var shadowEligible, shadowEconomy atomic.Int64
var featureCategories = []string{"Java", "SQL", "分布式", "摘要", "信息提取", "数学逻辑", "业务场景", "多轮", "长上下文"}

func attachShadow(policies map[int]strategy) {
	path := os.Getenv("NEXUS_ROUTER_SHADOW_FILE")
	if path == "" {
		return
	}
	info, err := os.Lstat(path)
	if err != nil || !info.Mode().IsRegular() || info.Size() > 32768 {
		return
	}
	f, err := os.Open(path)
	if err != nil {
		return
	}
	defer f.Close()
	raw, err := io.ReadAll(io.LimitReader(f, 32769))
	var data struct {
		Artifact shadowModel
		Status   string
	}
	if err != nil || len(raw) > 32768 || json.Unmarshal(raw, &data) != nil || data.Status != "SHADOW_ONLY" {
		return
	}
	m := data.Artifact
	v, ok := policies[m.Project]
	if !ok || m.FeatureVersion != 1 || m.Evidence == "" || m.Evidence != v.Evidence || m.Strong != v.Strong || m.Economy != v.Economy ||
		len(m.Weights) != 3+len(featureCategories) || len(m.SourceDigest) != 64 || len(m.EvaluationRun) != 36 || m.Threshold < .8 || m.Threshold > 1 {
		return
	}
	for _, w := range m.Weights {
		if math.Abs(w) > 100 {
			return
		}
	}
	v.pilot = &m
	policies[m.Project] = v
}

// 互斥计数避免同一请求因多个限制重复计入分母。标签集合固定，不按用户或模型展开。
type exclusion uint8

const (
	eligibleShadow exclusion = iota
	fixedShadow
	reservedShadow
	missingShadow
	expiredShadow
	pairShadow
	modeShadow
	policyShadow
	unpricedShadow
	contextShadow
	riskShadow
	categoryShadow
	exclusionCount
)

var exclusionNames = [exclusionCount]string{"eligible", "fixed", "reserved", "missing", "expired", "pair", "mode", "policy", "unpriced", "context", "risk", "category"}
var shadowCoverage [exclusionCount]atomic.Int64

// 不接收输出路由的指针，影子建议不能参与选择或产生第二次模型调用。
func observeShadow(policy strategy, r Route, c Chat, category string, auto, reserved bool) string {
	reason, economy := shadowReason(policy, r, c, category, auto, reserved)
	shadowCoverage[reason].Add(1)
	if reason == eligibleShadow {
		shadowEligible.Add(1)
		if economy {
			shadowEconomy.Add(1)
		}
	}
	// 仅在启用持久回执及受限观察时登记元数据。禁止复制提示词、密钥和用户标识。
	if !durableDecisions() || os.Getenv("NEXUS_ROUTER_OBSERVATIONS") != "1" {
		return ""
	}
	return shadowObservation(policy, r, reason, economy, auto, reserved)
}

func shadowObservation(policy strategy, r Route, reason exclusion, economy, auto, reserved bool) string {
	var suggestion *string
	var artifact *string
	version := 0
	if pilot := policy.pilot; pilot != nil {
		encoded, err := json.Marshal(pilot)
		if err != nil {
			return ""
		}
		fingerprint := hashText(string(encoded))
		artifact = &fingerprint
		version = pilot.FeatureVersion
		if reason == eligibleShadow {
			suggestion = &pilot.Strong
			if economy {
				suggestion = &pilot.Economy
			}
		}
	}
	pair, _ := json.Marshal([2]string{policy.Strong, policy.Economy})
	prices, _ := json.Marshal([]any{r.Revision, r.Model, r.Price, r.Baseline, r.Stable, r.BasePrice})
	raw, _ := json.Marshal(map[string]any{"first": exclusionNames[reason], "pair": hashText(string(pair)),
		"prices": hashText(string(prices)), "automatic": auto, "reserved": reserved,
		"featureVersion": version, "artifact": artifact, "suggestion": suggestion})
	return string(raw)
}

func shadowReason(policy strategy, r Route, c Chat, category string, auto, reserved bool) (exclusion, bool) {
	if !auto || supportedGPT(c.Model) {
		return fixedShadow, false
	}
	if reserved {
		return reservedShadow, false
	}
	if policy.pilot == nil {
		return missingShadow, false
	}
	if _, ok := policy.Scores[category]; !ok {
		return categoryShadow, false
	}
	return policy.pilot.classify(r, c, category)
}

func (m *shadowModel) suggest(r Route, c Chat, category string, auto bool) (bool, bool) {
	if m == nil || !auto || supportedGPT(c.Model) {
		return false, false
	}
	reason, economy := m.classify(r, c, category)
	return reason == eligibleShadow, economy
}

func (m *shadowModel) classify(r Route, c Chat, category string) (exclusion, bool) {
	if time.Now().Unix() >= m.Expires {
		return expiredShadow, false
	}
	if r.Project != m.Project || r.Provider != "openai" || r.Baseline == 0 || r.Revision == r.Baseline ||
		!(r.Model == m.Strong && r.Stable == m.Economy || r.Model == m.Economy && r.Stable == m.Strong) {
		return pairShadow, false
	}
	if c.Stream || c.Wire != nil || len(c.Tools) > 0 || c.Format != nil {
		return modeShadow, false
	}
	if !r.permitsModel() || !r.stableRoute().permitsModel() || r.DenyCloud || r.Preference == "QUALITY" {
		return policyShadow, false
	}
	if len(c.Messages) == 0 || needsReasoning(c) {
		return riskShadow, false
	}
	if min(r.Price.Input, r.Price.Output, r.BasePrice.Input, r.BasePrice.Output) <= 0 {
		return unpricedShadow, false
	}
	if r.ContextLimit > 0 || r.BaseLimit > 0 {
		need := amount(c.Messages) + c.Max
		if r.ContextLimit > 0 && need > r.ContextLimit || r.BaseLimit > 0 && need > r.BaseLimit {
			return contextShadow, false
		}
	}
	n := 0
	for _, msg := range c.Messages {
		if consequential.MatchString(msg.Content) {
			return riskShadow, false
		}
		n += len(msg.Content)
	}
	return m.scoreFeatures(n, len(c.Messages), category)
}

// 仅计算已获准样本的建议。拆开特征对照与资格过滤，长文本和多轮仍先经过风险检查。
func (m *shadowModel) scoreFeatures(n, turns int, category string) (exclusion, bool) {
	for i, name := range featureCategories {
		if name != category {
			continue
		}
		w := m.Weights
		logit := w[0] + w[1]*float64(min(n, 8192))/8192 + w[2]*float64(min(turns, 32))/32 + w[3+i]
		return eligibleShadow, 1/(1+math.Exp(-logit)) >= m.Threshold
	}
	return categoryShadow, false
}
