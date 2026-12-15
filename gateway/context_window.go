package main

import (
	"fmt"
	"net/http"
	"sync/atomic"
)

var trimmedBytes atomic.Int64

// 显式滑动窗口只裁剪完整的用户与助手轮次，首轮、系统指令和最近三轮始终保留。
// 遇到非常规角色序列拒绝裁剪，不能静默删掉穿插的系统消息。
func window(c *Chat, w http.ResponseWriter) bool {
	m := c.Messages
	start := 0
	for start < len(m) && m[start].Role == "system" {
		start++
	}
	if start == len(m) || (len(m)-start)%2 == 0 {
		return false
	}
	for i, msg := range m[start:] {
		if msg.Role != []string{"user", "assistant"}[i%2] {
			return false
		}
	}
	dropped := 0
	if len(m)-start > 9 {
		for _, msg := range m[start+2 : len(m)-7] {
			dropped += len(msg.Content)
		}
		c.Messages = append(m[:start+2:start+2], m[len(m)-7:]...)
	}
	w.Header().Set("X-Context-Dropped-Bytes", fmt.Sprint(dropped))
	w.Header().Set("X-Context-Messages", fmt.Sprint(len(c.Messages)))
	trimmedBytes.Add(int64(dropped))
	return true
}
