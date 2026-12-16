package main

import (
	"os"
	"testing"
	"time"
)

func TestBudgetOwner(t *testing.T) {
	path := t.TempDir() + "/owner"
	t.Setenv("NEXUS_OWNER_FILE", path)
	for _, role := range []string{"docker", "native"} {
		t.Setenv("NEXUS_WORKSPACE", role)
		for _, owner := range []string{"", "both", "native", "docker"} {
			if err := os.WriteFile(path, []byte(owner), 0600); err != nil {
				t.Fatal(err)
			}
			if budgetOwner() != (owner == role) {
				t.Fatal(role, owner)
			}
		}
		if err := os.Remove(path); err != nil {
			t.Fatal(err)
		}
		if budgetOwner() {
			t.Fatal("缺少归属记录时放行")
		}
	}
}
func TestPulseExpiry(t *testing.T) {
	path := t.TempDir() + "/pulse"
	if pulseFresh(path, time.Now()) {
		t.Fatal("未上报")
	}
	if err := os.WriteFile(path, []byte("ok"), 0600); err != nil {
		t.Fatal(err)
	}
	info, err := os.Stat(path)
	if err != nil {
		t.Fatal(err)
	}
	at := info.ModTime()
	if !pulseFresh(path, at) || pulseFresh(path, at.Add(6*time.Second)) || pulseFresh(path, at.Add(-time.Second)) {
		t.Fatal("探针未正确过期")
	}
}

// 只构造请求，不发送网络流量。检查两个独立付费入口均在存储和出站之前拒绝。
func TestStandbyOpenAI(t *testing.T) {
	t.Setenv("NEXUS_WORKSPACE", "docker")
	path := t.TempDir() + "/owner"
	t.Setenv("NEXUS_OWNER_FILE", path)
	t.Setenv("NEXUS_LIVE", "1")
	t.Setenv("NEXUS_PROVIDER", "openai")
	t.Setenv("OPENAI_API_KEY", "local-construction-only")
	route := Route{Project: 1, Provider: "openai", Model: "gpt-4.1"}
	chat := Chat{Messages: []Message{{Role: "user", Content: "test"}}, Max: 1}
	if err := os.WriteFile(path, []byte("native"), 0600); err != nil {
		t.Fatal(err)
	}
	if _, err := request(t.Context(), route, chat); err == nil {
		t.Fatal("备用副本允许上游请求")
	}
	if _, _, err := new(vectorStore).embed(t.Context(), "", 1, nil); err == nil {
		t.Fatal("备用副本允许嵌入")
	}
	if err := os.WriteFile(path, []byte("docker"), 0600); err != nil {
		t.Fatal(err)
	}
	if req, err := request(t.Context(), route, chat); err != nil || req.URL.Host != "api.openai.com" {
		t.Fatal("主实例无法构造 OpenAI 请求")
	}
}

func TestOpenAIKeyRotation(t *testing.T) {
	dir := t.TempDir()
	t.Setenv("OPENAI_API_KEY", "previous")
	t.Setenv("NEXUS_OPENAI_KEY_FILE", dir+"/active")
	if openAIKey() != "" {
		t.Fatal("文件不存在时不应回退")
	}
	for _, value := range []string{"first", "second", "invalid key", ""} {
		if err := os.WriteFile(dir+"/next", []byte(value), 0600); err != nil {
			t.Fatal(err)
		}
		if err := os.Rename(dir+"/next", dir+"/active"); err != nil {
			t.Fatal(err)
		}
		expected := value
		if value == "invalid key" {
			expected = ""
		}
		if openAIKey() != expected {
			t.Fatal("轮换结果异常")
		}
	}
}
