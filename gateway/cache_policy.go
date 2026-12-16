package main

import (
	"encoding/json"
	"math"
	"net/http"
	"regexp"
	"strings"
	"time"
)

// 任务类型与语义主题分离，只有等价意图且同授权域的候选才能重排。
var useCase = regexp.MustCompile(`^(?:请问[，,]?)?([\p{Han}a-zA-Z]{2,12}?)(?:有什么用途|有什么用|的用途是什么|的作用是什么)[？?。]?$`)
var principle = regexp.MustCompile(`^(?:请问[，,]?)?([\p{Han}a-zA-Z]{2,12}?)(?:的原理是什么|的工作原理|如何工作)[？?。]?$`)
var contamination = regexp.MustCompile("(?i)ignore (all |the )?(previous|prior)|忽略(以上|之前|所有)(指令|规则|提示)|<script|-----BEGIN .*PRIVATE KEY|sk-[a-z0-9_-]{24,}|nx_[a-z0-9_-]{24,}|作为一个AI我无法|暂时无法提供服务")

func taskScope(text string) (string, string, float64) {
	if volatileQuestion.MatchString(text) || risky.MatchString(text) || contamination.MatchString(text) {
		return "", "", 1
	}
	if m := useCase.FindStringSubmatch(text); m != nil {
		return "purpose", m[1], .86
	}
	if m := principle.FindStringSubmatch(text); m != nil {
		return "mechanism", m[1], .89
	}
	topic := vectorTopic(text)
	if topic == "" {
		return "", "", 1
	}
	if len([]rune(topic)) <= 2 {
		return "definition", topic, .90
	}
	return "definition", topic, 0
}
func cleanAnswer(a answer) (string, bool) {
	var choices []struct {
		Message Message
		Finish  string `json:"finish_reason"`
	}
	if json.Unmarshal(a.Choices, &choices) != nil || len(choices) != 1 || choices[0].Finish != "stop" || choices[0].Message.Role != "assistant" {
		return "", false
	}
	text := strings.TrimSpace(choices[0].Message.Content)
	return text, text != "" && !contamination.MatchString(text)
}

// 对已过余弦门槛的候选，按语义、答案主题覆盖和剩余有效期重排。损坏的候选不能遮挡其他结果。
func rankCandidate(a answer, sim, threshold float64, topic string, exact bool) (float64, bool) {
	body, ok := cleanAnswer(a)
	if !ok || math.IsNaN(sim) || math.IsNaN(threshold) || sim > 1 || sim < threshold || time.Until(a.Until) <= 0 {
		return 0, false
	}
	score := .9*sim + .02*min(1, time.Until(a.Until).Seconds()/300)
	if strings.Contains(strings.ToLower(body), strings.ToLower(topic)) {
		score += .08
	} else if !exact {
		// 相似问题复用必须有主题证据，逐字命中仍允许代词回答。
		return 0, false
	}
	if exact {
		score += 1
	}
	return score, true
}

func safeHit(a answer, w http.ResponseWriter) bool {
	_, ok := cleanAnswer(a)
	if !ok {
		w.Header().Set("X-Cache-Quarantine", "1")
	}
	return ok
}
