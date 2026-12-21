package main

import (
	"bytes"
	"strconv"
	"strings"
	"testing"
)

func TestResourceSample(t *testing.T) {
	var b bytes.Buffer
	resourceMetrics(&b)
	values := map[string]int64{}
	for _, line := range strings.Split(strings.TrimSpace(b.String()), "\n") {
		name, raw, _ := strings.Cut(line, " ")
		n, err := strconv.ParseInt(raw, 10, 64)
		if err != nil || n < 1 {
			t.Fatalf("无效资源样本 %q", line)
		}
		values[name] = n
	}
	if len(values) != 4 || values["nexus_process_start_millis"] != processStarted {
		t.Fatal(values)
	}
}
