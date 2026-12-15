package main

import (
	"net/http/httptest"
	"reflect"
	"testing"
)

func TestWindow(t *testing.T) {
	c := Chat{Messages: []Message{{"system", "原则"}, {"user", "原始约束"}, {"assistant", "好"}}}
	for _, s := range []string{"甲", "乙", "丙", "丁", "戊"} {
		c.Messages = append(c.Messages, Message{"user", s}, Message{"assistant", s})
	}
	c.Messages = append(c.Messages, Message{"user", "最新"})
	before := c.Messages
	w := httptest.NewRecorder()
	if !window(&c, w) || len(c.Messages) != 10 || !reflect.DeepEqual(c.Messages[:3], before[:3]) || !reflect.DeepEqual(c.Messages[3:], before[7:]) || w.Header().Get("X-Context-Dropped-Bytes") != "12" {
		t.Fatal(c)
	}
	if !window(&c, w) || w.Header().Get("X-Context-Dropped-Bytes") != "0" {
		t.Fatal("重复裁剪")
	}
	c.Messages[4].Role = "system"
	if window(&c, w) {
		t.Fatal("不允许裁剪中间系统指令")
	}
}

// 开放题发现的分类遗漏应独立回归，不能修改旧评测的路由结果。
func TestSQLCategory(t *testing.T) {
	c := Chat{Messages: []Message{{Role: "user", Content: "订单表 orders(customer_id,amount)，写出总额超过100的客户查询"}}}
	if got := classify(c); got != "SQL" {
		t.Fatal(got)
	}
}
