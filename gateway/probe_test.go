package main

import (
	"encoding/json"
	"strings"
	"testing"
	"time"
)

// 只解析网关规范化后的帧，避免把元数据中的 OK 或截断文本当作正确回答。
func validProbe(body string, stream bool) bool {
	frames := []string{body}
	if stream {
		frames = strings.Split(strings.TrimSpace(body), "\n\n")
		if frames[len(frames)-1] != "data: [DONE]" {
			return false
		}
		frames = frames[:len(frames)-1]
	}
	var text strings.Builder
	stopped := false
	for _, frame := range frames {
		if stream {
			var ok bool
			frame, ok = strings.CutPrefix(frame, "data: ")
			if !ok {
				return false
			}
		}
		var item struct {
			Model   string
			Choices []struct {
				Message, Delta Message
				Finish         string `json:"finish_reason"`
			}
		}
		if json.Unmarshal([]byte(frame), &item) != nil || item.Model != alias || len(item.Choices) != 1 || stopped {
			return false
		}
		choice := item.Choices[0]
		if stream {
			text.WriteString(choice.Delta.Content)
		} else {
			text.WriteString(choice.Message.Content)
		}
		if choice.Finish != "" && choice.Finish != "stop" {
			return false
		}
		stopped = choice.Finish == "stop"
	}
	return stopped && strings.TrimSpace(text.String()) == "OK"
}

func TestProbeFrames(t *testing.T) {
	ordinary := `{"model":"nexus-chat","choices":[{"message":{"content":"OK"},"finish_reason":"stop"}]}`
	stream := `data: {"model":"nexus-chat","choices":[{"delta":{"content":"O"}}]}

data: {"model":"nexus-chat","choices":[{"delta":{"content":"K"},"finish_reason":"stop"}]}

data: [DONE]`
	if !validProbe(ordinary, false) || !validProbe(stream, true) {
		t.Fatal("拒绝了有效响应")
	}
	for _, bad := range []string{strings.Replace(stream, "stop", "length", 1), strings.TrimSuffix(stream, "data: [DONE]"), strings.Replace(stream, alias, "other", 1), strings.Replace(stream, "O", "NO", 1)} {
		if validProbe(bad, true) {
			t.Fatal("错误接受异常流")
		}
	}
	if validProbe(strings.Replace(ordinary, "OK", "NOT OK", 1), false) {
		t.Fatal("错误接受不匹配的回答")
	}
}

// 末帧可以没有正文，缓存明细不能重复计入输入。
func TestCacheDetails(t *testing.T) {
	var e Event
	for _, v := range []struct {
		detail string
		want   string
	}{
		{`{"cached_tokens":100}`, "100"}, {`{"cached_tokens":0}`, "0"},
		{`{"cached_tokens":101}`, "null"}, {`{"cached_tokens":-1}`, "null"},
		{`{"cached_tokens":1.5}`, "null"}, {`null`, "null"}, {`{}`, "null"},
	} {
		_, empty, err := normalize([]byte(`{"choices":[],"usage":{"prompt_tokens":100,"completion_tokens":3,"prompt_tokens_details":`+v.detail+`}}`), &e, time.Now())
		got, _ := json.Marshal(e.Cached)
		if err != nil || !empty || string(got) != v.want || *e.Input != 100 || *e.Output != 3 {
			t.Fatal(v.detail)
		}
	}
}
