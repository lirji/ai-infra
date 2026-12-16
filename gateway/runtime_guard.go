package main

import (
	"os"
	"strings"
	"time"
)

// 两个快照只允许一个工作区使用上游账户。托管实例缺失或损坏归属文件时拒绝付费请求。
func budgetOwner() bool {
	role := os.Getenv("NEXUS_WORKSPACE")
	path := os.Getenv("NEXUS_OWNER_FILE")
	if role == "" && path == "" {
		return true
	}
	if role != "native" && role != "docker" {
		return false
	}
	raw, err := os.ReadFile(path)
	return err == nil && strings.TrimSpace(string(raw)) == role
}

// 每个进程只更新自身容器的探针文件，不能用入口就绪数替代节点心跳。
func pulseFresh(path string, now time.Time) bool {
	info, err := os.Stat(path)
	if err != nil || !info.Mode().IsRegular() {
		return false
	}
	age := now.Sub(info.ModTime())
	return age >= 0 && age < 6*time.Second
}

// 受管密钥每次出站重新读取，使原子替换立即生效。文件缺失时不回退旧环境凭据。
func openAIKey() string {
	path := os.Getenv("NEXUS_OPENAI_KEY_FILE")
	if path == "" {
		return os.Getenv("OPENAI_API_KEY")
	}
	value, err := os.ReadFile(path)
	if err != nil || len(value) > 4096 {
		return ""
	}
	key := strings.TrimSpace(string(value))
	if strings.ContainsAny(key, " \t\r\n") {
		return ""
	}
	return key
}
