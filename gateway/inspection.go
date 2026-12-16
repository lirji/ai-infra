package main

import (
	"strings"
	"unicode"
	"unicode/utf8"
)

// 仅统一检测视图中的全角 ASCII、空格及格式控制符，不改写用户的代码、标点或普通文本。
func guardRune(r rune) rune {
	switch {
	case r >= 0xff01 && r <= 0xff5e:
		return r - 0xfee0
	case r == 0x3000 || r == 0xa0:
		return ' '
	case r >= 128 && unicode.Is(unicode.Cf, r):
		return -1
	}
	return r
}
func inspected(text string) string { return strings.Map(guardRune, text) }

// 正则返回的是检测视图的字节偏移。按原文单向扫描，仅替换匹配的区间。
func maskSegments(raw, view string) string {
	if raw == view {
		return sensitive.ReplaceAllString(raw, "[已脱敏]")
	}
	var out strings.Builder
	offset, prev, pos := 0, 0, 0
	advance := func(target int) {
		for offset < target && pos < len(raw) {
			r, w := utf8.DecodeRuneInString(raw[pos:])
			pos += w
			if v := guardRune(r); v >= 0 {
				offset += utf8.RuneLen(v)
			}
		}
	}
	for _, span := range sensitive.FindAllStringIndex(view, -1) {
		advance(span[0])
		out.WriteString(raw[prev:pos])
		out.WriteString("[已脱敏]")
		advance(span[1])
		prev = pos
	}
	out.WriteString(raw[prev:])
	return out.String()
}
