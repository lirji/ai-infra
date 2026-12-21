package main

import (
	"bytes"
	"encoding/base64"
	"encoding/json"
	"io"
	"mime"
	"mime/multipart"
	"net/http"
	"os"
	"slices"
	"strings"
)

// 只有显式注册的专用部署可以接收对应任务，禁止把非文本请求计入云聊天模型账单。
var localTasks = map[string]string{
	"embedding-default": "/v1/embeddings", "rerank-default": "/v1/rerank",
	"asr-default": "/v1/audio/transcriptions", "tts-default": "/v1/audio/speech",
	"vision-default": "/v1/chat/completions",
}

func capability(route Route) string {
	if openAIWorkspace() {
		return ""
	}
	if route.Provider == "mock" {
		name := strings.TrimPrefix(route.Model, "mock-")
		if localTasks[name] != "" {
			return name
		}
		return ""
	}
	if (route.Provider == "vllm" || route.Provider == "sglang") && route.Provider == os.Getenv("NEXUS_PROVIDER") && route.Project == 1 && localTasks[route.Model] != "" {
		return route.Model
	}
	return ""
}
func taskRoutes(mux *http.ServeMux) {
	for _, path := range []string{"/v1/embeddings", "/v1/rerank", "/v1/reranks", "/v1/audio/transcriptions", "/v1/audio/speech"} {
		mux.HandleFunc("POST "+path, infer)
	}
}

type localTask struct {
	path, contentType string
	body              []byte
	count, dimensions int
}

func (t *localTask) rewrite(req *http.Request) {
	req.URL.Path = t.path
	req.Body = io.NopCloser(bytes.NewReader(t.body))
	req.ContentLength = int64(len(t.body))
	req.GetBody = nil
	req.Header.Set("Content-Type", t.contentType)
}

// 原始二进制不进入策略表达式。只保留受限大小和摘要，禁止用户指定 URL 与服务器文件名。
func audioForm(raw []byte, contentType, model string) (*localTask, bool) {
	kind, params, err := mime.ParseMediaType(contentType)
	if err != nil || kind != "multipart/form-data" || params["boundary"] == "" {
		return nil, false
	}
	reader := multipart.NewReader(bytes.NewReader(raw), params["boundary"])
	parts := map[string][]byte{}
	for {
		part, err := reader.NextPart()
		if err == io.EOF {
			break
		}
		if err != nil {
			return nil, false
		}
		name := part.FormName()
		if !slices.Contains([]string{"file", "language", "model"}, name) || parts[name] != nil {
			return nil, false
		}
		b, err := io.ReadAll(part)
		if err != nil || len(b) == 0 {
			return nil, false
		}
		parts[name] = b
	}
	if string(parts["model"]) != model || len(parts["file"]) == 0 || len(parts["language"]) > 16 {
		return nil, false
	}
	var buf bytes.Buffer
	out := multipart.NewWriter(&buf)
	out.WriteField("model", model)
	if parts["language"] != nil {
		out.WriteField("language", string(parts["language"]))
	}
	f, err := out.CreateFormFile("file", "speech.bin")
	if err != nil {
		return nil, false
	}
	f.Write(parts["file"])
	out.Close()
	return &localTask{path: localTasks[model], contentType: out.FormDataContentType(), body: buf.Bytes()}, true
}

func visionInput(raw []byte) bool {
	var in struct {
		Model       string
		Messages    []wireMessage
		Temperature *float64
		Max         int `json:"max_tokens"`
		Stream      bool
	}
	if !strictJSON(raw, &in) || in.Model != "vision-default" || in.Stream || len(in.Messages) != 1 || in.Max < 0 || in.Max > outputLimit() || !(generation{Temperature: in.Temperature}).valid() {
		return false
	}
	m := in.Messages[0]
	if m.Role != "user" || m.Name != "" || len(m.Calls) > 0 || m.CallID != "" {
		return false
	}
	var parts []struct {
		Type  string
		Text  string
		Image *struct{ URL, Detail string } `json:"image_url"`
	}
	if !strictJSON(m.Content, &parts) || len(parts) > 8 {
		return false
	}
	images := 0
	for _, p := range parts {
		if p.Type == "text" && p.Image == nil && p.Text != "" {
			continue
		}
		if p.Type != "image_url" || p.Image == nil || p.Text != "" {
			return false
		}
		prefix, b64, ok := strings.Cut(p.Image.URL, ",")
		if !ok || !slices.Contains([]string{"data:image/png;base64", "data:image/jpeg;base64", "data:image/webp;base64"}, prefix) {
			return false
		}
		data, err := base64.StdEncoding.DecodeString(b64)
		if err != nil || "data:"+http.DetectContentType(data)+";base64" != prefix {
			return false
		}
		images++
	}
	return images == 1
}

// 透传的专用 JSON 仅包含小写协议字段。拒绝重复键和大小写变体，避免不同引擎解析到另一份输入。
func canonicalFields(d *json.Decoder, depth int) bool {
	if depth > 16 {
		return false
	}
	token, err := d.Token()
	if err != nil {
		return false
	}
	if token != json.Delim('{') && token != json.Delim('[') {
		return true
	}
	seen := map[string]bool{}
	for d.More() {
		if token == json.Delim('{') {
			k, err := d.Token()
			key, ok := k.(string)
			if err != nil || !ok || key != strings.ToLower(key) || seen[key] {
				return false
			}
			seen[key] = true
		}
		if !canonicalFields(d, depth+1) {
			return false
		}
	}
	_, err = d.Token()
	return err == nil
}

