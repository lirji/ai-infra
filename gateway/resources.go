package main

import (
	"fmt"
	"io"
	"os"
	"runtime"
	rtmetrics "runtime/metrics"
	"time"
)

var processStarted = time.Now().UnixMilli()

// 使用运行时轻量采样，避免 ReadMemStats 暂停所有工作协程。无法统计描述符时留空，禁止伪造零值。
func resourceMetrics(w io.Writer) {
	samples := []rtmetrics.Sample{{Name: "/memory/classes/heap/objects:bytes"}}
	rtmetrics.Read(samples)
	fmt.Fprintf(w, "nexus_process_start_millis %d\nnexus_goroutines %d\n", processStarted, runtime.NumGoroutine())
	if samples[0].Value.Kind() == rtmetrics.KindUint64 {
		fmt.Fprintf(w, "nexus_heap_bytes %d\n", samples[0].Value.Uint64())
	}
	dir := "/proc/self/fd"
	if runtime.GOOS == "darwin" {
		dir = "/dev/fd"
	}
	if f, err := os.Open(dir); err == nil {
		defer f.Close()
		count := 0
		for {
			names, err := f.Readdirnames(128)
			count += len(names)
			if err == io.EOF {
				fmt.Fprintf(w, "nexus_open_fds %d\n", max(0, count-1))
				break
			}
			if err != nil {
				break
			}
		}
	}
}