func parseTask(model, path, kind string, raw []byte) (Chat, bool) {
	if path == "/v1/reranks" {
		path = "/v1/rerank"
	}
	if path != localTasks[model] || model != "asr-default" && !canonicalFields(json.NewDecoder(bytes.NewReader(raw)), 0) {
		return Chat{}, false
	}
	task := &localTask{path: path, contentType: "application/json", body: raw}
	c := Chat{Model: model, Max: 1}
	switch model {
	case "asr-default":
		form, ok := audioForm(raw, kind, model)
		if !ok {
			return Chat{}, false
		}
		task = form
	case "embedding-default":
		var in struct {
			Model      string
			Input      json.RawMessage
			Encoding   string `json:"encoding_format"`
			Dimensions int
		}
		if !strictJSON(raw, &in) || in.Model != model || in.Dimensions < 0 || in.Dimensions > 8192 || in.Encoding != "" && in.Encoding != "float" {
			return Chat{}, false
		}
		var texts []string
		var one string
		if json.Unmarshal(in.Input, &one) == nil {
			texts = []string{one}
		} else if json.Unmarshal(in.Input, &texts) != nil {
			return Chat{}, false
		}
		if len(texts) == 0 || len(texts) > 64 || slices.Contains(texts, "") {
			return Chat{}, false
		}
		task.count, task.dimensions = len(texts), in.Dimensions
	case "rerank-default":
		var in struct {
			Model, Query, Instruct string
			Documents              []string
			Top                    int `json:"top_n"`
		}
		if !strictJSON(raw, &in) || in.Model != model || in.Query == "" || len(in.Documents) == 0 || len(in.Documents) > 128 || in.Top < 0 || in.Top > len(in.Documents) {
			return Chat{}, false
		}
		task.count = len(in.Documents)
	case "tts-default":
		var in struct {
			Model, Input, Voice string
			Format              string `json:"response_format"`
		}
		if !strictJSON(raw, &in) || in.Model != model || in.Input == "" || !functionName.MatchString(in.Voice) || !slices.Contains([]string{"mp3", "wav", "pcm", "opus", "flac", "aac"}, in.Format) {
			return Chat{}, false
		}
	case "vision-default":
		if !visionInput(raw) {
			return Chat{}, false
		}
		var body map[string]json.RawMessage
		json.Unmarshal(raw, &body)
		if body["max_tokens"] == nil {
			body["max_tokens"] = json.RawMessage("128")
		}
		json.Unmarshal(body["max_tokens"], &c.Max)
		if c.Max < 1 || c.Max > outputLimit() {
			return Chat{}, false
		}
		task.body, _ = json.Marshal(body)
	default:
		return Chat{}, false
	}
	c.Task = task
	c.Messages = []Message{{"user", hashText(string(raw))}}
	return c, true
}

// 私有二进制无法复用文本脱敏或检查。启用相应策略时拒绝，不降级。
func (c Chat) taskAllowed(r *http.Request, route Route) bool {
	if c.Task == nil {
		return capability(route) == "" && r.URL.Path == "/v1/chat/completions"
	}
	if c.Model != capability(route) || route.Inspect || route.Injection || route.Privacy == "MASK" || route.Privacy == "BLOCK" || route.ContextLimit > 0 && len(c.Task.body)+c.Max > route.ContextLimit {
		return false
	}
	for _, name := range []string{"X-Nexus-Context", "X-Nexus-Cache", "X-Nexus-Prompt", "X-Nexus-Route"} {
		if v := r.Header.Get(name); v != "" && v != "off" {
			return false
		}
	}
	return true
}

func (c Chat) taskReply(w http.ResponseWriter, resp *http.Response, e *Event) (sent, success bool) {
	data, err := io.ReadAll(io.LimitReader(resp.Body, (8<<20)+1))
	if err != nil || len(data) == 0 || len(data) > 8<<20 {
		return false, false
	}
	kind := "application/json"
	if c.Model == "tts-default" {
		kind, _, err = mime.ParseMediaType(resp.Header.Get("Content-Type"))
		if err != nil || !strings.HasPrefix(kind, "audio/") {
			return false, false
		}
	} else {
		var out struct {
			Data []struct {
				Index     *int
				Embedding []float64
			}
			Results []struct {
				Index *int
				Score *float64 `json:"relevance_score"`
			}
			Text  *string
			Usage struct {
				Total *int `json:"total_tokens"`
			}
		}
		if json.Unmarshal(data, &out) != nil {
			return false, false
		}
		switch c.Model {
		case "embedding-default":
			if len(out.Data) != c.Task.count {
				return false, false
			}
			size := len(out.Data[0].Embedding)
			if size == 0 || size > 8192 || c.Task.dimensions > 0 && size != c.Task.dimensions {
				return false, false
			}
			for i, row := range out.Data {
				if row.Index == nil || *row.Index != i || len(row.Embedding) != size {
					return false, false
				}
			}
		case "rerank-default":
			seen := map[int]bool{}
			if len(out.Results) == 0 {
				return false, false
			}
			for _, row := range out.Results {
				if row.Index == nil || *row.Index < 0 || *row.Index >= c.Task.count || seen[*row.Index] || row.Score == nil {
					return false, false
				}
				seen[*row.Index] = true
			}
		case "asr-default":
			if out.Text == nil {
				return false, false
			}
		}
		if c.Model == "embedding-default" && out.Usage.Total != nil && *out.Usage.Total >= 0 {
			e.Input = out.Usage.Total
			e.Output = new(int)
		}
	}
	w.Header().Set("Content-Type", kind)
	w.Header().Set("X-Content-Type-Options", "nosniff")
	_, err = w.Write(data)
	return true, err == nil
}
